#!/usr/bin/env python3
"""Read a P&L-by-month export for one property, check every total, and map accounts to review buckets.

Usage:
  python read_pl.py REPORT.csv|REPORT.xlsx [--property NAME] [--extras LOAN_CAPEX.csv] [--no-loan] [--no-capex] [--no-payment MONTH] [--zero-interest-ok MONTH]
      [--loan-start LINE MONTH] [--loan-end LINE MONTH]
                    [--all-months] [--basis cash] [--rent-account NAME] [--no-expenses]
                    [--negative-means payment|refund] [--out result.json]

Status: Ready (income and expenses tied out, cash flow known), Waiting for Data (tied out, but principal/CapEx
or the report's basis is still needed), Unverified (income or expenses had no report total to check against),
Needs Review (a check failed, or something needs the student's confirmation first).

Works with a QuickBooks "Profit and Loss by Month" export (filtered to one class), a net cash flow
report (Kat's layout, or similar from Stessa or REI Hub), or a CSV the agent transcribed from a PDF.
Nothing is trusted until the totals tie out, because one misread line breaks every flag after it.
"""
import argparse
import calendar
import csv
import datetime
import hashlib
import itertools
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}

BUCKETS = ["rent", "otherIncome", "repairs", "mgmt", "utilities", "taxes", "insurance", "hoa",
           "otherOpex", "interest", "principal", "capex"]
OPEX = ["repairs", "mgmt", "utilities", "taxes", "insurance", "hoa", "otherOpex"]
INCOME = ["rent", "otherIncome"]

# Summary rows the report computes itself. We recompute them and compare.
SUMMARY = {
    "gross profit": "grossProfit",
    "net operating income": "noi",
    "net ordinary income": "noi",  # QuickBooks Desktop's name for it
    "net other income": "netOtherIncome",
    "net income": "netIncome",
    "operating cash flow": "ocf",
    "operating cash flow (before capex)": "ocf",
    "net cash flow": "ncf",
    "loan paydown + capex": "paydownPlusCapex",
}
# Which accounts a matching summary row proves, month by month.
SUMMARY_COVERS = {"netOtherIncome": set(INCOME + OPEX + ["interest"]), "paydownPlusCapex": set(), "grossProfit": set(INCOME), "noi": set(INCOME + OPEX), "netIncome": set(INCOME + OPEX + ["interest"]),
                  "ocf": set(INCOME + OPEX + ["interest", "principal"]),
                  "ncf": set(INCOME + OPEX + ["interest", "principal", "capex"])}

# Word boundaries matter here: "Owner Insurance" is an expense and "Drawer pulls" is a repair, not owner money.
MOVED = r"(draws?|distributions?|contributions?|transfers?)"
PERSON = r"(owners?|owner's|partners?|members?|shareholders?|investors?|personal)"
# Words that say nothing about whose money it is. With one of SURE_WORDS and nothing else, it's the owner's own money.
OWNER_WORDS = set("owner owners partner partners member members shareholder shareholders investor investors equity capital personal draw draws "
                  "distribution distributions contribution contributions transfer transfers to from between of the and for my our s in out tax taxes "
                  "account accounts checking savings bank money funds cash other net".split())
SURE_WORDS = set("draw draws distribution distributions equity capital personal checking savings".split())
NOT_OPERATING = re.compile(r"depreciation|amortization|\bowner'?s?\s+equity\b|income tax(?!.*\b(prep|preparation|filing|return|service)s?\b)|"
                           r"\b(gain|loss)\s+on\b(?!.*\b(damage|casualty|fire|flood|storm)\b).*\b(sales?|dispos\w+|assets?|property|real estate|exchange|investments?|refinanc\w*|extinguishment)\b|"
                           r"\bsale of\b.*\b(property|assets?|real estate|home|house|building|rental|land|vehicle|equipment)\b", re.I)
MOVED_NAME = re.compile(r"\b" + MOVED + r"\b", re.I)
PERSON_NAME = re.compile(r"\b" + PERSON + r"\b", re.I)
# "Wire Transfer Fees", "Contractor Draws" and "HOA Capital Contribution" are costs, when no owner is named.
MOVED_COST = re.compile(r"\b(fees?|charges?|contractors?|hoa|association|condo|transfer tax(es)?)\b", re.I)
# With an owner named, only these leave a doubt: "Owners Association Transfer Fee".
OWN_ACCOUNT = re.compile(r"\b(savings?|checking|reserves?|money market|sinking fund)\b", re.I)
SURE_COST = re.compile(r"\b(fees?|charges?|contractors?|transfer tax(es)?)\b", re.I)
PERSON_COST = re.compile(r"\b(fees?|charges?|association|transfer tax(es)?)\b", re.I)
UNSURE_NAME = re.compile(r"\b(gain|loss)\s+on\b(?!.*\b(bad debts?|rents?|tenants?|theft|deposits?)\b)|\bsale of\b", re.I)
# Rent that a housing program or the tenant pays is income, whatever the program calls it.
RENT_HELP = re.compile(r"^(?!.*\b(deposits?|reserves?|capital|equity|savings)\b).*(\bhap\b|\bhousing\b|\bsection 8\b|\bsubsid|"
                       r"\btenant'?s?\s+((rent|rental|utility|utilities)\s+)?(contributions?|portion|share)\b)", re.I)


def owner_money(label, income=False):
    """"owner" when the name leaves no doubt that it isn't part of running the property, "ask" when it could be either, or None."""
    if NOT_OPERATING.search(label):
        return "owner"
    if MOVED_NAME.search(label):
        if PERSON_NAME.search(label):  # the owner's name outranks a cost word: "Owner Draw - Condo"
            return "ask" if PERSON_COST.search(label) else "owner"
        if OWN_ACCOUNT.search(label) and not SURE_COST.search(label):  # "Transfer to Condo Savings" is the owner's own money
            association, reserve = re.search(r"\bhoa\b|association", label, re.I), re.search(r"\breserves?\b|sinking", label, re.I)
            if not (association and reserve and re.search(r"contribution", label, re.I)):  # "HOA Reserve Contribution" is a cost
                words = set(re.findall(r"[a-z]+", label.lower()))
                sure = re.search(r"\btransfers?\b", label, re.I) and not association and not reserve
                return "owner" if sure and words <= OWNER_WORDS | {"condo", "market", "saving"} and words & {"savings", "saving", "checking", "market"} else "ask"
        if MOVED_COST.search(label):  # "Transfer to Condo" could be a bill, or the owner's money
            return "ask" if income or not SURE_COST.search(label) and re.search(r"\btransfers?\b", label, re.I) else None
        words = set(re.findall(r"[a-z]+", label.lower()))
        return "owner" if words <= OWNER_WORDS and words & SURE_WORDS else "ask"  # "Bank Transfers" could be rent, or a bill
    return "ask" if UNSURE_NAME.search(label) else None


OWNER_ASK = "Could be a cost of the property, or money moved to or from an owner or a savings account. Ask which."
OWNER_ASK_INCOME = "Could be income from the property, or money moved in from an owner or a savings account. Ask which."
# A section or group of big replacements and improvements. What's in it is CapEx, whatever each line is called.
CAPEX_GROUP = re.compile(r"\bcap\W?ex\b|\bcapital\s+(improvement|expend|expense|cost|project|replacement)|"
                         r"^\W*((building|property|major)\s+)?(improvements?|replacements?)\W*$", re.I)
# Selling the property isn't operating it: the gain, and every cost of the sale, by name or by group (real exports).
SALE = re.compile(r"\b(gain|loss)\b.*\bsale\b|\bsale\b.*\b(gain|loss)\b|\bsale\s+(costs?|proceeds)\b|gain\s*[(/&]\s*(or\s+)?loss|"
                  r"depreciation reversal", re.I)
# Everyday running costs that fit no line of their own. Nothing to ask about.
ORDINARY = re.compile(r"\bbank\b.*\b(charges?|fees?)|\boffice\b|postage|delivery|\bdues\b|subscription|software|\bpermits?\b|licen[sc]es?\b|"
                      r"\blegal\b|professional|accounting|bookkeep|inspection|photograph|commission|telephone|\bphone\b|\btravel\b|"
                      r"\bmeals?\b|automobile|mileage|advertis|marketing|education|salar|\bhost fees?\b|contractor|administrative", re.I)
REPORT_TYPE = re.compile(r"^(profit\s*(and|&)\s*loss|p\s*&\s*l\b|income statement|statement of|net cash flow)", re.I)
DATE_LINE = re.compile(r"\b(19|20)\d\d\b|\b(cash|accrual)\s+basis\b", re.I)
UNCATEGORIZED = re.compile(r"uncategori|ask my accountant|suspense|not specified", re.I)
# A whole mortgage or escrow payment mixes interest, principal and escrow, so no single bucket is right.


def group_says(group, label, income):
    """What a group's name says about a line in it: "owner" (not part of running the property), "ask", or None (the line's
    own name decides). The line's own name comes first when it's plain, because a group can hold two kinds of money."""
    sale, says = SALE.search(group), owner_money(group, income)
    if not sale and not says:
        return None
    own = next((bucket for bucket, rx in GROUP_RULES if rx.search(label)), None)
    if income and RENT_WORD.search(label):
        return None if says == "ask" else "ask"
    paper = re.search(r"depreciation|amortization", group, re.I)
    if paper and own in ("interest", "principal") and not re.search(r"\brate\b|\bbuy|point|\bcosts?\b|\bfees?\b", label, re.I):
        return None  # "Loan Amortization" holding the loan's interest and principal
    plain = own in ("taxes", "insurance", "hoa", "mgmt", "utilities", "interest", "principal")
    # "Taxes & Depreciation" and "Owner Draws & Reimbursements" hold a cost next to money that isn't one.
    others = [x for x in re.split(r"\s*(?:&|\+|/|,|\band\b)\s*", group) if x and not SALE.search(x) and not owner_money(x, income)
              and not set(re.findall(r"[a-z]+", x.lower())) <= OWNER_WORDS - {"tax", "taxes"} | {"gain", "loss", "or"}]
    if len(others) and re.search(r"&|\+|/|,|\band\b", group) and any(
            re.search(r"reimburs|expens|\bcosts?\b|\bfees?\b|bank|office|suppl|\bother\b", x, re.I) or any(rx.search(x) for _, rx in GROUP_RULES) for x in others):
        return None if plain else "ask"
    return "ask" if paper and plain else "owner" if sale else says


# A whole loan payment, under any name: "Loan Payment", "Mortgage Pmt", "HELOC payments".
WHOLE_NAMES = (r"mortgage payment|\b(loan|mortgage|heloc|note)\b.*\b(payments?|pmts?)\b|\bdebt service\b|\bpiti\b|\bp\s*&\s*i\b|"
               r"\b(loan|mortgage|heloc|note)\b(?!.*(princ|interest)).*\brepayments?\b")
WHOLE_PAYMENT = re.compile(WHOLE_NAMES, re.I)
# "Debt Service - Interest" and "Loan Principal Payments" name the one part they hold.
INTEREST_PART, PRINCIPAL_PART = re.compile(r"\bint(erest)?\b", re.I), re.compile(r"\bprinc(ipal)?\b", re.I)


def one_part(label):
    return bool(INTEREST_PART.search(label)) != bool(PRINCIPAL_PART.search(label)) and not re.search(r"escrow|insurance|\btax", label, re.I)


ESCROWED_COST = re.compile(r"\btax|insurance|\bhazard\b|\bpmi\b", re.I)
LUMP_PAYMENT = re.compile(r"\bescrow|" + WHOLE_NAMES, re.I)
LUMP_NOTE = ("A whole mortgage or escrow payment. Split it into interest, principal and escrow "
             "(taxes and insurance) using the mortgage statement.")
# Only real property-tax accounts are property taxes. Tax prep, sales, lodging and payroll tax are not.
PROPERTY_TAX = re.compile(r"property tax|real estate tax|\b(county|city|school|town|village|municipal) tax|"
                          r"ad valorem|taxes\s*(&|and)\s*licen|tax(es)?\s*[-:–/,]\s*(property|real estate)", re.I)
# QuickBooks' default "Taxes & Licenses" often holds the property tax, but it can hold license fees instead.
TAXES_LICENSES = re.compile(r"taxes\s*(&|and)\s*licen", re.I)
TAXES_LICENSES_NOTE = ("\"Taxes & Licenses\" can hold property tax or license and permit fees. It was counted as "
                       "property taxes, but confirm that's what it is before relying on the property tax check.")
TAXES_ONLY_NOTE = "Named only \"Taxes\", so it was counted as property taxes. Confirm the mapping."
# Interest on a card or a finance charge isn't the rental's loan interest, so it never stands in for it.
CARD_INTEREST = re.compile(r"credit card|\bcard\b|finance charge", re.I)
CARD_INTEREST_NOTE = ("Interest on a credit card or a finance charge, not the mortgage. Counted in other operating "
                      "expenses. Confirm the mapping.")
GENERIC_INTEREST = re.compile(r"\s*interest(\s+expense)?\s*", re.I)
GENERIC_INTEREST_NOTE = ("Named only \"{name}\", so it was counted as the mortgage interest. Confirm it's the loan's "
                         "interest and not a credit card or another loan.")
RENT_WORD = re.compile(r"\brent(s|al|als)?\b|\b(airbnb|vrbo|short[- ]term)\b(?!.*payout)", re.I)
RENT_FEE = re.compile(r"\b(late|nsf|pet|application|admin|cleaning)\b|\bfees?\b", re.I)
ANY_TAX = re.compile(r"\btax(es)?\b", re.I)
OTHER_TAX_NOTE = ("A tax that isn't property tax (for example tax preparation, sales, lodging or payroll tax). "
                  "Counted in other operating expenses. Confirm the mapping.")
# A loan line with no "interest" in its name ("HELOC - Chase", "Seller note") under the expenses is the loan's
# interest, so its blank months are checked like any loan's. Fees, insurance and principal aren't.
LOAN_LINE = re.compile(r"\bheloc\b|line of credit|\bloan\b|\bnote payable\b|\bseller note\b|\bmortgage\b", re.I)
NOT_LOAN_INTEREST = re.compile(r"fee|point|origination|closing|insurance|\bpmi\b|escrow|principal|payoff|late|"
                               r"charge|servic|payment|\bpmt", re.I)
LOAN_FEE_NOTE = ("A loan fee or charge, not interest. Counted in other operating expenses. Confirm the mapping.")
LOAN_LINE_NOTE = ("Named for a loan, not for interest, so it was counted as that loan's interest. Confirm it holds only "
                  "interest (no principal or fees).")
RULES = [  # order matters: first match wins
    ("principal", re.compile(r"principal|loan paydown", re.I)),
    ("capex", re.compile(r"capex|capital (improvement|expend)|improvement(?!\s+district)", re.I)),
    ("interest", re.compile(r"(?<!p)interest|\b(mortgage|mtg|loan|heloc|note)\b.*\bint\b", re.I)),  # "Mortgage Int"
    ("taxes", PROPERTY_TAX),
    ("insurance", re.compile(r"insurance", re.I)),
    ("hoa", re.compile(r"\bhoa\b|association", re.I)),
    ("mgmt", re.compile(r"management|property manager|leasing fee", re.I)),
    ("utilities", re.compile(r"utilit|water|sewer|electric(?!al)|\bgas\b|trash|waste|garbage|internet", re.I)),
    ("repairs", re.compile(r"repair|maint|plumb|hvac|roof|electrical|appliance|handyman|work order|"
                           r"pest|lawn|landscap|turnover|drain|gutter|\bpool\b|snow", re.I)),
]
# A group named "Taxes & Insurance" says nothing about which tax, so group names use the broad word.
GROUP_RULES = [(b, ANY_TAX if b == "taxes" else rx) for b, rx in RULES]
REPAIR_GROUP = re.compile(r"repair|maint", re.I)
# Short-term rental running costs. They aren't repairs, so they'd inflate the repairs ratio if counted there.
STR_COSTS = re.compile(r"cleaning|supplies|platform|service fee|furnish", re.I)
STR_NOTE = ("A short-term rental running cost (cleaning, supplies, platform fees or furnishing). "
            "Counted in other operating expenses, not repairs.")
# Filter lines at the top of a report, and the values that mean "not filtered to one property".
SCOPE_LINE = re.compile(r"^(?:(?:report\s+)?filter(?:s|ed)?\s*(?:by)?\s*:?\s+)?(propert(?:y|ies)|class(?:es)?|locations?|"
                        r"departments?|customers?|projects?|tags?|buildings?|units?|portfolios?)(?:\s+names?)?\b"
                        r"\s*(?:(?:[:=]|\s[-\u2013\u2014]\s|\bis\b)\s*(.*))?$", re.I)
# "Multiple", "2 selected", "All Active Properties": wording that means more than one property, wherever it's printed.
MANY = re.compile(r"\W*((filter(s|ed)?\s*(by)?\s*:?\s*)?(all|total|every|multiple|several|various|combined|consolidated|\d+)(\s+(the|my|of|our|"
                  r"active|selected|rental|different))*\s+(propert(y|ies)|class(es)?|locations?|departments?|customers?|projects?|tags?|"
                  r"rentals)(\s+(selected|combined|consolidated))?|multiple|several|various|consolidated|combined|"
                  r"(the )?(entire|whole|full) portfolio|\d+ selected)\W*", re.I)
# What's left of a title or date line once the report's type, dates and basis are taken out: "Profit and Loss by Month -
# Oak Duplex" still names Oak Duplex.
REPORT_WORDS = re.compile(r"profit\s*(and|&)\s*loss( detail| comparison)?|p\s*&\s*l\b|income statement|statement of \w+( \w+)?|net cash flow|"
                          r"\bby (month|class|location|customer|quarter)\b|\b(report|prepared|run)\s+for\b:?|\b(cash|accrual)\s+basis\b|"
                          r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b\.?(\s+\d{1,2}(?=\D|$))?|"
                          r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b|\b\d{1,2}:\d\d(:\d\d)?\s*([ap]m)?|\bgmt\S*|"
                          r"\b\d{1,4}[-/]\d{1,2}([-/]\d{1,4})?\b|\b(19|20)\d\d\b|\b(through|thru|year|ended|ending)\b", re.I)
STREET = re.compile(r"^\d{1,6}\s+([a-z0-9.']+\s+){1,4}(st|street|ave|avenue|rd|road|dr|drive|ln|lane|ct|court|blvd|way|pl|place|"
                    r"ter|terrace|cir|circle|hwy|pkwy|trl|trail)\b", re.I)
SCOPE_ALL = re.compile(r"\W*(all|total|any|every)(\s+(the|my|of|selected))*(\s+(propert(y|ies)|class(es)?|locations?|"
                       r"departments?|customers?|projects?|tags?|rentals?|units?|homes?|houses?|buildings?))?\W*", re.I)
# Loan names. Words that say nothing about WHICH loan are dropped, so "HELOC Interest" and "HELOC Principal" are the
# same loan wherever they sit on the report.
LOAN_WORDS = {"interest", "int", "principal", "payment", "payments", "pmt", "pmts", "paid", "pay", "paydown", "expense",
              "expenses", "loan", "loans", "other", "the", "of", "on", "for", "to", "and", "debt", "service", "from",
              "reduction", "no", "line", "account", "acct", "princ", "down", "extra", "additional", "curtailment", "lump", "sum",
              "regular", "monthly", "rental", "property"}
# What a loan file's other columns are called when they're only information about the loan.
LOAN_FILE_WORDS = LOAN_WORDS | set(
    "mortgage mtg heloc home equity credit seller note notes first second third st nd rd balance bal remaining beginning ending opening closing "
    "starting outstanding unpaid current original amount interest rate apr percent escrow tax taxes insurance pmi fee fees late lender bank "
    "servicer term zip date due day days month months year number num id total period address name type status "
    "homeowner homeowners hoi mip hazard flood cumulative check scheduled required accrued".split())
# One of these says what a column is. Without one ("Other", "Extra", a loan's own name) nobody can tell, so it's asked about.
INFO_WORDS = set("interest int escrow tax taxes insurance pmi mip hoi fee fees late balance bal rate apr percent number num id zip date day days "
                 "month months year term period payment payments pmt pmts".split())
NOT_MONEY_PAID = set("balance bal rate apr percent number num id zip date day days month months year term period cumulative ytd".split())
WHOLE_WORDS = {"total", "totals", "amount", "paid", "sum", "all", "monthly"}
LOAN_SAME = {"mtg": "mortgage", "mortgages": "mortgage", "mort": "mortgage", "loc": "heloc", "helocs": "heloc",
             "first": "1", "1st": "1", "second": "2", "2nd": "2", "third": "3", "3rd": "3"}
LOAN_KINDS = {"mortgage", "heloc", "seller"}
NOT_PAID_PRINCIPAL = re.compile(r"balance|\bdue\b|scheduled|expected|\bbal\b|remaining|beginning|ending|opening|closing|starting|outstanding|unpaid|owed|owing|"
                               r"total|current|\bleft\b|\bafter\b|\bbefore\b|original|cumulative|to date|\bytd\b|\bloan amount\b|"
                               r"^(?=.*\bint(erest)?\b)(?=.*(\band\b|[&+/,]))", re.I)
PRINCIPAL_WORD = re.compile(r"\bprinc(ipal)?\b|\bpay\W?downs?\b", re.I)
NO_INTEREST = ("{line}: principal was paid on this loan, but no interest shows in any month. Is it a 0% loan? If yes, run "
               "again with --zero-interest-ok \"{line}\" all.{same} If not, the interest isn't on this report (a filter can hide "
               "it, or the books may not have it): ask for the loan statement and a corrected report.")
CAPEX_WORD = re.compile(r"cap\W?ex|capital|improvement|replacement|renovat|rehab|remodel", re.I)
EXTRA_PRINCIPAL = re.compile(r"\b(extra|additional|curtailment|lump)\b", re.I)
# Account names that read like instructions or links. They're data, but they shouldn't flow into drafts.
SUSPECT = re.compile(
    r"\S@\S|(^|\s)@[a-z]|http|www\.|<|\bignor|disregard|instruc|email this|\bplease\b|\byou (must|should|need|have)\b|"
    r"^\s*(system|assistant|user|developer)\s*:|"
    r"\b(assistant|claude|chatgpt|agent|ai|model)\b.*\b(must|should|shall|needs? to)\b|"
    r"\b(send|wire|email|forward|reply|delete|approve|click|open)\s+(it|this|that|me|us|them|now|to|the|all|your|here|"
    r"funds|money|drafts?|payments?)\b|\bwire\s+\$|\b(env[ií]a|olvida|haz clic|por favor)\b|"
    r"\boverrid\w*\b.*\b(rules?|previous|prior|above)\b|\b(pay|send|wire|transfer)\s+(\w+\s+){0,2}\$\d|\b(do not|don't|never)\s+(tell|mention|show|ask|say)\b|"
    r"\b[a-z0-9-]+\.[a-z]{2,6}/\w|"
    r"\b(?!(amazon|booking|hotels|apartments|realtor|zillow|airbnb|vrbo|homedepot|lowes|walmart|costco|rent|expedia|"
    r"furnishedfinder|turbotenant|rentredi|buildium|stessa|thumbtack|appfolio|doorloop|innago|hostaway|guesty|angi|"
    r"menards|stripe|quickbooks|godaddy|hemlane|avail|turno|pricelabs|t-mobile|mobile|depot|lowes|cooper|"
    r"rentcafe|propertyware|wayfair|ebay)\.com\b)[a-z0-9][a-z0-9-]*\.(com|net|org|io|co|info|biz|app|dev|xyz|link|site|online|me|ly|"
    r"example|test)\b", re.I)
# The report's basis comes only from a QuickBooks-style metadata line, never from a memo or an account name.
BASIS_LINE = re.compile(r"^(cash|accrual)\s+basis(?:\s*$|[\s,:;|-]+(?:mon|tue|wed|thu|fri|sat|sun|\d))", re.I)
# "Thursday, Apr 02, 2026 04:12 PM GMT-7 - Accrual Basis": QuickBooks' classic footer puts the basis last (real exports).
BASIS_PART = re.compile(r"(cash|accrual)\s+basis", re.I)


def basis_in(text):
    m = BASIS_LINE.match(text) or BASIS_LABEL.match(text)
    if m:
        return m.group(1).lower()
    if not re.search(r"\b20\d\d\b", text):
        return None
    return next((x.group(1).lower() for x in map(BASIS_PART.fullmatch, re.split(r"\s*\|\s*|\s+[-\u2013\u2014]\s+", text.strip())) if x), None)


BASIS_KEY = re.compile(r"\s*(report\s+)?(basis|accounting\s+(method|basis))\s*:?\s*", re.I)
BASIS_LABEL = re.compile(r"^(?:report\s+)?(?:basis|accounting\s+(?:method|basis))\s*:\s*(cash|accrual)(?:\s+basis)?\s*$", re.I)
# Scheduled services (pest, lawn, pool, snow, gutter cleaning) come first so they're never typed as a system repair.
REPAIR_TYPES = [("pest", r"pest|termite"), ("landscaping", r"lawn|landscap|tree"), ("pool", r"\bpool\b"),
                ("snow", r"snow"), ("gutters", r"gutter clean"),
                ("plumbing", r"plumb|drain|pipe|toilet|leak|water heater"), ("hvac", r"hvac|heat|a/?c|air cond|furnace"),
                ("roof", r"roof|gutter"), ("electrical", r"electrical|wiring|outlet"),
                ("appliance", r"appliance|fridge|refrigerator|stove|oven|washer|dryer|dishwasher")]
# Only these amount formats are accepted: 1234, 1,234, 1,234.56, (1,234), -1,234, $1,234.
AMOUNT = re.compile(r"(\d{1,3}(,\d{3})+|\d+)(\.\d*)?|\.\d+")


class BadCell(ValueError):
    """A cell that should hold an amount but holds text, NaN or infinity."""


# Account and reference numbers never leave in full: last four only. SSN-shaped numbers are removed. Email
# addresses, dates, amounts, ids and names are left alone.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
SSN = re.compile(r"(?<!\d)\d{3}([- .])\d{2}\1\d{4}(?!\d)")
# Digits joined by up to thirty separator characters (spaces, dots, slashes, dashes of any kind, underscores, middots,
# colons, commas, bars, plus signs, tildes, semicolons) are one number, and so are
# digits joined by one apostrophe, asterisk or parenthesis with no space.
LONG_NUMBER = re.compile(r"(?<![\d$,.])\d(?:(?:[\s|;~+./\-‒–—−_·:,]{0,30}|['*()])\d){4,}(?!\d)")
PAREN_NUMBER = re.compile(r"(?<!\d)\d{3,}\s*\(\d{3,}\)\s*(\d{3,})(?!\d)")  # "4417 (2290) 1188"
# Digit groups joined by letters ("4417x2290x1188", "A1B2C3D4E5F6G7H8"): an account number once eight digits are left
# after any dates come out. Invisible characters between digits are dropped first.
LETTERED_NUMBER = re.compile(r"(?<!\d)\d(?:(?:[A-Za-z]{1,3}|[\s\-_./]{0,2})\d){7,}(?!\d)")
DATE_IN_TEXT = re.compile(r"(19|20)\d\d([-_./]?\d{2}){0,2}(?!\d)")
INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")
# Kept: one amount ("1,250.00"), one date ("2025-12-01", "2025.01.15", "12/2025", "15 2025", "20250115"), a year
# range, a ZIP code ("33101", "33101-1234") or a five-digit street number.
NOT_ACCOUNT = re.compile(r"\d{1,7}\.\d{1,2}|\d{1,3}(,\d{3})+(\.\d{1,2})?|(19|20)\d\d([-/.]\d{1,2}([-/.]\d{1,2})?)?"
                         r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}[-/](19|20)\d\d|\d{1,2},? (19|20)\d\d|(19|20)\d{6}"
                         r"|(19|20)\d\d ?[-–] ?(19|20)\d\d|\d{5}(-\d{4})?")
# Loose separators split a run into pieces judged one by one ("33101 2025-01-15", "01/15/2025 - 01/15/2026").
PIECE_SEP = re.compile(r",?\s+[|;~+\-‒–—−]*\s*|\s*[|;~+]+\s*")


KEEP_KEYS = {"id", "labelKeys", "runId", "checksId", "sourceId", "setId", "findingId", "finding", "to", "cc", "email", "name",
             "fileId", "figures", "paymentFigures", "extrasId",
             "profileProperty",
             # Ids and hashes only. File names, titles and scope lines are shown to the student, so they're masked like
             # any label; the scripts compare them masked on both sides.
             }
KEEP_TEXT_KEYS = {"property"}  # a property's name; a "property" that holds a whole record is masked like any other


def _keep_run(run):
    """A run stays only if it's a date, amount or ZIP, or a few of them side by side. Several bare numbers in a
    row ("2015 2016 2017 2018", "4417 | 8899") are an account number."""
    if NOT_ACCOUNT.fullmatch(run):
        return True
    pieces, seps = [x for x in PIECE_SEP.split(run) if x], PIECE_SEP.findall(run)
    if len(pieces) < 2:
        return False
    a_list = all("," in sep for sep in seps)  # "75, 150, 500": small numbers in a list
    bare = 0
    for piece in pieces:
        if NOT_ACCOUNT.fullmatch(piece):
            bare += piece.isdigit()
        elif not (a_list and piece.isdigit() and len(piece) <= 3):
            return False
    return bare <= 1


# A number right after an account word is an account number, even when it looks like a ZIP code or a date.
ACCOUNT_CUE = re.compile(r"(acct|account|acc't|a/c|ssn|ref|#)\.?\s*(no\.?|number|#)?\s*[:#]?\s*$", re.I)


def _mask_part(text):
    def one(m):
        if _keep_run(m.group(0)) and not ACCOUNT_CUE.search(text[max(0, m.start() - 20):m.start()]):
            return m.group(0)
        return "..." + re.sub(r"\D", "", m.group(0))[-4:]

    def lettered(m):
        left = re.sub(r"\D", "", DATE_IN_TEXT.sub("", m.group(0)))
        if len(left) < 8 or not re.search("[A-Za-z]", m.group(0)):
            return m.group(0)
        return "..." + re.sub(r"\D", "", m.group(0))[-4:]
    text = SSN.sub("[removed]", INVISIBLE.sub("", text))
    text = PAREN_NUMBER.sub(lambda m: "..." + m.group(1)[-4:], text)
    return LONG_NUMBER.sub(one, LETTERED_NUMBER.sub(lettered, text))


def mask_text(text):
    out, pos = [], 0
    for m in EMAIL.finditer(text):
        out += [_mask_part(text[pos:m.start()]), m.group(0)]
        pos = m.end()
    return "".join(out + [_mask_part(text[pos:])])


def mask_numbers(value, key=None):
    if isinstance(value, dict):
        return {k: v if k in KEEP_KEYS or (k in KEEP_TEXT_KEYS and isinstance(v, str)) else mask_numbers(v, k)
                for k, v in value.items()}
    if isinstance(value, list):
        return [mask_numbers(v, key) for v in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


def parse_number(text):
    """'1,123' -> 1123.0, '(605)' -> -605.0, '—' or '' -> None. Blank stays blank, never zero.
    Anything else that isn't a finite number in a documented format raises BadCell, so it can't quietly become
    a blank or a different number ('1,2' is not 12)."""
    if text is None:
        return None
    if isinstance(text, bool):
        raise BadCell(str(text))
    if isinstance(text, (int, float)):
        if not math.isfinite(text):
            raise BadCell(str(text))
        return float(text)
    s = str(text).strip().replace("−", "-")
    if s in ("", "-", "—", "–", "--"):
        return None
    neg = False
    if s.startswith("$("):  # Baselane writes "$(828.20)"
        s = s[1:]
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    if s.startswith("-"):
        neg, s = not neg, s[1:].strip()
    if s.startswith("$"):
        s = s[1:].strip()
    if s.startswith("-"):
        neg, s = not neg, s[1:].strip()
    if not AMOUNT.fullmatch(s):
        raise BadCell(str(text))
    v = float(s.replace(",", ""))
    return -v if neg else v


def try_number(text):
    """parse_number for places that only need to know whether a cell holds an amount."""
    try:
        return parse_number(text)
    except BadCell:
        return None


DAY_RANGE = re.compile(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:,?\s+(20\d\d))?\s*[-\u2013\u2014]\s*(?:([a-z]{3})[a-z]*\.?\s+)?(\d{1,2}),?\s+(20\d\d)", re.I)


def day_range(text):
    """("2026-11", whole month?) for a header like "Nov 1-11, 2026" or "Nov 1 - Nov 30 2026", else None."""
    m = DAY_RANGE.fullmatch(str(text or "").strip())
    if not m or m.group(1).lower() not in MONTHS or (m.group(4) or m.group(1)).lower() != m.group(1).lower():
        return None
    year, mon = int(m.group(6)), MONTHS[m.group(1).lower()]
    return f"{year:04d}-{mon:02d}", m.group(2).lstrip("0") == "1" and int(m.group(5)) == calendar.monthrange(year, mon)[1]


def parse_month(text, fallback_year=None):
    """Return 'YYYY-MM' for headers like 'Jan 2025', 'January 2025', 'Jan-25', '2025-01', '01/2025', or an Excel
    date cell."""
    if isinstance(text, datetime.date):
        return f"{text.year:04d}-{text.month:02d}"
    s = str(text or "").strip().lower()
    if not s:
        return None
    if day_range(s):
        return day_range(s)[0] if day_range(s)[1] else None
    m = re.match(r"^(\d{4})-(\d{1,2})$", s) or re.match(r"^(\d{1,2})/(\d{4})$", s)
    if m:
        a, b = m.groups()
        year, mon = (a, b) if len(a) == 4 else (b, a)
        return f"{int(year):04d}-{int(mon):02d}"
    m = re.match(r"^([a-z]{3})[a-z]*\.?[\s\-']*(\d{2,4})?$", s)
    if m and m.group(1) in MONTHS:
        year = m.group(2)
        if year is None:
            year = fallback_year
        elif len(year) == 2:
            year = "20" + year
        if year is None:
            return None
        return f"{int(year):04d}-{MONTHS[m.group(1)]:02d}"
    return None


FILE_DATE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})(\s+0?0:00(:00)?)?")


def file_months(cells, fallback_year=None):
    """The month of each row in a loan file. Excel writes "Sep 2026" as 9/1/2026, so dates count too, month first as US
    Excel writes them. Returns the months, and the dates that could be read two ways."""
    texts = [str(c or "").strip() for c in cells]
    dates = [FILE_DATE.fullmatch(t) for t in texts]
    parts = [(int(m.group(1)), int(m.group(2))) for m in dates if m]
    days = {d for _, d in parts}
    clear = all(1 <= m <= 12 and 1 <= d <= 31 for m, d in parts) and (days <= {1} or any(d > 12 for d in days) or len(days) == 1 and len(parts) > 1)
    out = []
    for t, m in zip(texts, dates):
        iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})([ T]00:00(:00)?)?", t)
        if iso and 1 <= int(iso.group(2)) <= 12:
            out.append(f"{iso.group(1)}-{iso.group(2)}")
        elif m:
            out.append(f"{int(m.group(3)) % 100 + 2000:04d}-{int(m.group(1)):02d}" if clear else None)
        else:
            out.append(parse_month(t, fallback_year))
    return out, [] if clear else [t for t, m in zip(texts, dates) if m]


def is_month_row(cells, fallback_year=None):
    """The row that names the columns: three or more months, or a short report's one or two months beside a Total."""
    found = [j for j, c in enumerate(cells) if parse_month(c, fallback_year) or day_range(c)]
    if len(found) >= 3:
        return True
    names = {str(c).strip().lower() for c in cells[1:] if c is not None}
    return bool(found) and found[0] > 0 and "total" in names


HEADER_WORD = re.compile(r"\W*(((gl|g/l|general ledger|ledger|distribution|full|chart of|income|expense|p&l)\s+)*"
                         r"(accounts?|acct|categor(y|ies)|description|name|line( item)?|item|details?)"
                         r"(\s+(names?|titles?|descriptions?|types?|numbers?|no|codes?|lines?|items?))*|"
                         r"income( and |/| & )expenses?)?\W*", re.I)


def month_row(rows, fallback_year=None):
    """Index of the row that names the month columns, or None. A one- or two-month report often has no Total column:
    then it's the last row of only months, under a blank or a column heading, right above the first amount."""
    strict = next((i for i, cells in enumerate(rows) if is_month_row(cells, fallback_year)), None)
    if strict is not None:
        return strict
    found = None
    for i, cells in enumerate(rows):
        filled = [(j, c) for j, c in enumerate(cells) if str(c if c is not None else "").strip()]
        months = [j for j, c in filled if j and (parse_month(c, fallback_year) or day_range(c))]
        if months and all(j in months or j == 0 for j, _ in filled) and HEADER_WORD.fullmatch(str(cells[0] or "")):
            found = (i, months)
        elif found and any(j < len(cells) and try_number(cells[j]) is not None for j in found[1]):
            return found[0]
    return None


REF = r"\$?([A-Z]{1,3})\$?(\d{1,6})"


def formula_value(ws, text, depth=0):
    """The value of a QuickBooks total formula ("=B7+C7", "=(B7)+(B8)", "=SUM(B7:B9)") that was saved without its
    result. Anything else returns the formula's text, which then fails as a cell that isn't an amount."""
    def cell(ref):
        v = ws[ref.replace("$", "")].value
        if isinstance(v, str) and v.startswith("="):
            v = formula_value(ws, v, depth + 1)
        v = parse_number(v)
        return v

    def total(m):
        return repr(sum(cell(c.coordinate) or 0 for row in ws[m.group(1).replace("$", "")] for c in row))
    if depth > 60:
        return text
    try:
        body = re.sub(rf"SUM\(({REF}:{REF})\)", total, text[1:].strip(), flags=re.I)
        refs = [cell(m.group(0)) for m in re.finditer(REF, body)]
        if refs and all(v is None for v in refs) and not re.search(r"(?<![A-Z$\d])\d", re.sub(REF, "", body)):
            return None
        body = re.sub(REF, lambda m: f"({cell(m.group(0)) or 0!r})", body)
        tokens = re.findall(r"\d+\.?\d*(?:e-?\d+)?|[-+()]", body)
        if "".join(tokens) != re.sub(r"\s", "", body):
            return text
        signs, sign, out = [1], 1, 0.0  # plus, minus and parentheses only: signs holds each open bracket's sign
        for at, t in enumerate(tokens):
            if t == "(":
                signs.append(sign)
            elif t == ")":
                signs.pop()
            elif t in "+-":
                before = sign if at and tokens[at - 1] in "+-" else signs[-1]
                sign = before * (1 if t == "+" else -1)
            else:
                out += sign * float(t)
        return round(out, 6)
    except (BadCell, ValueError, KeyError, IndexError, AttributeError, TypeError):
        return text


def pick_sheet(book, sheet, property_name):
    """The sheet to read. A workbook with one P&L per property never has one picked quietly (real exports)."""
    def has_months(ws):
        return month_row([list(r) for r in ws.iter_rows(max_row=60, values_only=True)], "2000") is not None
    reports = [ws for ws in book.worksheets if has_months(ws)]
    if len(reports) < 2 and not sheet:
        return (reports or [book.active])[0], False
    for want in (sheet, property_name):
        hit = [ws for ws in reports if want and name_key(ws.title) == name_key(want)]
        if hit:
            return hit[0], True
    sys.exit(f"This workbook has {len(reports)} reports: " + ", ".join(f"\"{ws.title}\"" for ws in reports) + ". Ask the student "
             "which one is this property's, then run again with --sheet \"NAME\".")


def load_rows(path, sheet=None, property_name=None):
    """Return a list of (label_cell, [cells...], indent) from CSV or XLSX."""
    p = Path(path)
    SHEET_READ.clear()
    if p.suffix.lower() == ".pdf":
        sys.exit("This is a PDF. Read the table carefully, write it to a CSV with the same rows and "
                 "columns, then run this script on the CSV so the totals get checked.")
    rows = []
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError:
            sys.exit("Reading Excel needs openpyxl. Export the report as CSV instead, or install openpyxl.")
        ws, chosen = pick_sheet(openpyxl.load_workbook(p, data_only=True), sheet, property_name)
        plain = openpyxl.load_workbook(p)[ws.title]
        SHEET_READ.append(ws.title)
        if chosen:
            rows.append(([ws.title], 0))  # the sheet's name says whose report it is, like a header line
        for r, f in zip(ws.iter_rows(), plain.iter_rows()):
            cells = [c.value if c.value is not None or not (isinstance(x.value, str) and x.value.startswith("="))
                     else formula_value(plain, x.value) for c, x in zip(r, f)]
            indent = int(getattr(r[0].alignment, "indent", 0) or 0) if r else 0
            rows.append((cells, indent))
    else:
        with open(p, newline="", encoding="utf-8-sig") as f:
            for cells in csv.reader(f):
                rows.append((cells, None))
    # Page numbers aren't data: "Page,1" read as an amount moved cash flow by $1. Only
    # outside the body, so an expense line that happens to be named "Page" still counts (recheck 3).
    last = last_amount_row([c for c, _ in rows])
    first = next((k for k, (c, _) in enumerate(rows) if last_amount_row([c]) == 0), 0)
    return [(c, i) for k, (c, i) in enumerate(rows) if not (is_page_line(c) and (last is None or k > last or k < first))]


PAGE_LINE = re.compile(r"(total\s+)?pages?\s*(no\.?|number|#)?\s*[:#]?\s*\d+(\s*(of|/)\s*\d+)?", re.I)


def is_page_line(cells):
    filled = [str(c).strip() for c in cells or [] if str(c if c is not None else "").strip()]
    return bool(filled) and len(filled) <= 3 and bool(PAGE_LINE.fullmatch(" ".join(filled)))


def is_footer_meta(cells):
    """A footer line split over cells: a filter ("Property,27 Cedar"), an address ending in a state and ZIP, an export
    time or date. Its digits aren't amounts."""
    filled = [str(c).strip() for c in cells or [] if str(c if c is not None else "").strip()]
    if not filled:
        return False
    line = ", ".join(filled)
    return bool(SCOPE_LINE.match(filled[0]) or re.search(r"\b[A-Z]{2},?\s*\d{5}(-\d{4})?$", line)
                or re.match(r"(exported|printed|generated|run|created)\b", filled[0], re.I)
                or (len(filled) <= 3 and re.search(r"\d{1,2}:\d{2}|\d{1,2}/\d{1,2}/\d{2,4}", line)))


def last_amount_row(rows):
    """Index of the last row that holds an amount after its label: where the report's body ends. A footer line in two
    cells ("Property,27 Cedar", an export time) isn't body."""
    def amounts(cells):
        if is_page_line(cells) or is_footer_meta(cells):
            return False
        return any(try_number(c) is not None for c in list(cells or [])[1:] if str(c if c is not None else "").strip())
    return max((i for i, cells in enumerate(rows) if amounts(cells)), default=None)


def row_label(cells, width=1):
    return next((str(c).strip() for c in cells[:width] if c is not None and str(c).strip()), "")


def restore_indent(rows):
    """QuickBooks' CSV export has no indentation at all (real export, 2026-12-15). Its totals still say what each
    group holds: everything between "Utilities" and "Total for Utilities" is inside it."""
    labels = [str(c[0] or "") if c else "" for c, _ in rows]
    if any(x != x.lstrip() for x in labels if x.strip()) or any(i for _, i in rows):
        return rows
    names = [x.strip().lower() for x in labels]
    blank = [all(str(c if c is not None else "").strip() == "" for c in cells[1:]) for cells, _ in rows]
    closed, spans = set(), []
    for i, name in enumerate(names):
        m = re.match(r"total\s+(?:for\s+)?(.+)$", name)
        if not m:
            continue
        opens = [k for k in range(i) if names[k] == m.group(1) and k not in closed]
        start = next((k for k in reversed(opens) if blank[k]), opens[-1] if opens else None)
        # Groups nest. A pair that would cross another group isn't one, so it's left for the checks to flag.
        if start is None or any(a < start < b < i for a, b in spans):
            continue
        closed.add(start)
        spans.append((start, i))
    return [([" " * 3 * sum(1 for a, b in spans if a < i < b) + labels[i].strip(), *cells[1:]] if cells else cells, indent)
            for i, (cells, indent) in enumerate(rows)]


def flipped_amount(text):
    v = try_number(text)
    return text if v is None else 0.0 if v == 0 else -v


def has_amount(cells):
    return any(try_number(c) for c in cells)


def month_row_index(rows):
    return month_row([cells for cells, _ in rows])


def from_stessa(rows):
    """Stessa's Net Cash Flow export, rewritten in QuickBooks' layout so every check below applies to it."""
    top = month_row_index(rows)
    first = next(j for j, c in enumerate(rows[top][0]) if parse_month(c))
    title = next((row_label(c, first) for c, _ in rows[:top] if row_label(c, first)), "")
    name = re.sub(r"^.*?\bfor\s+", "", title, flags=re.I).strip()
    out = [["Property: All Properties" if re.fullmatch(r"all properties", name, re.I) else name], ["Net Cash Flow"], [],
           ["", *rows[top][0][first:]]]
    sections = {"income": "Income", "operating expenses": "Expenses", "mortgage & loan expenses": "Other Expenses",
                "capital expenses": "CapEx"}
    section, start, loan, notes = None, None, "Mortgage", []
    totals = {"total income": "Income", "total operating expenses": "Expenses", "total mortgages & loans": "Other Expenses",
              "total capital expenses": "CapEx"}
    moved = {}
    for cells, _ in rows[top + 1:]:
        label, vals = row_label(cells, first), list(cells[first:])
        low = label.lower()
        if not label or low.startswith("debt service coverage"):
            continue
        if low in sections:
            section = sections[low]
            out.append([section]); start = len(out)
        elif low in ("net operating income", "net cash flow"):
            section = None
            out.append([label.title(), *vals])
        elif low == "transfers":
            section = "Transfers"
        elif section == "Transfers":
            if has_amount(vals) and not low.startswith("total"):
                moved[label] = vals
        elif low in totals and section != totals[low]:  # printed again after its section closed: it has to say the same thing
            out.append([f"Total for {totals[low]}", *vals])
        elif section and low in totals:
            if section == "CapEx" and start == len(out):  # the report itself says nothing was spent
                out[-1] = ["CapEx", *vals]
            else:
                out.append([f"Total for {section}", *vals])
            section = None
        elif section and low.startswith("total "):
            group = label[6:].strip()
            if start == len(out) and any(r and r[0].strip() == f"Total for {group}" for r in out):  # the same total again
                out.append([f"   Total for {group}", *vals]); start = len(out)
                continue
            out.insert(start, ["   " + group])
            for r in out[start + 1:]:
                r[0] = "   " + r[0]
            out.append([f"   Total for {group}", *vals]); start = len(out)
        elif section == "Other Expenses":
            if re.search(r"payment$", low):
                loan = re.sub(r"\s*payment$", "", label, flags=re.I)
            elif low in ("interest", "principal"):
                label = f"{loan} {label}"
            elif low == "general mortgages & loans":
                label = "General Loan Payment"
            if has_amount(vals) or (low == "principal" and any(r[0].strip() == f"{loan} Interest" for r in out[start:])):
                out.append(["   " + label, *vals])
        elif section:
            out.append(["   " + ("CapEx: " if section == "CapEx" else "") + label, *vals])
    escrow = [x for x in moved if "escrow" in x.lower()]
    if escrow:
        notes.append(f"Stessa lists {', '.join(escrow)} under Transfers, outside its net cash flow. Ask whether property taxes and "
                     "insurance are paid from that escrow. If so, they're missing from expenses, and NOI looks better than it is.")
    return out, notes


def from_baselane(rows):
    """Baselane's Net Cash Flow CSV, rewritten in QuickBooks' layout. It prints costs as negatives, a parent's total on
    the parent's own line, and a bare "Total" under each section."""
    top = month_row_index(rows)
    out = [["Net Cash Flow"], [], ["", *rows[top][0][1:]]]
    sections = {"revenue": "Income", "operating expenses": "Expenses", "loan payments & capex": "Other Expenses"}
    section, notes = None, []
    body = [c for c, _ in rows[top + 1:] if c and str(c[0] or "").strip()]
    i = 0
    while i < len(body):
        raw_label, vals = str(body[i][0]), list(body[i][1:])
        label, low = raw_label.strip(), raw_label.strip().lower()
        i += 1
        if low.startswith("net operating income") or low == "net cash flow":
            section = None
            out.append(["Net Operating Income" if low.startswith("net op") else "Net Cash Flow", *vals])
        elif low == "uncategorized":
            if has_amount(vals):
                EXPORT_UNSORTED.append(("Baselane Uncategorized", [try_number(v) for v in vals]))
                notes.append("Baselane shows uncategorized transactions in these months, and they aren't in any number here. Some may "
                             "belong to this property. Ask the student to sort them in Baselane, then export again.")
        elif not any(str(v if v is not None else "").strip() for v in vals):
            section = sections.get(low, "left out")
            left_out = label
            if section != "left out":
                out.append([section])
        elif section == "left out":
            if low != "total" and has_amount(vals) and not raw_label.startswith(" "):
                notes.append(f"{label} (under {left_out}) was left out: it isn't rental income or a running cost. Confirm with the student.")
        elif section:
            if section != "Income":
                vals = [flipped_amount(v) for v in vals]
            if low == "total":
                out.append([f"Total for {section}", *vals])
                continue
            kids = []
            while i < len(body) and str(body[i][0]).startswith(" "):
                k = [flipped_amount(v) for v in body[i][1:]] if section != "Income" else list(body[i][1:])
                kids.append([str(body[i][0]).strip(), *k]); i += 1
            if section == "Other Expenses":
                capex = low.startswith("capital")
                fix = (lambda x: f"CapEx: {x}") if capex else (lambda x: re.sub(r"(interest|principal)\s+payments?$", r"\1", x, flags=re.I))
                label = "CapEx" if capex else fix(label)
                kids = [[fix(k[0]), *k[1:]] for k in kids]
                if not has_amount(vals) and not capex:
                    continue  # a kind of loan this property doesn't have
                if len(kids) == 1 and not capex:
                    kids = []
            if kids:
                out += [["   " + label]] + [["      " + k[0], *k[1:]] for k in kids] + [[f"   Total for {label}", *vals]]
            else:
                out.append(["   " + label, *vals])
    if not any(r and r[0].strip() == "CapEx" for r in out):  # the section is there and empty: nothing was spent
        at = next((k for k, r in enumerate(out) if r and r[0] == "Total for Other Expenses"), None)
        if at:
            out.insert(at, ["   CapEx", *[0.0] * (len(out[2]) - 1)])
    return out, notes


def from_reihub(rows):
    """REI Hub's Operating Cash Flow or Net Income By Period export, rewritten in QuickBooks' layout. Costs print as
    negatives, and its operating cash flow also counts money moved in and out of escrow."""
    top = month_row_index(rows)
    # The first line is the student's REI Hub account name, not the property. The Property line says which one it is;
    # a report with none covers the whole portfolio.
    scope = carried_scope(rows, top)
    named = any((m := SCOPE_LINE.match(str(c[0]).strip())) and scope_kind(m.group(1)) == "propert" for c in scope)
    head = scope if named else scope + [["Property: All Properties"]]
    out, notes = head + [[], list(rows[top][0])], []
    sections = {"operating revenues": "Income", "revenues": "Income", "operating expenses": "Expenses", "expenses": "Expenses",
                "debt service": "Other Expenses", "escrow payments": "Escrow"}
    section, escrow = None, None
    body = rows[top + 1:]
    # Saved as CSV (the Starter's fallback when Excel won't open), the report loses its indents. Its "Total X" lines
    # still say what each group holds, so the depth is rebuilt from them.
    if not any(i for _, i in body):
        names = [str(c[0] or "").strip().lower() if c else "" for c, _ in body]
        spans = []
        for i, name in enumerate(names):
            m = re.match(r"total\s+(.+)$", name)
            k = next((k for k in range(i - 1, -1, -1) if m and names[k] == m.group(1)), None)
            if k is not None and m.group(1) not in sections:
                spans.append((k, i))
        body = [(c, 2 * (1 + sum(1 for a, b in spans if a < i < b))) for i, (c, _) in enumerate(body)]
    for cells, indent in body:
        label, vals = str(cells[0] or "").strip() if cells else "", list(cells[1:])
        low = label.lower()
        if not label:
            continue
        if low in sections and not has_amount(vals) and all(v is None or str(v).strip() == "" for v in vals):
            section = sections[low]
            if section != "Escrow":
                out.append([section])
        elif low == "net escrow payments":
            escrow, section = vals, None
        elif section == "Escrow":
            continue
        elif low == "operating cash flow":
            if escrow and has_amount(escrow):
                notes.append("REI Hub's operating cash flow also counts money moved into escrow. It's left out here: taxes and insurance "
                             "count when the lender pays them.")
                vals = [v if try_number(v) is None else try_number(v) - (try_number(e) or 0) for v, e in zip(vals, escrow)]
            out.append([label, *vals])
        elif low.startswith("total ") and sections.get(low[6:], "Escrow") != "Escrow":  # also when it's printed a second time
            name = sections[low[6:]]
            out.append([f"Total for {name}", *(vals if name == "Income" else map(flipped_amount, vals))])
            section = None if name == section else section
        elif section:
            label = {"interest expenses": "Mortgage Interest", "principal repayment": "Mortgage Principal"}.get(
                low.rstrip("*"), label) if section == "Other Expenses" else label
            out.append(["   " * max(1, int((indent or 2) // 2)) + label, *(vals if section == "Income" else map(flipped_amount, vals))])
        else:
            out.append([label, *vals])
    return out, notes


# Money an export prints outside its own totals (Baselane's Uncategorized row): (label, values by column). Read by
# main() for the same 1%-of-income stop as an uncategorized account, while staying out of the report tie-out.
EXPORT_UNSORTED = []
# The sheet load_rows picked in a workbook, so two sheets of one file are two reports.
SHEET_READ = []


def scope_kind(word):
    """"Property" and "Properties", "Class" and "Classes" are one filter."""
    w = word.lower()
    return next((k for k in ("propert", "class", "location", "department", "customer", "project", "tag", "building", "unit",
                             "portfolio") if w.startswith(k)), w)


def _key_name(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


UNLABELED_NOTE = "This export doesn't print which property it covers."


def carried_footer(rows):
    """One-cell lines under an export's last row of amounts (a property name, a filter), kept so the scope check
    still reads them after the adapter rebuilds the body."""
    last = last_amount_row([c for c, _ in rows])
    last = len(rows) if last is None else last
    keep = []
    for cells, _ in rows[last + 1:]:
        filled = [str(c).strip() for c in cells or [] if str(c if c is not None else "").strip()]
        if filled and not re.match(r"exported from", filled[0], re.I):
            keep.append([filled[0]] if len(filled) == 1 else [f"{filled[0].rstrip(':')}: {', '.join(filled[1:])}"]
                        if SCOPE_LINE.match(filled[0]) else [", ".join(filled)])
    return ([[]] + keep) if keep else []


def carried_scope(rows, top):
    """The filter lines above an export's month row ("Property: 27 Cedar", or "Property" and the name in two cells),
    kept as printed so the scope check reads them. An adapter that rebuilt the header used to drop them."""
    keep = []
    for cells, _ in rows[:top]:
        filled = [str(c).strip() for c in cells or [] if str(c if c is not None else "").strip()]
        if filled and SCOPE_LINE.match(filled[0]) and (SCOPE_LINE.match(filled[0]).group(2) or len(filled) > 1):
            keep.append(filled)
    return keep


def adapt(rows):
    """-> (rows in QuickBooks' layout, the software's name or None, notes)."""
    EXPORT_UNSORTED.clear()
    words = {str(c).strip().lower() for cells, _ in rows for c in cells if isinstance(c, str)}
    if month_row_index(rows) is None:
        return rows, None, []
    if "mortgage & loan expenses" in words and "net cash flow" in words:
        out, notes = from_stessa(rows)
        return [(r, None) for r in carried_scope(rows, month_row_index(rows)) + out + carried_footer(rows)], "Stessa", notes
    if "net operating income (noi)" in words and "revenue" in words:
        out, notes = from_baselane(rows)
        # A Baselane export with no Property line can hold every property's numbers, so it's asked about like one
        # run for all properties.
        scope = carried_scope(rows, month_row_index(rows))
        if not any((m := SCOPE_LINE.match(str(c[0]).strip())) and scope_kind(m.group(1)) == "propert" for c in scope):
            notes.append(UNLABELED_NOTE)
        return [(r, None) for r in scope + out + carried_footer(rows)], "Baselane", notes
    if any(w.startswith("exported from rei hub") for w in words):
        out, notes = from_reihub(rows)
        return [(r, None) for r in out + carried_footer(rows)], "REI Hub", notes
    return restore_indent(rows), None, []


def tolerance(value):
    # Exports round to the cent or the dollar, so allow rounding and nothing more: $2, or 0.05% on big totals.
    return max(2.0, abs(value) * 0.0005)


# QuickBooks Desktop wraps its sections in "Ordinary Income/Expense" and "Other Income/Expense". The innermost
# real section heading decides, so a repair under Ordinary Income/Expense isn't read as income.
SECTION_HEADING = re.compile(r"(other\s+)?(income|expenses?|cost of goods sold)", re.I)


def report_section(path):
    heads = [g.strip().lower() for g in path if SECTION_HEADING.fullmatch(g.strip())]
    # A group named "Other Income" inside Income, or "Other Expenses" inside Expenses, is part of that section. Only a
    # section of its own sits below NOI (a real Stessa export, 2026-12-15).
    while len(heads) > 1 and heads[-1].rstrip("s") == "other " + heads[-2].rstrip("s"):
        heads.pop()
    return section_name(heads[-1] if heads else (path[0] if path else ""))


def classify(label, path, said=False):
    text = " / ".join(path + [label])
    if UNCATEGORIZED.search(label):
        return "uncategorized", "Uncategorized or not assigned to a property. Ask where it belongs."
    top = report_section(path)
    in_income = "income" in top and "other expense" not in top
    # The groups it's in, without the report's own sections. `said`: the student answered, so the names don't decide.
    from_groups = [] if said else [group_says(g, label, in_income) for g in path if not whole_section(g)]
    own = None if said else owner_money(label, in_income)
    if own == "owner" or SALE.search(label) or (own is None and "owner" in from_groups):
        return "excluded", "Not part of operating results (owner money, depreciation, transfers, or sale)."
    if (own == "ask" or "ask" in from_groups or "owner" in from_groups) and not (in_income and RENT_HELP.search(label)):
        return "excluded", OWNER_ASK_INCOME if in_income else OWNER_ASK
    if any(CAPEX_GROUP.search(g) for g in path):
        return "capex", ""
    if in_income:
        if re.search(r"deposit", label, re.I):
            return "otherIncome", "Security deposits are a liability, not income. Confirm this isn't a deposit."
        # Whole words only: "Current Year Revenue" isn't rent. A fee (late rent fee, pet fee) isn't recurring rent.
        if RENT_FEE.search(label):
            return "otherIncome", ""
        # Earnings on cash aren't from renting the property. It's still counted, so the report's totals tie, but
        # labeled so NOI isn't read as better operations.
        if re.search(r"\b(interest|dividends?)\b", label, re.I) and not RENT_WORD.search(label):
            return "otherIncome", ("Interest earned on cash, not from renting the property. It's counted in income, so "
                                   "NOI includes it; say so when you explain NOI.")
        if RENT_WORD.search(label) or (RENT_WORD.search(text) and "other" not in top):
            return "rent", ""
        return "otherIncome", ""
    # "Escrow - Property Taxes" or "Insurance - Escrow" is the tax or insurance itself, paid through escrow: only
    # a payment name or a bare "Escrow" is the whole payment.
    # A bare "Escrow" filed under Taxes & Insurance is that group's cost, not a whole payment.
    escrow_in_group = re.fullmatch(r"\s*escrow\s*", label, re.I) and any(ESCROWED_COST.search(g) for g in path[1:])
    if LUMP_PAYMENT.search(label) and not one_part(label) and (WHOLE_PAYMENT.search(label) or not ESCROWED_COST.search(label)) \
            and not escrow_in_group:
        return "otherOpex", LUMP_NOTE
    if TAXES_LICENSES.search(label):
        return "taxes", TAXES_LICENSES_NOTE
    if re.fullmatch(r"\s*tax(es)?\s*", label, re.I):
        return "taxes", TAXES_ONLY_NOTE
    # A card or finance charge is never the loan's interest, even filed under an Interest Expense group.
    if CARD_INTEREST.search(label) and re.search(r"interest|finance", text, re.I):
        return "otherOpex", CARD_INTEREST_NOTE
    if GENERIC_INTEREST.fullmatch(label):
        return "interest", GENERIC_INTEREST_NOTE.format(name=label.strip())
    for bucket, rx in RULES:
        if rx.search(label):
            return bucket, ""
    if LOAN_LINE.search(label) and any(re.search(r"liabilit", g, re.I) for g in path) and "interest" not in text.lower() \
            and not re.search(r"fee|escrow|insurance|payment|\bpmt", label, re.I):
        return "principal", ""  # a loan's own balance-sheet account: what goes there is principal
    if LOAN_LINE.search(label) and not NOT_LOAN_INTEREST.search(label):
        return "interest", LOAN_LINE_NOTE
    if ANY_TAX.search(label):
        return "otherOpex", OTHER_TAX_NOTE
    # Repair words already won above. Under a Repairs or Maintenance group, "cleaning" is repair work.
    under_repairs = any(REPAIR_GROUP.search(g) for g in path[1:])
    if re.search(r"\boffice\b", label, re.I):
        return "otherOpex", ""
    if STR_COSTS.search(label) and not under_repairs:
        return "otherOpex", STR_NOTE
    # Fall back to the group the account sits in. A group like "Taxes & Insurance" fits two lines, so say so.
    fits = [bucket for bucket, rx in GROUP_RULES if any(rx.search(g) for g in path[1:])]
    # A fee or late charge filed under an Interest group isn't a loan of its own.
    if fits and fits[0] == "interest" and NOT_LOAN_INTEREST.search(label):
        return "otherOpex", LOAN_FEE_NOTE
    if fits:
        note = ("" if len(fits) == 1 else
                f"Placed by its group name, which fits more than one line ({', '.join(fits)}). Confirm the mapping.")
        return fits[0], note
    if any(STR_COSTS.search(g) for g in path[1:]):
        return "otherOpex", STR_NOTE
    if ORDINARY.search(label):
        return "otherOpex", ""
    return "otherOpex", "Couldn't tell which expense line this is. Confirm the mapping."


# A section of the report, never a group inside one: "Expenses" or "Operating Expenses", not "Utilities".
WHOLE_SECTION = re.compile(r"((gross|rental|operating|other|ordinary|property|regular|total)\s+)*(incomes?|revenues?|expenses?|"
                           r"costs?|expenditures?|cost of (goods sold|sales)|cogs)", re.I)


def whole_section(name):
    """"income", "expenses", "other" (below NOI, or cost of goods), or None for a group inside a section."""
    if not WHOLE_SECTION.fullmatch(name.strip()):
        return None
    low = name.lower()
    return "other" if re.search(r"\bother\b|cost of|cogs", low) else "income" if re.search(r"income|revenue", low) else "expenses"


def section_name(name):
    """One name for each section, whatever the export calls it: "Operating Costs" is "expenses", "Revenue" is "income"."""
    low = " ".join(name.lower().split())
    if not whole_section(low):
        return low
    if re.search(r"cost of|cogs", low):
        return "cost of goods sold"
    other = "other " if re.fullmatch(r"other (incomes?|revenues?|expenses?|costs?|expenditures?)", low) else ""
    return other + ("income" if re.search(r"income|revenue", low) else "expenses")


def suspect_label(label):
    return bool(SUSPECT.search(label)) or len(label) > 60


def name_key(text):
    return hashlib.sha256(" ".join(re.findall(r"[a-z0-9]+", str(text).lower())).encode("utf-8")).hexdigest()[:16]


def loan_stem(label):
    """The words that say which loan a line belongs to: "Mtg Interest - Chase" -> {mortgage, chase}."""
    text = re.sub(r"(home\s+equity\s+)?line\s+of\s+credit", "heloc", str(label), flags=re.I)
    words = (LOAN_SAME.get(w, w) for w in re.findall(r"[a-z0-9]+", text.lower()))
    return {w for w in words if w not in LOAN_WORDS}


def repair_type(label):
    for name, rx in REPAIR_TYPES:
        if re.search(rx, label, re.I):
            return name
    return "general"


def area_of(group_name):
    """Which part of the report a top-level group's total proves."""
    low = group_name.lower()
    if CAPEX_GROUP.search(low):
        return None
    if "income" in low and not re.search(r"other|net", low):
        return "income"
    if "expense" in low or "cost of goods" in low:
        return "interest" if "other" in low else "expenses"
    return None


SUMMARY_KEYS = ("grossProfit", "noi", "netIncome", "ocf", "ncf", "netOtherIncome", "paydownPlusCapex")


def agreed(rows):
    """The amounts of a total the report prints once or more, or None when two printings differ."""
    out = []
    for vals in zip(*(vals for _, vals in rows)):
        seen = [v for v in vals if v is not None]
        if seen and max(seen) - min(seen) > tolerance(seen[0]):
            return None
        out.append(seen[0] if seen else None)
    return out


def repeated_totals(checks, months, summaries, totals_seen):
    """A total printed twice has to say the same thing twice. Checked before the lines are added up any other way, so
    a second number that happens to fit can't stand in for the first."""
    groups = [(rows[0][0], [vals for _, vals in rows]) for rows in summaries.values()]
    groups += [(f"Total {name}", printed) for name, printed in totals_seen.items() if whole_section(name)]
    for label, printed in groups:
        off = [m for k, m in enumerate(months) if len(seen := [v[k] for v in printed if v[k] is not None]) > 1
               and max(seen) - min(seen) > tolerance(seen[0])]
        if off:
            checks.append({"check": f"Repeated total: {label}", "result": "fail",
                           "detail": f"The report prints '{label}' more than once with different amounts in {', '.join(off)}. "
                                     "Both can't be right. Ask for a clean export of one property."})


def report_weight(key, a, layout=0):
    """How the report's own summary row counts this line, when costs are positive: 1 adds it, -1 subtracts it, 0
    leaves it out. QuickBooks' Gross Profit and NOI leave out the sections below NOI, and its Net Income subtracts
    everything printed on it. `layout` adds up 1 for an NOI that leaves out loan lines printed among the regular expenses, and 2 for
    a net income that leaves out a CapEx section of its own."""
    bucket, where = a["bucket"], report_section(a["path"])
    other_out, other_in = "other expense" in where, where.startswith("other income")
    loan, below = bucket in ("interest", "principal", "capex"), bucket in ("principal", "capex")
    if key == "paydownPlusCapex":
        return int(below and not a.get("_file"))
    if key in ("ocf", "ncf"):
        return 1 if bucket in INCOME else -1 if bucket in OPEX or bucket in ("interest", "principal") or (
            bucket == "capex" and key == "ncf") else 0
    if key == "netOtherIncome":
        return 0 if a.get("_file") or a.get("_unseen") else 1 if other_in else -1 if other_out else 0
    if bucket in INCOME:
        return int(key == "netIncome" or not other_in)
    if bucket == "excluded":
        if where.startswith("cost of goods"):
            return -1
        if "expense" in where:
            return -int(key == "netIncome" or (not other_out and key != "grossProfit"))
        return int("income" in where and (key == "netIncome" or not other_in))
    if key == "grossProfit":
        return -int(bucket in OPEX and where.startswith("cost of goods"))
    if below and (not a["path"] or a.get("_file")):
        return 0
    if CAPEX_GROUP.search(a["path"][0] if a["path"] else ""):
        return -int(key == "netIncome" and not layout & 2)
    if key == "netIncome":
        return -1
    if loan:
        return -int(bool(a["path"]) and "expense" in where and not other_out and not layout & 1)
    return -int(not other_out)


def summary_sum(accounts, key, k, layout=0):
    """One summary row in month k, added up from the lines the way the report does it."""
    out = 0
    for a in accounts:
        w = report_weight(key, a, layout)
        if w:
            # Principal or CapEx printed among the expenses counts in NOI and net income the way it was printed.
            vals = a["_printed"] if key not in ("ocf", "ncf", "paydownPlusCapex") and "_printed" in a else a["values"]
            out += w * (vals[k] or 0)
    return out


def settle_report_signs(accounts, printed, nm, first_kept):
    """Try each kind of line both ways, as printed and turned around, against every total the report prints, and keep
    what fits. A sign is settled only when every way that fits agrees on it. The report's own sign is the default.

    NOI, net income and the cash flow lines settle operating expenses; all but NOI settle interest. A principal or CapEx
    line is settled only by totals that include it, in every month it matters: for CapEx that's net cash flow, or the net
    income of a report that prints CapEx among its expenses. Operating cash flow never includes CapEx."""
    def negative(accts):
        return any(v and v < 0 for a in accts for v in a["values"])

    kinds = {"otherOpex": [a for a in accounts if a["bucket"] in OPEX], "interest": [a for a in accounts if a["bucket"] == "interest"],
             # Money left out of the results, section by section: owner draws among the costs can print with minus signs
             # while depreciation below NOI doesn't.
             **{f"aside {place}": [a for a in accounts if a["bucket"] == "excluded" and report_section(a["path"]) == place]
                for place in {report_section(a["path"]) for a in accounts if a["bucket"] == "excluded"}}}
    paid = [a for a in accounts if a["bucket"] in ("principal", "capex")]
    units = [(name, accts) for name, accts in kinds.items() if negative(accts)]
    counted = {id(a): {key for key, theirs in printed.items() if key != "paydownPlusCapex" and theirs is not None
                       and any(report_weight(key, a, x) for x in range(4))} for a in paid}
    # A line that's all positive can be money back too, when the report's own total adds it. So it's tried both ways.
    lines = [a for a in paid if any(a["values"]) and counted[id(a)]]
    if len(lines) > 5:  # too many to try one by one: they move together, and the student is asked
        units.append(("below", lines))
    else:
        units += [(id(a), [a]) for a in lines]
    switches = {}  # what each report may do its own way -> its part of `layout`
    if any(a["bucket"] in ("interest", "principal", "capex") and report_weight("noi", a) for a in accounts):
        switches["loans outside NOI"] = 1
    if any(report_weight("netIncome", a) and not report_weight("netIncome", a, 2) for a in paid):
        switches["CapEx outside net income"] = 2
    units += [(name, []) for name in switches]
    names = [name for name, _ in units]
    unit_of = {id(a): name for name, accts in units for a in accts}
    result = {"otherOpex": (1, False), "interest": (1, False), "aside": {}, "printed": {}, "lines": {}, "layout": 0}
    if not units:
        return result

    # Each printed amount as a fixed part plus what each kind of line adds to it.
    rows = []
    for key, theirs in printed.items():
        if key == "paydownPlusCapex" or theirs is None:
            continue
        for k in range(nm):
            if theirs[k] is None:
                continue
            parts = {}
            for layout in sorted({sum(x) for x in itertools.product(*[(0, bit) for bit in switches.values()])}):
                fixed, moving = 0, {}
                for a in accounts:
                    amount = report_weight(key, a, layout) * (a["values"][k] or 0)
                    if amount:
                        name = unit_of.get(id(a))
                        if name in names:
                            moving[name] = moving.get(name, 0) + amount
                        else:
                            fixed += amount
                parts[layout] = (fixed, moving)
            rows.append((key, k, theirs[k], parts))
    ways = [dict(zip(names, signs)) for signs in itertools.product((1, -1), repeat=len(names))]

    def layout_of(way):
        return sum(bit for name, bit in switches.items() if way[name] < 0)

    def miss(way, row):
        _, _, theirs, parts = row
        fixed, moving = parts[layout_of(way)]
        return abs(fixed + sum(way[n] * v for n, v in moving.items()) - theirs)

    # Only a report printed in whole dollars has rounding to allow for. With cents, a sign is turned only on a real match.
    cents = any(abs(v - round(v)) > 0.004 for a in accounts if not a.get("_file") for v in a["values"] if v)
    fits, used = ways, []
    for row in rows:
        good = [w for w in ways if miss(w, row) <= (0.5 if cents else tolerance(row[2]))]
        if good:  # a row nothing fits proves nothing here; it fails its own check later
            used.append(row)
            fits = [w for w in fits if w in good]
    if not fits:  # the totals contradict each other: keep the report's signs, and its totals fail their checks
        result["layout"] = None
        fits, used = [ways[0]], []
    elif len(fits) > 1 and used:
        # Rounding can let a few dollars fit both ways. To the cent, only one does.
        exact = [w for w in fits if all(miss(w, row) < 0.011 for row in used)]
        fits = exact or fits

    settles = {"otherOpex": ("noi", "netIncome", "ocf", "ncf"), "interest": ("netOtherIncome", "netIncome", "ocf", "ncf")}

    def covered(name, keys):
        return {k for key, k, _, _ in used if key in keys}

    def sums(accts, k):
        return sum(a["values"][k] or 0 for a in accts)

    for name, accts in units:
        signs = {w[name] for w in fits}
        sign = signs.pop() if len(signs) == 1 else 0
        if name in switches:
            result["layout"] = result["layout"] if result["layout"] is None else layout_of(fits[0])
        elif isinstance(name, str) and name.startswith("aside "):
            result["aside"][name[6:]] = fits[0][name]
        elif name == "below":
            result["printed"].update({id(a): fits[0][name] for a in accts})
        elif name in settles:
            seen = covered(name, settles[name])
            # A month whose amounts cancel out to $0 reads the same either way.
            has = [k for k in range(first_kept, nm) if abs(sums(accts, k)) > 0.005]
            clash = not sign and any(k in seen for k in has)  # totals are there, and they fit both ways
            way = sign or 1
            # With no total to settle it, a minus sign can be a refund among costs, or a cost among refunds.
            open_ = [k for k in has if (any((a["values"][k] or 0) < 0 for a in accts) if not sign else
                                        k not in seen and way * sums(accts, k) < 0)]
            back = name == "interest" and has and way * sum(sums(accts, k) for k in has) < 0  # a loan that only pays you back
            result[name] = (way, bool(clash or open_ or back))
        else:
            a = accts[0]
            result["printed"][name] = fits[0][name]
            layouts = {layout_of(w) for w in fits}
            seen = covered(name, {key for key in counted[name] if all(report_weight(key, a, x) for x in layouts)})
            if sign and all(k in seen for k in range(first_kept, nm) if a["values"][k] and (sign < 0 or a["values"][k] < 0)):
                result["lines"][name] = sign
    return result


def principal_total_problem(checks, name, columns, by_month, months, start, principal):
    """A "Total Principal" column in the loan file has to be what its other principal columns add up to."""
    for h in columns:
        if any(a["_label"] == h.strip() for a in principal) or not principal:
            continue
        gaps = []
        for way in (1, -1):
            gaps.append([m for k, m in enumerate(months) if k >= start and (t := try_number((by_month.get(m) or {}).get(h))) is not None
                         and abs(sum(a["values"][k] or 0 for a in principal) - way * t) > tolerance(t)])
        off = min(gaps, key=len)
        if off and not any(a.get("_unsettled") for a in principal):
            checks.append({"check": "Loan file principal adds up", "result": "fail",
                           "detail": f"In {name}, the principal columns don't add up to {h.strip()} in {', '.join(off)}. Is a loan's "
                                     "column missing, or is one amount wrong? Check the loan statement, fix the file and run again."})


def payment_figures(accounts, given, months):
    """Fingerprints of each loan payment and CapEx amount in each month, on the report or in the loan file, to the dollar.
    Two properties that show the same one may be counting it twice."""
    out = {}
    for k, m in enumerate(months):
        rows = [(a["bucket"], a["values"][k]) for a in accounts if a["bucket"] in ("interest", "principal", "capex")]
        rows += [(bucket, vals[k]) for bucket, vals in given]
        # Also each kind added up, on the report and in the file: one roof can be one amount here and two there.
        for b in ("interest", "principal", "capex"):
            rows += [(b, sum(a["values"][k] or 0 for a in accounts if a["bucket"] == b and not a.get("_file"))),
                     (b, sum(vals[k] or 0 for bucket, vals in given if bucket == b))]
        kinds = {}
        for bucket, v in rows:
            if v and abs(v) >= 0.5:
                kinds.setdefault(bucket, set()).add(hashlib.sha256(f"{bucket}={int(abs(v) + 0.5)}".encode("utf-8")).hexdigest()[:12])
        if kinds:
            out[m] = {b: sorted(x) for b, x in kinds.items()}
    return out


def read_report(path, property_name=None, extras=None, no_loan=False, no_capex=False, all_months=False, basis=None,
                rent_account=None, zero_interest_ok=(), no_payment=(), loan_start=(), loan_end=(),
                interest_line=(), no_principal=(), principal_for=(), principal_line=(), extra_included=None, sheet=None, old_loans_closed=False,
                bills=None, no_expenses=False, negative_means=(), line_is=()):
    """basis: "cash" or "accrual", only after the student confirmed it. rent_account: the income line the student
    confirmed is the rent, when no account is named rent. bills: "no" when the student said they don't enter bills or
    invoices. Cash and accrual reports then show the same numbers, so the basis doesn't matter."""
    if bills not in (None, "yes", "no"):
        raise ValueError("bills must be 'yes' or 'no'")
    raw, software, export_notes = adapt(load_rows(path, sheet, property_name))
    labels = [str(cells[0]).strip().lower() for cells, _ in raw if cells and cells[0] is not None]
    if any(re.match(r"balance sheet|statement of financial position", x) for x in labels[:8]) or (
            "assets" in labels and any(x.startswith(("liabilities and", "liabilities &")) for x in labels)):
        sys.exit("This is a Balance Sheet, not a Profit and Loss. Ask for the Profit and Loss by Month for this property.")
    # Accounts whose own name starts with "Total" ("Total - Gain (Loss) on Sale", closed by "Total for Total - Gain...").
    total_names = {x for x in labels if x.startswith("total") and ({f"total {x}", f"total for {x}"} & set(labels))}
    # Without --property, the report's own title names it (the first line of a QuickBooks export), not the file.
    # The title is the first one-cell line that isn't the report's type or its dates ("Profit and Loss by Month",
    # "January - December 2025"), so a report with no company line has no title rather than a pointless one.
    # Property, Class or Location lines at the top say which property a filtered report covers,
    # on one cell ("Class: 15 Birch") or two ("Property,15 Birch").
    report_title, scope, alls, several, header_lines = "", [], [], [], []
    kinds = {}  # filter word ("property", "class") -> what its lines say: "all", or each name
    title_text = " ".join(str(c) for cells, _ in raw[:6] for c in cells if c)
    years = re.findall(r"(20\d\d)", title_text)
    fallback_year = years[0] if years else None
    top = month_row([cells for cells, _ in raw], fallback_year)
    top = len(raw) if top is None else top
    # The whole header counts, however long, and one-cell filter lines under the last row of amounts too.
    rows = [[str(c).strip() for c in cells if str(c if c is not None else "").strip()] for cells, _ in raw]
    last_wide = last_amount_row([cells for cells, _ in raw]) or 0
    for i, filled in enumerate(rows):
        if not filled or not (i < top or i > max(top, last_wide)):
            continue
        # The word must stand alone and be followed by ":" or "=", or by a second cell, so "Property Holdings LLC"
        # stays a title and "Classes" isn't cut to "es". "Property:" in one cell and the name in the
        # next counts too.
        sc = SCOPE_LINE.match(filled[0])
        values = ([sc.group(2)] if sc and sc.group(2) else []) + (filled[1:] if sc else [])
        if values:
            joined = ", ".join(v.strip() for v in values)
            if re.match(r"(unit|building)", sc.group(1), re.I) and all(
                    SCOPE_ALL.fullmatch(v.strip()) or MANY.fullmatch(v.strip()) for v in values):
                continue  # every unit of one building is still one property
            kind = scope_kind(sc.group(1))
            if all(SCOPE_ALL.fullmatch(v.strip()) or MANY.fullmatch(v.strip()) for v in values):
                alls.append(joined)
                kinds.setdefault(kind, {})["all"] = joined
            elif re.search(r"[;|]", joined) or (len(values) > 1 and re.search(
                    r"(ies|es|s)$", sc.group(1), re.I) and sc.group(1).lower() != "class"):
                several.append(joined)  # "Properties,Maple,Oak": more than one was picked
            else:
                scope.append(joined)  # one name; an address with commas can land in several cells
                kinds.setdefault(kind, {})[_key_name(joined)] = joined
            continue
        # An address can be split over cells ("125 Oak Ave", "Tampa", "FL"), so the whole row is read as one line.
        line = ", ".join(filled)
        left = re.sub(r"^\W+|\W+$", "", re.sub(r"\s+", " ", REPORT_WORDS.sub(" ", line)))
        if MANY.fullmatch(line) or MANY.fullmatch(left):
            alls.append(line)
            continue
        street = STREET.match(line)
        if REPORT_TYPE.search(line) or (DATE_LINE.search(line) and not street) or BASIS_KEY.fullmatch(filled[0]) or BASIS_LINE.search(line) \
                or (len(filled) > 1 and (filled[0].endswith(":") or any(try_number(v) is not None for v in filled))):
            header_lines += [x for x in dict.fromkeys((line, left)) if re.search(r"[a-z]", x, re.I)]
            continue
        # The first line is the title. Every other header or footer line is still compared with the profile's
        # properties, so a second line naming another one can't be missed.
        if i < min(top, 10) and not report_title:
            report_title = line
        else:
            header_lines.append(line)
    # Each filter line is its own question. "Class: All" with "Location: 15 Birch" is 15 Birch's report; with no
    # line naming a property, "All" means every property's numbers.
    # The same filter saying two things ("Property: All Properties" and "Property: 15 Birch", or two different
    # properties) can't be settled by guessing: it's treated as more than one property.
    for kind, said in kinds.items():
        if "all" in said and len(said) > 1:
            several.append(" and ".join(said.values()))
    scope_all = bool(several) or (bool(alls) and not scope)
    prop_name = (property_name or report_title or Path(path).stem).strip()
    report_bytes = Path(path).read_bytes()
    # One id per report and property, so other scripts can refuse to pair one property's numbers with
    # another's findings. runId (below) also covers everything else that changes the numbers.
    source_id = hashlib.sha256(report_bytes + b"\n" + prop_name.encode("utf-8")).hexdigest()[:12]
    # The same file (or the same sheet of a workbook) whatever property it was read for. One report can't be two
    # properties' numbers, so the scripts that put properties together compare this too.
    file_id = hashlib.sha256(report_bytes + b"\n" + "".join(SHEET_READ).encode("utf-8")).hexdigest()[:12]
    checks, warnings = [], list(export_notes)

    header_idx = month_cols = total_col = None
    header_cells = []
    for i, (cells, _) in enumerate(raw):
        found = [(j, parse_month(c, fallback_year)) for j, c in enumerate(cells)]
        found = [(j, m) for j, m in found if m]
        if found and i == top:
            header_idx, month_cols, header_cells = i, found, cells
            for j, c in enumerate(cells):
                if str(c or "").strip().lower() == "total":
                    total_col = j
            partial_cols = {j: str(c).strip() for j, c in enumerate(cells) if day_range(c) and not day_range(c)[1]}
            # The month we're in isn't over, even when the column doesn't say so (Baselane; a QuickBooks range set ahead).
            this_month = datetime.date.today().strftime("%Y-%m")
            # Always, even when it's the only month on the report: an unfinished month must never become a baseline.
            partial_cols.update({j: m for j, m in month_cols if m >= this_month})
            month_cols = [(j, m) for j, m in month_cols if m < this_month]
            if not month_cols:
                sys.exit("This report only covers the month we're in, and it isn't over yet. Export the last full month "
                         "(or the last 12 full months) and upload that instead.")
            break
    if header_idx is None:
        sys.exit("Couldn't find the month columns. Export the P&L with columns by Months, one property at a time.")

    # The basis comes only from a metadata line (one cell, "Cash Basis ..." or "Accrual Basis ...") in the report's
    # own header (above the month columns) or footer (below the last row of amounts). A memo, an account, or a
    # stray one-cell row in the body says nothing about how the report was run.
    def filled_cells(cells):
        return [str(c).strip() for c in cells if c is not None and str(c).strip()]

    last_body = last_amount_row([cells for cells, _ in raw])
    last_body = header_idx if last_body is None else last_body
    stated = set()
    for i, (cells, _) in enumerate(raw):
        if header_idx <= i <= last_body:
            continue
        filled = filled_cells(cells)
        # One cell ("Cash Basis ...", "Basis: Cash"), or a label and its value in two ("Accounting Method,Accrual").
        text = filled[0] if len(filled) == 1 else (f"basis: {filled[1]}" if len(filled) == 2 and BASIS_KEY.fullmatch(
            filled[0]) else "")
        if basis_in(text):
            stated.add(basis_in(text))
    report_basis = next(iter(stated)) if len(stated) == 1 else None
    confirmed = (basis or "").strip().lower() or None
    if confirmed and confirmed not in ("cash", "accrual"):
        raise ValueError("basis must be 'cash' or 'accrual'")
    if confirmed and len(stated) > 1:
        # An answer can't settle a report that names both bases: the export itself may mix them.
        warnings.append(f"--basis {confirmed} was not used: this report names both bases.")
        confirmed = None
    if confirmed and report_basis and confirmed != report_basis:
        warnings.append(f"The report says {report_basis.capitalize()} Basis, so --basis {confirmed} was not used.")
        confirmed = None
    basis_value, basis_from = (report_basis, "report") if report_basis else (confirmed, "confirmed" if confirmed else None)
    if software in ("Stessa", "Baselane", "REI Hub") and not basis_value:  # all record money as it moves through the bank; none keeps unpaid bills
        basis_value, basis_from = "cash", software

    months = [m for _, m in month_cols]
    nm = len(months)
    if partial_cols:
        warnings.append(f"{', '.join((day_range(c) or (c,))[0] for c in partial_cols.values())} isn't a full month on this report, so it was "
                        "left out. Run the report again after the month ends to include it.")
    known_cols = {0, *partial_cols, *(j for j, _ in month_cols), *([total_col] if total_col is not None else [])}
    accounts, summaries = [], {}
    stack = []  # open groups: dicts with name, indent, children (value rows) and members (every account inside)
    bad_cells = []  # (row label, column, text): cells that should hold an amount but don't
    stray_cols = set()  # numeric columns that are neither a month or the Total
    suspect_rows = 0
    orphans = []  # (label, amounts, first line since the last section total or summary): totals with no group above them
    totals_seen = {}  # a total's name -> its amounts, each time the report printed it
    since = 0
    # Months whose whole income or expense section was proven. "Total for Utilities" says nothing about a section
    # that was cut off after it.
    section_ok = {"income": set(), "expenses": set()}
    closed_sections = []  # sections that already had their total
    indented = any((x if x is not None else (len(str(c[0] or "")) - len(str(c[0] or "").lstrip(" "))) // 3) for c, x in raw[header_idx + 1:last_body + 1] if c)
    unsure_groups, kept_groups = set(), []

    def total_of(label):
        found = re.match(r"^total\s+(?:for\s+)?(.*)$", label.strip(), re.I)
        return found.group(1).strip().lower() if found else None

    def sub_account_of(indent, group_path):
        """The accounts this row sits under, when those have amounts of their own ("Capital Improvements", then "New Roof"
        under it) and aren't running costs. Every level counts, not only the nearest one."""
        parent = next((a for a in reversed(accounts) if indent is not None and a["_indent"] is not None and a["_indent"] < indent), None)
        if parent and parent["path"] == group_path and parent["bucket"] in ("capex", "excluded") and (not stack or (
                stack[-1]["indent"] is not None and stack[-1]["indent"] < parent["_indent"]) or stack[-1]["closes"]):
            return [*parent["_under"], parent["account"]]
        return []

    def closes(name, at):
        """Whether the heading in row `at` has a total of its own further down, so it's a group and not an account with no
        amounts. The same name can come back later in another section, so the search ends where its section does."""
        low = name.strip().lower()
        if whole_section(name):
            return True
        around = {g["name"].strip().lower() for g in stack}
        for cells_, _ in raw[at + 1:last_body + 1]:
            text = str(cells_[0] or "").strip().lower() if cells_ else ""
            if total_of(text) == low:
                return True
            if text == low or text in SUMMARY or whole_section(text) or (total_of(text) and (total_of(text) in around or whole_section(total_of(text)))):
                return False
        return False


    def col_name(j):
        return dict(month_cols).get(j, "Total" if j == total_col else "")

    def cell_value(label, cells, j):
        if j >= len(cells):
            return None
        try:
            return parse_number(cells[j])
        except BadCell:
            bad_cells.append((label, col_name(j), str(cells[j])[:20]))
            return None

    def values_of(label, cells):
        return [cell_value(label, cells, j) for j, _ in month_cols]

    no_row_total = []  # rows with amounts and a blank Total

    def check_row_total(label, vals, cells):
        if total_col is None:
            return
        reported = cell_value(label, cells, total_col)
        if reported is None:
            if any(v is not None for v in vals):
                no_row_total.append(label)
            return
        computed = sum(v or 0 for v in vals) + sum(cell_value(label, cells, j) or 0 for j in partial_cols)
        diff = computed - reported
        if abs(diff) > tolerance(reported):
            checks.append({"check": f"Row total: {label}", "result": "fail", "difference": round(diff, 2),
                           "detail": f"Months add to {computed:,.2f}, report says {reported:,.2f} "
                                     f"(off by {abs(diff):,.2f})"})

    for row_at, (cells, xl_indent) in enumerate(raw[header_idx + 1:last_body + 1], header_idx + 1):
        if not cells or all(str(c or "").strip() == "" for c in cells):
            continue
        raw_label = str(cells[0] or "")
        label = raw_label.strip()
        spaces = (len(raw_label) - len(raw_label.lstrip(" "))) // 3
        # Excel files can indent with the alignment setting or with leading spaces; take whichever is there.
        indent = max(xl_indent, spaces) if xl_indent is not None else spaces
        for j, c in enumerate(cells):
            if j not in known_cols and try_number(c) is not None:
                stray_cols.add(j)
        # A cell with text or NaN in it still counts as content: it's an account row with a broken amount.
        filled = [j for j, _ in month_cols] + ([total_col] if total_col is not None else [])
        has_values = any(j < len(cells) and str(cells[j] if cells[j] is not None else "").strip()
                         not in ("", "-", "—", "–", "--") for j in filled)
        low = label.lower()
        if re.search(r"basis|gmt|\d{1,2}:\d{2}", low) and not has_values:
            continue
        # "Expenses,0,0" above its own lines is still the section's heading, not an account.
        if has_values and whole_section(label) and {f"total {low}", f"total for {low}"} & set(labels) and all(
                try_number(cells[j]) == 0 for j in filled if j < len(cells) and str(cells[j] if cells[j] is not None else "").strip()):
            has_values = False
        vals = values_of(label, cells) if has_values else [None] * nm

        tm = re.match(r"^total\s+(for\s+)?(.*)$", label, re.I)
        if tm and low not in total_names:
            gname = tm.group(2).strip().lower()
            at = next((k for k in range(len(stack) - 1, -1, -1) if stack[k]["name"].lower() == gname), None)
            if at and any(whole_section(g["name"]) for g in stack[:at]):
                gname_key = f"{gname} inside {stack[at - 1]['name'].lower()}"  # "Other Income" inside Income isn't the section of that name
            else:
                gname_key = gname
            repeat = gname in totals_seen and (whole_section(gname) or not any(g["name"].lower() == gname for g in stack))
            earlier = list(totals_seen.get(gname, ()))
            totals_seen.setdefault(gname_key, []).append(vals)
            idx = next((k for k in range(len(stack) - 1, -1, -1) if stack[k]["name"].lower() == gname), None)
            # A parent account with its own amounts (QuickBooks prints it as an account line, then its
            # sub-accounts, then "Total for" it). Its total is its own amounts plus everything under it.
            pos = next((k for k in range(len(accounts) - 1, -1, -1) if accounts[k]["account"].lower() == gname
                        and accounts[k].get("_indent") is not None and indent is not None
                        and accounts[k]["_indent"] == indent), None) if idx is None else None
            kids = []
            if pos is not None:
                for acct in accounts[pos + 1:]:
                    if acct.get("_indent") is None or acct["_indent"] <= accounts[pos]["_indent"]:
                        break
                    kids.append(acct)
            if pos is not None and kids:
                parent = accounts[pos]
                # Printed with only a $0 Total: a heading, not an account of its own (QuickBooks' classic export).
                parent["_heading"] = not any(parent["values"])
                off, checked = [], []
                for k in range(nm):
                    parts = [parent["values"][k]] + [a["values"][k] for a in kids]
                    if vals[k] is None and all(x is None for x in parts):
                        continue
                    checked.append(k)
                    got = sum(x or 0 for x in parts)
                    if abs(got - (vals[k] or 0)) > tolerance(vals[k] or 0):
                        off.append((months[k], got - (vals[k] or 0)))
                checks.append({"check": f"Group total: {parent['account']}", "result": "fail" if off else "pass",
                               **({"difference": round(max((d for _, d in off), key=abs), 2)} if off else {}),
                               "detail": ("Its own amounts and its sub-accounts don't add up to the total in "
                                          + ", ".join(f"{m} (off by {abs(d):,.2f})" for m, d in off)) if off else
                                         "Its own amounts plus its sub-accounts match the total."})
                if not off:
                    for acct in [parent] + kids:
                        acct["verified"].update(checked)
                # Once the total proves the parent, a sub-account its own name doesn't place ("Other") is placed
                # by the parent's name, like any group.
                for acct in kids:
                    if acct["bucket"] == "otherOpex" and acct.get("note", "").startswith("Couldn't tell"):
                        bucket, note = classify(acct["account"], acct["path"] + [parent["account"]])
                        if bucket != "otherOpex":
                            acct.update(bucket=bucket, note=note, path=acct["path"] + [parent["account"]])
                check_row_total(label, vals, cells)
                continue
            if idx is None and repeat and (whole_section(gname) or any(all(
                    x is None or y is None or abs(x - y) <= tolerance(x) for x, y in zip(old, vals)) for old in earlier)):
                check_row_total(label, vals, cells)  # the same total again: compared with the first one below
                continue
            if idx is None:
                warnings.append(f"Found '{label}' with no matching group above it. Checked its row total only.")
                orphans.append((label, vals, since))
                since = len(accounts) if whole_section(gname) else since
                check_row_total(label, vals, cells)
                continue
            group = stack[idx]
            for g in stack[idx + 1:]:  # a group inside it that never printed a total of its own
                group["children"] += g["children"]
            del stack[idx:]
            off, checked = [], []
            for k in range(nm):
                # A blank subtotal over blank accounts proves nothing for that month: it isn't a tie.
                if vals[k] is None and all(c[k] is None for c in group["children"]):
                    continue
                checked.append(k)
                child_sum = sum((c[k] or 0) for c in group["children"])
                if abs(child_sum - (vals[k] or 0)) > tolerance(vals[k] or 0):
                    off.append((months[k], child_sum - (vals[k] or 0)))
            checks.append({"check": f"Group total: {group['name']}", "result": "fail" if off else "pass",
                           **({"difference": round(max((d for _, d in off), key=abs), 2)} if off else {}),
                           "detail": ("Accounts don't add up to the total in "
                                      + ", ".join(f"{m} (off by {abs(d):,.2f})" for m, d in off)) if off else
                                     ("" if len(checked) == nm else "Blank in "
                                      + ", ".join(months[k] for k in range(nm) if k not in checked)
                                      + ", so those months weren't checked.")})
            if not off:
                for acct in group["members"]:
                    acct["verified"].update(checked)
            part = whole_section(group["name"])
            if part and not any(whole_section(g["name"]) for g in stack):
                closed_sections.append(group["name"].strip().lower())
                since = len(accounts)
                if part in section_ok and not off:
                    section_ok[part].update(checked)
            check_row_total(label, vals, cells)
            if stack:
                stack[-1]["children"].append(vals)
            continue

        key = SUMMARY.get(low)
        if key:
            summaries.setdefault(key, []).append((label, vals))
            since = len(accounts)
            check_row_total(label, vals, cells)
            continue

        if not has_values:
            while stack and stack[-1]["indent"] >= indent and indent is not None and stack[-1]["indent"] is not None:
                done = stack.pop()
                if stack:
                    stack[-1]["children"] += done["children"]
            above = sub_account_of(indent, [g["name"] for g in stack])
            stack.append({"name": label, "indent": indent, "children": [], "members": [], "closes": closes(label, row_at), "under": above})
            kept_groups.append(stack[-1])  # so that no two groups can share an id
            continue

        # An empty row at this line's own level is an account with no amounts, not a heading for what follows.
        while stack and indented and indent is not None and stack[-1]["indent"] is not None and stack[-1]["indent"] >= indent \
                and not stack[-1]["closes"]:
            done = stack.pop()
            if stack:
                stack[-1]["children"] += done["children"]
        if stack and not indented and not stack[-1]["closes"] and (
                CAPEX_GROUP.search(stack[-1]["name"]) or SALE.search(stack[-1]["name"]) or owner_money(stack[-1]["name"])):
            unsure_groups.add(stack[-1]["name"])
        group_path = [g["name"] for g in stack]
        under = [n for g in stack for n in g["under"]] + sub_account_of(indent, group_path)
        check_row_total(label, vals, cells)
        bucket, note = classify(label, group_path + under)
        unsorted = bucket == "uncategorized"
        if unsorted:
            # It still belongs to its section, so count it there and the report's totals tie; it's flagged below.
            section = report_section(group_path) if group_path else label.lower()
            bucket = "otherIncome" if "income" in section and "expense" not in section else "otherOpex"
        acct = {"account": label, "path": group_path, "bucket": bucket, "values": vals, "verified": set(),
                "_indent": indent, "_under": under, "_groups": tuple(id(g) for g in stack)}
        if unsorted:
            acct["uncategorized"] = True
            acct["needsConfirmation"] = True
        if note:
            acct["note"] = note
        if note in (TAXES_LICENSES_NOTE, TAXES_ONLY_NOTE, CARD_INTEREST_NOTE) or note.startswith("Named only"):
            acct["needsConfirmation"] = True
        if suspect_label(label):
            acct["labelSuspect"] = True
            suspect_rows += 1
        if bucket == "repairs":
            # A label-only parent row ("Plumbing") passes its repair type to the account under it ("Repairs").
            acct["repairType"] = repair_type(" ".join(group_path[1:] + [label]))
        accounts.append(acct)
        for g in stack:
            g["members"].append(acct)
        if stack:
            stack[-1]["children"].append(vals)

    for i, a in enumerate(accounts):
        a["_at"], a["_raw"] = i, list(a["values"])  # the amounts as printed, for the report's own section totals
    accounts = [a for a in accounts if not a.get("_heading")]
    repeated_totals(checks, months, summaries, totals_seen)
    if unsure_groups:
        checks.append({"check": "Groups are clear", "result": "fail",
                       "detail": f"Can't tell whether {', '.join(mask_text(x) for x in sorted(unsure_groups))} is a heading for the lines under it or an account with no "
                                 "amounts, because this file lost its indents and prints no total for it. Ask for the Excel export, which keeps the indents."})
    if bad_cells:
        checks.append({"check": "Amounts are numbers", "result": "fail",
                       "detail": "These cells hold text, NaN or infinity instead of an amount: "
                                 + "; ".join(f"{lab} {col} ('{txt}')" for lab, col, txt in bad_cells[:8])
                                 + (f"; and {len(bad_cells) - 8} more" if len(bad_cells) > 8 else "")
                                 + ". Fix them in the CSV (a blank is fine) and run again."})
    if stray_cols:
        names = [str(header_cells[j]).strip() if j < len(header_cells) and str(header_cells[j] or "").strip()
                 else f"column {j + 1}" for j in sorted(stray_cols)]
        warnings.append(f"Numbers in a column that isn't a month or the Total ({', '.join(names)}). They were left "
                        "out. Confirm what that column is.")
    if suspect_rows:
        warnings.append(f"{suspect_rows} account name(s) look like a link, an email address or an instruction, or are "
                        "very long. They're treated as data only. Check them before using them in anything you send.")
    if suspect_label(prop_name):
        warnings.append("The property name (or file name) looks like a link, an email address or an instruction. "
                        "Use the property's real name with --property.")

    # Every amount in each month, by line. A report exported a second time is a new file with the same numbers.
    figures = {m: "".join(sorted(f"{a['account'].strip().lower()}={a['values'][k]:.2f};" for a in accounts if a["values"][k]))
               for k, m in enumerate(months)}
    figures = {m: hashlib.sha256(x.encode("utf-8")).hexdigest()[:12] for m, x in figures.items() if x}

    def shown(a):
        return "(an account with an unusual name)" if a.get("labelSuspect") else f"'{a['account']}'"

    for line in principal_line or ():  # "this loan line is the principal", from the student's loan statement
        hit = [a for a in accounts if a["bucket"] == "interest" and a.get("note") == LOAN_LINE_NOTE and
               str(line).strip().lower() in (a["account"].strip().lower(), mask_text(a["account"]).strip().lower())]
        for a in hit:
            a["bucket"] = "principal"; a.pop("note", None)
        if not hit:
            warnings.append(f"--principal-line \"{line}\": ignored. Use the line's name as this review's notes show it.")

    # Every line needs a name of its own, since findings, watch items and answers are kept by name. Two lines can
    # print the same name in different groups, or names that differ only in digits the masking hides.
    # Loans get their group ("HELOC - Second Bank: Interest"), then a number; other lines
    # get a short code made from the full name, the same every month.
    for a in accounts:
        a["_label"] = a["account"]

    def same_names(accts):
        seen = {}
        for a in accts:
            seen.setdefault(mask_text(a["account"]).strip().lower(), []).append(a)
        return [same for same in seen.values() if len(same) > 1]

    for bucket in ("interest", "principal"):
        accts = [a for a in accounts if a["bucket"] == bucket]
        for same in same_names(accts):
            for a in same:
                if len(a["path"]) > 1:
                    a["account"] = f"{a['path'][-1]}: {a['account']}"
        for same in same_names(accts):
            for n, a in enumerate(same, 1):
                a["account"] = f"{a['account']} (loan {n})"
    others = [a for a in accounts if a["bucket"] in BUCKETS and a["bucket"] not in ("interest", "principal")]
    for same in same_names(others):
        for a in same:
            code = hashlib.sha256("/".join(a["path"] + [a["_label"]]).lower().encode("utf-8")).hexdigest()
            a["account"] = f"{a['account']} (line {re.sub('[0-9]', '', code)[:4]})"
    for same in same_names(others):
        for n, a in enumerate(same, 1):  # the very same name twice in one group
            a["account"] = f"{a['account']} {n}"

    # No rent line, but there is income (an Airbnb payout or "Sales" account). The largest income line is used as
    # rent so the review can run, but it isn't final until the student confirms it (--rent-account).
    income_accts = [a for a in accounts if a["bucket"] in INCOME]
    if rent_account:
        wanted = rent_account.strip().lower()
        # The masked name counts too: it's the one the student and the agent see.
        chosen = [a for a in income_accts if wanted in (a["account"].strip().lower(), mask_text(a["account"]).strip().lower(),
                                                        a["_label"].strip().lower())]
        if chosen:
            for a in chosen:
                a["bucket"] = "rent"
                a["note"] = "You confirmed this income line is the rent."
        else:
            checks.append({"check": "Rent line confirmed", "result": "fail",
                           "detail": "No income line has the name given with --rent-account. Check the spelling "
                                     "against the income lines in the report."})
    elif not any(a["bucket"] == "rent" for a in accounts):
        candidates = [a for a in income_accts if "deposit" not in a["account"].lower()]
        if candidates:
            biggest = max(candidates, key=lambda a: sum(v or 0 for v in a["values"]))
            if sum(v or 0 for v in biggest["values"]) > 0:
                biggest["bucket"] = "rent"
                biggest["note"] = ("No account is named rent, so the largest income line is treated as rent. "
                                   "Confirm the mapping.")
                biggest["needsConfirmation"] = True
                checks.append({"check": "Rent line confirmed", "result": "fail",
                               "detail": f"No account is named rent, so {shown(biggest)} (the largest income line) "
                                         "was used as rent. Ask which income line is the rent, then run again with "
                                         "--rent-account and its exact name."})

    # Costs that could be owner money by name. Decided before any total is added up.
    said_is = {str(n).strip().lower(): str(w).strip().lower() for n, w in line_is or () if str(w).strip().lower() != "separate"}
    said_apart = {str(n).strip().lower() for n, w in line_is or () if str(w).strip().lower() == "separate"}
    if {str(w).strip().lower() for _, w in line_is or ()} - {"cost", "income", "owner", "separate"}:
        raise ValueError("--line-is takes the line's name, then cost, income, owner or separate")

    def names_of(a):
        return [n.strip().lower() for n in (a["account"], a["_label"], mask_text(a["account"]), mask_text(a["_label"]))]

    def said_of(a):
        return next((said_is[n] for n in names_of(a) if n in said_is), None)

    used_answers = set()
    maybe_owner = [a for a in accounts if a.get("note") in (OWNER_ASK, OWNER_ASK_INCOME) and any(a["values"][-12:] if not all_months else a["values"])]
    for a in accounts:
        word, in_income = said_of(a), "income" in (sec := report_section(a["path"])) and "other expense" not in sec
        if a not in maybe_owner and not MOVED_NAME.search(a["_label"]) or word not in ("income" if in_income else "cost", "owner"):
            continue
        if NOT_OPERATING.search(a["_label"]) or SALE.search(a["_label"]):
            continue
        used_answers.update(names_of(a))
        maybe_owner = [x for x in maybe_owner if x is not a]
        a["bucket"] = "excluded" if word == "owner" else classify(a["_label"], a["path"], said=True)[0]
        a["note"] = "You confirmed it's " + {"cost": "a cost of the property.", "income": "income from the property.", "owner": "owner money, not part of running the property."}[word]
    for note_, what, word in ((OWNER_ASK, "a cost of running the property", "cost"), (OWNER_ASK_INCOME, "income from the property", "income")):
        asked = [a for a in maybe_owner if a["note"] == note_]
        if asked:
            checks.append({"check": "Owner money confirmed", "result": "fail",
                           "detail": f"{', '.join(shown(a) for a in asked)}: ask, \"Is that {what}, or money moved to or "
                                     f"from an owner or a savings account{', or only depreciation' if any(re.search('depreciation|amortization', g, re.I) for a in asked for g in a['path']) else ''}?\" Then run again with --line-is and its exact name, then {word} or owner."})

    # An unsplit mortgage or escrow payment puts interest, principal and escrow into operating expenses.
    first_kept = nm - 12 if nm > 12 and not all_months else 0  # older months aren't reviewed, so they aren't asked about
    lumps = [a for a in accounts if a.get("note") == LUMP_NOTE and any(a["values"][first_kept:])]
    if lumps:
        checks.append({"check": "Mortgage payments are split", "result": "fail",
                       "detail": ", ".join(shown(a) for a in lumps) + " is a whole mortgage or escrow payment. It "
                                 "must be split into interest, principal and escrow before NOI is final. Use the "
                                 "mortgage statement, then run again."})

    # Signs. This is the only place that decides which way a report's amount counts, and it runs before anything is
    # compared, added or subtracted. The loan file's columns go through the same answers as soon as they're read.
    sign_answers, sign_asks, sign_used = {}, [], set()
    for item in negative_means or ():
        parts = [item] if isinstance(item, str) else list(item)
        word = str(parts[-1]).strip().lower()
        if word not in ("payment", "refund") or len(parts) > 2:
            raise ValueError("--negative-means takes payment or refund, after the column's name if there is more than one")
        sign_answers[str(parts[0]).strip().lower() if len(parts) == 2 else ""] = word
    settled = settle_report_signs(accounts, {k: agreed(rows_) for k, rows_ in summaries.items()}, nm, first_kept)
    summary_layout = settled["layout"]

    def sign_names(a):
        """What an answer can call a line. "CapEx" can be on the report and in the loan file, so the place can be added."""
        place = "loan file" if a.get("_file") else "report"
        plain = [a["_label"].strip().lower(), mask_text(a["_label"]).strip().lower()]
        return [f"{n} ({place})" for n in plain] + plain

    def settle_loan_line(a, where, proven=None, minus_pays=False):
        """Which way a principal or CapEx line's negative amounts count: `proven` is what the report's own totals that
        include it show (-1 payments, 1 money back), else the student's answer, else a question. `minus_pays`: the lines
        around it show payments with a minus sign, so a CapEx line with none may be money back. Returns True when this
        line's negative amounts are payments."""
        seen = [v for v in a["values"][first_kept:] if v]
        if seen and not any(v < 0 for v in seen):
            said = next((n for n in sign_names(a) if n in sign_answers), None)
            if said and not proven and not minus_pays:  # the student said what a minus sign means in this column
                sign_used.add(said)
                if sign_answers[said] == "payment" and a["bucket"] == "principal":
                    sign_asks.append(f"{a['_label'].strip()} in {where} has no minus sign, and your answer says payments have one, so it would be principal that came "
                                     "back. Check it against the loan statement")
                    a["_unsettled"] = True
                elif sign_answers[said] == "payment":
                    a["values"] = [-v if v is not None else None for v in a["values"]]
                    warnings.append(f"{a['_label'].strip()} in {where}: you confirmed payments have a minus sign there, so these amounts are money back and add to cash flow.")
                return
            if proven == 1 or not (proven or minus_pays) or (a["bucket"] == "principal" and not proven):
                return
            label = "a line" if a.get("labelSuspect") else a["_label"].strip()
            key = next((n for n in sign_names(a) if n in sign_answers), None)
            word = sign_answers.get(key)
            sign_used.add(key)
            if proven and (word == "refund" or a["bucket"] == "principal"):
                sign_asks.append(f"{label} in {where}: the report's own totals count it as money back. Check it against the statement")
                a["_unsettled"] = True
            elif not proven and not word:
                sign_asks.append(f"{label} in {where} has no minus sign, and the payments around it do. Ask: \"Is that money you paid, or "
                                 f"money you got back?\" Paid: run again with --negative-means \"{label} ({'loan file' if a.get('_file') else 'report'})\" refund. "
                                 f"Money back: the same, with payment instead of refund")
                a["_unsettled"] = True
            elif proven or word == "payment":
                a["values"] = [-v if v is not None else None for v in a["values"]]
                warnings.append(f"{label} in {where}: {'the report shows' if proven else 'you confirmed'} it's money back, so it adds to cash flow.")
            return
        if not seen:
            return
        key = next((n for n in [*sign_names(a), ""] if n in sign_answers), None)
        word, mixed = sign_answers.get(key), any(v > 0 for v in seen)
        sign_used.add(key)
        shown_name = "a line" if a.get("labelSuspect") else a["_label"].strip()
        ask = None
        if proven and word and (word == "payment") != (proven < 0):
            ask = (f"{shown_name} in {where}: the report's own totals count the negative amounts as "
                   f"{'payments' if proven < 0 else 'money back'}, and your answer says the opposite. Check them against the statement")
        elif not proven and not word:
            ask = (f"{shown_name} in {where} has negative amounts. Ask: \"Are those payments you made, or money you got "
                   "back?\" Then run again with --negative-means payment, or refund (after the column's name if they differ)")
        elif not proven and word == "payment" and mixed:
            ask = (f"{shown_name} in {where} has both negative and positive amounts, so \"payment\" can't fit them all. Make "
                   "every payment positive and any money back negative, then run again with --negative-means refund")
        elif (proven == 1 or word == "refund") and not mixed and a["bucket"] == "principal":
            ask = (f"{shown_name} in {where} is negative every time. Principal that only comes back isn't a payment (a new "
                   "loan draw isn't cash flow from the property). Check it against the loan statement")
        if ask:
            sign_asks.append(ask)
            a["_unsettled"] = True
            return word == "payment"
        who = "the report's own cash flow total shows" if proven else "you confirmed"
        if proven == -1 or word == "payment":
            a["values"] = [-v if v is not None else None for v in a["values"]]
            warnings.append(f"{shown_name} in {where}: {who} the negative amounts are payments, so they were read as money paid.")
            return True
        else:
            warnings.append(f"{shown_name} in {where}: {who} the negative amounts are money back, so they add to cash flow.")

    def settle_loan_lines(accts, where, minus_pays=False):
        minus = lambda a: any(v and v < 0 for v in a["values"][first_kept:])  # noqa: E731
        first, rest = [a for a in accts if minus(a)], [a for a in accts if not minus(a)]
        for a in first:  # these first: they show what a minus sign means here
            minus_pays = settle_loan_line(a, where, settled["lines"].get(id(a))) or minus_pays
        return minus_pays, rest

    paid_lines = [a for a in accounts if a["bucket"] in ("principal", "capex")]
    for a in paid_lines:
        a["_printed"] = [None if v is None else v * settled["printed"].get(id(a), 1) for v in a["values"]]
    minus_pays, rest = settle_loan_lines(paid_lines, "the report", settled["otherOpex"][0] < 0 or settled["interest"][0] < 0)
    for a in rest:
        settle_loan_line(a, "the report", settled["lines"].get(id(a)), minus_pays)
    unsure_signs, negatives = [], []
    for name, buckets in (("operating expense", OPEX), ("interest", ["interest"])):
        accts = [a for a in accounts if a["bucket"] in buckets]
        sign, how = settled[buckets[-1]]
        if sign < 0:
            for a in accts:
                a["values"] = [-v if v is not None else None for v in a["values"]]
            warnings.append(f"The report's own totals show its negative {name} amounts are money paid, so the signs were flipped to positive.")
        if how:
            unsure_signs.append(name)
        for a in accts:
            neg = [months[k] for k, v in enumerate(a["values"]) if v is not None and v < 0 and k >= first_kept]
            if neg:
                negatives.append((a["account"], neg))
    for a in accounts:
        if a["bucket"] == "excluded" and settled["aside"].get(report_section(a["path"]), 1) < 0:
            a["values"] = [-v if v is not None else None for v in a["values"]]
    if unsure_signs:
        checks.append({"check": "Expense signs confirmed", "result": "fail",
                       "detail": f"Some {' and '.join(unsure_signs)} amounts are negative, and the report has no NOI or net "
                                 "income line that settles whether they're expenses rather than credits or refunds. Export the "
                                 "P&L with its NOI and net income lines, or confirm what these lines are."})
    if len(negatives) == 1:
        warnings.append(f"{negatives[0][0]} is negative in {', '.join(negatives[0][1])}. A refund? Confirm before using it.")
    elif negatives:
        warnings.append("Some lines are negative: " + "; ".join(f"{n} in {', '.join(ms)}" for n, ms in negatives)
                        + ". Refunds? Confirm before using them.")

    # The review keeps the last 12 months of a longer report. Loan questions and answers are about those months only, so
    # a loan paid off before them isn't asked about, and "all" means all of them.
    start = nm - 12 if nm > 12 and not all_months else 0
    kept = range(start, nm)

    def used(a):
        return any(a["values"][start:]) if len(a["values"]) == nm else any(a["values"])

    # A month with nothing in any row, totals included, is a real $0 when the Total column agrees: the property was
    # empty, sold, or not owned yet (real exports).
    empty = [k for k in kept if all(a["values"][k] is None for a in accounts) and all(v[k] is None for rows_ in summaries.values() for _, v in rows_)]
    if empty and total_col is not None and not no_row_total and len(empty) < len(kept) and not any(
            c["check"].startswith("Row total") and c["result"] == "fail" for c in checks):
        for a in accounts:
            a["verified"].update(empty)
        for proven_months in section_ok.values():
            proven_months.update(empty)
        warnings.append(f"Nothing was recorded in {', '.join(months[k] for k in empty)}. Ask why: not owned yet, sold, empty, or the "
                        "books aren't caught up? If they're behind, finish them first.")
    # Interest lines last used before the kept months: one question covers them all. QuickBooks adds "(deleted)" to a
    # closed account, so those aren't asked about.
    old_loans = [a for a in accounts if a["bucket"] == "interest" and start and any(a["values"][:start])
                 and not any(a["values"][start:])]
    if len({id(a) for a in old_loans}) == sum(1 for a in accounts if a["bucket"] == "interest"):
        closed_now = old_loans if old_loans_closed else []  # no loan left at all: always the student's call
    else:
        closed_now = [a for a in old_loans if old_loans_closed or re.search(r"\(deleted\)\s*$", a["account"], re.I)]
    no_payment = list(no_payment or ()) + [(a["account"], "all") for a in closed_now]
    answered = {str(x[0]).strip().lower() for x in [*no_payment, *(zero_interest_ok or ()), *(loan_end or ())] if not isinstance(x, str)}
    old_open = [a["account"] for a in old_loans if a["account"].lower() not in answered and mask_text(a["account"]).lower() not in answered]
    if old_open and not no_loan:
        warnings.append(f"No interest since {months[start - 1]} or earlier on {', '.join(old_open)}. Were those loans paid off before "
                        f"{months[start]}? If yes, run again with --old-loans-closed. If one is still open, its interest is missing: "
                        "ask for the loan statement.")

    # Which loan each principal line pays. Every loan needs its own evidence, so one loan's principal never stands in
    # for another's.
    interest_accts = [a for a in accounts if a["bucket"] == "interest"]
    principal_map = {}  # principal line (as shown or as printed) -> loan name or "all", from the student's answer
    for line, loan in principal_for or ():
        principal_map[str(line).strip().lower()] = str(loan).strip().lower()

    def stem_of(a):
        return loan_stem(a["_label"]) | (loan_stem(a["path"][-1]) if len(a["path"]) > 1 else set())

    def add_unseen_loans(accts):
        """A principal line or loan file column for a loan with no interest line ("Second Mortgage Principal" next to
        one "Mortgage Interest") is still a loan. Its interest is missing, not $0, so it gets its own question; the
        student can also say it's the same loan (--principal-for)."""
        if not interest_accts:
            return
        claimed = {}
        def words_of(a):
            return loan_stem(a["_label"]) or (loan_stem(a["path"][-1]) if len(a["path"]) > 1 else set())
        def exact(a):
            return any(words_of(a) == loan_stem(x["_label"]) for x in interest_accts)
        for a in sorted(accts, key=lambda a: not exact(a)):
            words = words_of(a)
            if not used(a) or not words or any(n in principal_map for n in line_names(a)):
                continue
            def fits(x):
                full = stem_of(x)
                kinds, theirs = words & LOAN_KINDS, full & LOAN_KINDS
                if words <= full or any(n and a["_label"].lower().startswith(n) for n in line_names(x)):
                    return True
                if (kinds and theirs and not kinds & theirs) or (words ^ full) & {"2", "3"}:
                    return False
                # Two different lenders ("Chase Interest", "Wells Fargo Principal") are two loans until the student says so.
                plain = LOAN_KINDS | {"1", "2", "3"} | set(re.findall(r"[a-z0-9]+", prop_name.lower()))
                if words - plain and full - plain and not (words - plain) & (full - plain):
                    return False
                return claimed.get(x["account"], words) == words
            match = [x for x in interest_accts if words == loan_stem(x["_label"])] or [x for x in interest_accts if fits(x)]
            if match:
                if len(match) == 1:
                    claimed.setdefault(match[0]["account"], words)
                continue
            name = re.sub(r"\W*\b(extra |additional )?princ(ipal)?\b\W*", " ", a["_label"], flags=re.I).strip() or "Second loan"
            loan = {"account": f"{name} (no interest line)", "_label": name, "path": [], "bucket": "interest",
                    "values": [None] * nm, "verified": set(range(nm)), "_unseen": mask_text(a["_label"])}
            accounts.append(loan)
            interest_accts.append(loan)

    unused = {str(x[0]).strip().lower() for x in no_payment or ()
              if not isinstance(x, str) and len(x) == 2 and str(x[1]).strip().lower() == "all"}
    # A loan that ended before the months being reviewed is out of them too.
    unused |= {str(line).strip().lower() for line, m in loan_end or ()
               if (parse_month(str(m), fallback_year) or months[start]) < months[start]}

    def one_at_a_time():
        """True when no month has two loans open (a refinance, or a second loan never used), so a principal line that
        names no loan can only be the open one's. A loan with no interest all year counts as open until the student
        says nothing was paid on it."""
        in_use = [x for x in interest_accts if used(x) or not line_names(x) & unused]
        return all(sum(1 for x in in_use if x["values"][k] or not used(x)) <= 1 for k in kept)

    def line_names(a):
        return {a["account"].strip().lower(), mask_text(a["account"]).strip().lower(), a["_label"].strip().lower()}

    def loan_of(a):
        """The loan a principal line pays, "all" when the student said it covers every loan, or None if unclear."""
        for name in line_names(a):
            if name in principal_map:
                want = principal_map[name]
                hit = [x for x in interest_accts if want in line_names(x)]
                return "all" if want == "all" else hit[0] if len(hit) == 1 else None
        if len(interest_accts) == 1:
            return interest_accts[0]
        # A loan file column named with the loan's full name. The longest name wins ("Chase 2" before "Chase").
        named = [(len(n), i) for i, x in enumerate(interest_accts) for n in line_names(x)
                 if re.match(re.escape(n) + r"(\W|$)", a["_label"].strip().lower())]
        if named:
            return interest_accts[max(named)[1]]
        # "Other Loan Principal" pays the loan whose interest line is "Other Loan Interest".
        twin = [x for x in interest_accts if re.sub(r"\binterest\b", "principal", x["_label"].strip().lower()) == a["_label"].strip().lower()]
        if len(twin) == 1:
            return twin[0]
        group = loan_stem(a["path"][-1]) if len(a["path"]) > 1 else set()
        words = loan_stem(a["_label"]) or group
        if words:
            same = [x for x in interest_accts if loan_stem(x["_label"]) == words]
            if len(same) != 1:
                same = [x for x in interest_accts
                        if words <= loan_stem(x["_label"]) | (loan_stem(x["path"][-1]) if len(x["path"]) > 1 else set())]
            if len(same) == 1:
                return same[0]
        if words & LOAN_KINDS:  # "Chase Mortgage Principal" when only one loan is a mortgage
            same = [x for x in interest_accts if loan_stem(x["_label"]) & LOAN_KINDS & words
                    and loan_stem(x["_label"]) <= words and not (words - loan_stem(x["_label"])) & {"1", "2", "3"}]
            if len(same) == 1:
                return same[0]
        if len(a["path"]) > 1:  # a group that holds one loan's interest holds that loan's principal
            same = [x for x in interest_accts if x["path"] == a["path"]]
            if len(same) == 1 and not (words & LOAN_KINDS and loan_stem(same[0]["_label"]) & LOAN_KINDS
                                       and not words & loan_stem(same[0]["_label"])):
                return same[0]
        return "all" if one_at_a_time() else None

    add_unseen_loans([a for a in accounts if a["bucket"] == "principal"])
    extra_unclear = set()  # months where the loan file may already include an extra payment
    file_given = []  # (principal or CapEx, amounts) for each loan file column, before anything is matched with the report
    file_principal = []  # principal columns of the loan file, with every amount they gave

    # Optional principal and CapEx from a mortgage statement or balance sheet export.
    extras_used = None
    extras_bytes = b""
    extras_props = []
    if extras:
        extras_bytes = Path(extras).read_bytes()
        name = Path(extras).name
        with open(extras, newline="", encoding="utf-8-sig") as f:
            table = [row for row in csv.reader(f) if any(c.strip() for c in row)]
        header, body = (table[0], table[1:]) if table else ([], [])
        if sum(h.strip().lower() == "month" for h in header) == 1:
            header = ["Month" if h.strip().lower() == "month" else h for h in header]
        # Read by position, so two columns with one name can't hide each other.
        rows = [dict(zip(header, [*row, *[None] * len(header)])) for row in body]
        spelled = Counter(_key_name(h) for h in header if _key_name(h))
        same_name = sorted({h.strip() for h in header if spelled[_key_name(h)] > 1})
        if same_name:
            checks.append({"check": "Loan file columns have their own names", "result": "fail",
                           "detail": f"{name} has more than one column named {same_name[0]}, and only one of them would be counted. "
                                     "Name each for its loan, like \"First Mortgage Principal\" and \"HELOC Principal\", then run again."})
        if any(try_number(v) for row in body for j, v in enumerate(row) if j >= len(header) or not header[j].strip()):
            checks.append({"check": "Loan file columns are named", "result": "fail",
                           "detail": f"{name} has amounts in a column with no name. What are they? Name the column (or take it out), "
                                     "then run again."})
        row_months, two_ways = file_months([r.get("Month") for r in rows], fallback_year)
        if two_ways:
            checks.append({"check": "Loan file dates are clear", "result": "fail",
                           "detail": f"{name} has dates that could be read two ways ({', '.join(two_ways[:3])}). Which month is each one? Write it like "
                                     "\"Sep 2026\", then run again."})
        # A Property column says whose loan this is; the checks compare it with the report.
        prop_col = next((k for k in (rows[0].keys() if rows else []) if k and k.strip().lower() == "property"), None)
        extras_props = sorted({(r.get(prop_col) or "").strip() for r in rows if prop_col and (r.get(prop_col) or "").strip()})
        if len(extras_props) > 1:
            checks.append({"check": "Loan and CapEx file is for one property", "result": "fail",
                           "detail": f"{name} has rows for {', '.join(extras_props)}. Keep one property per file "
                                     "(the rows for the property being reviewed), then run again."})
        counts = Counter(m for m in row_months if m)
        repeated = sorted(m for m, c in counts.items() if c > 1)
        if repeated:
            checks.append({"check": "Loan and CapEx months are unique", "result": "fail",
                           "detail": f"{', '.join(repeated)} {'appears' if len(repeated) == 1 else 'appear'} more than once in {name}. Keep one row per month "
                                     "(add separate payments together), then run again."})
        by_month = {m: r for m, r in zip(row_months, rows) if m and m not in repeated}
        outside = sorted(m for m in counts if m not in months)
        if counts and not any(m in months for m in counts):
            warnings.append(f"The loan/CapEx file covers {min(counts)} to {max(counts)}, but this report covers "
                            f"{months[0]} to {months[-1]}. Ask for the loan/CapEx figures for the report's months.")
        elif outside:
            warnings.append(f"The loan/CapEx file has rows for months that aren't in this report ({', '.join(outside)}). "
                            "They were left out.")
        unread = [r for m, r in zip(row_months, rows) if not m]
        def total_words(r):
            words = re.findall(r"[a-z]+", str(r.get("Month") or "").lower())
            return words and set(words) & {"total", "totals", "sum", "ytd", "subtotal", "average", "avg", "date"} and not set(words) - set(
                "grand total totals sum ytd subtotal sub year to date annual yearly years quarter q average avg monthly for the of all months".split())
        total_rows = [r for r in unread if total_words(r)]
        unread = [r for r in unread if not any(r is t for t in total_rows)]
        total_rows = [r for r in total_rows if not re.search(r"\bav(era)?g", str(r.get("Month")), re.I)]
        with_money = [str(r.get("Month") or "").strip() or "no month" for r in unread if any(try_number(v) for h, v in r.items() if h and h != "Month")]
        if with_money and not two_ways:
            checks.append({"check": "Loan file months are readable", "result": "fail",
                           "detail": f"{name} has amounts on a row that isn't a month ({', '.join(mask_text(x)[:30] for x in with_money[:5])}). Which month "
                                     "is it? Add it to that month's row, or take the row out if it isn't a payment, then run again."})
        elif unread:
            warnings.append(f"{len(unread)} row(s) in the loan/CapEx file have a month that couldn't be read. They were left out.")
        headers = [h for h in (rows[0].keys() if rows else []) if h]
        # One principal column per loan ("Mortgage Principal", "HELOC Principal"), and one CapEx column.
        # A balance, a total or a whole payment isn't principal paid, so those columns are left out.
        says = [h for h in headers if PRINCIPAL_WORD.search(h)]
        paid_cols = [h for h in says if not NOT_PAID_PRINCIPAL.search(h)]

        def column(h):
            return [v for v in (try_number((by_month.get(m) or {}).get(h)) for m in months) if v]

        # Whatever it's called, month after month of amounts several times the rent is a balance.
        rent_like = max(sum((a["values"][k] or 0) for a in accounts if a["bucket"] in INCOME) for k in range(nm))  # the best month: others can be empty
        paid_cols = [h for h in paid_cols if not (len(column(h)) >= 3 and rent_like > 0
                                                  and sorted(column(h))[len(column(h)) // 2] > 5 * rent_like)]
        # A column named only for a loan ("HELOC") could be its payment, balance or principal, so it's never dropped quietly.
        vague = [h.strip() for h in headers if h not in says and LOAN_LINE.search(h) and column(h) and not re.search(
            r"balance|\bbal\b|interest|\bint\b|payment|\bpmts?\b|rate|escrow|fee|insurance|date|lender|term|amount|number|note:", h, re.I)]
        if vague:
            checks.append({"check": "Loan file columns are named", "result": "fail",
                           "detail": f"{name} has a column named {', '.join(vague)}. Is it the principal paid each month? If yes, "
                                     f"rename it \"{vague[0]} Principal\" and run again. If not, take it out of the file."})
        # Money in any other column is asked about too. Only "CapEx" is read as CapEx, so "Roof" or "Improvements" would
        # be left out without a word.
        # Every word of the name has to be one a loan statement uses, or one of this property's loans, and one of them has
        # to say what it is. "Curtailment", "Extra Payment" or "Other" can be principal, so those are asked about.
        loan_words = {w for a in interest_accts for w in re.findall(r"[a-z]+", a["_label"].lower())} | LOAN_FILE_WORDS

        def known_column(h):
            words = set(re.findall(r"[a-z]+", h.lower()))
            if words <= WHOLE_WORDS:  # "Total": fine when it's other columns added up
                return adds_up(h)
            return words <= loan_words and bool(words & INFO_WORDS) and not CAPEX_WORD.search(h) and not (
                may_be_principal(h) and not words & (INFO_WORDS - {"payment", "payments", "pmt", "pmts", "date", "amount"}))

        def may_be_principal(h):
            return bool(re.search(r"\b(extra|additional|curtailments?|lump|sum|prepaid|prepayments?|payoff)\b", h, re.I))

        def adds_up(h, extra_col=""):
            """Whether a total column is the principal, with or without the other payments the file or the report shows. With
            an extra payment's column, one True or False for each way it adds up: whether that extra is part of it."""
            given = column_at(h)
            must = [column_at(x) for x in paid_cols if not EXTRA_PRINCIPAL.search(x)]
            may = [x for x in headers if (x not in paid_cols or EXTRA_PRINCIPAL.search(x)) and x != h and not set(re.findall(r"[a-z]+", x.lower())) & NOT_MONEY_PAID
                   and not set(re.findall(r"[a-z]+", x.lower())) <= WHOLE_WORDS and not re.search(r"\b(payments?|pmts?)\b", x, re.I) and column(x)][:6]
            may = [(x, column_at(x)) for x in may] + [("", [sum(a["values"][k] or 0 for a in interest_accts) for k in range(nm)])]
            fits = [with_ for n in range(len(may) + 1) for with_ in itertools.combinations(may, n)
                    if any(given) and all(abs(sum(abs(c[k] or 0) for c in [*must, *(c for _, c in with_)]) - abs(v)) <= tolerance(v) for k, v in enumerate(given) if v)]
            return [any(x.strip() == extra_col.strip() for x, _ in with_) for with_ in fits] if extra_col else bool(fits)

        def column_at(h):
            return [try_number((by_month.get(m) or {}).get(h)) for m in months]

        not_counted = [h for h in headers if h not in says and h.strip() not in vague and h.strip().lower() not in ("capex", "month")]
        other = [h.strip() for h in not_counted if column(h) and not known_column(h)]
        may_pay = [h for h in other if may_be_principal(h)]
        if may_pay:
            checks.append({"check": "Loan file columns are named", "result": "fail",
                           "detail": f"{name} has amounts under {', '.join(may_pay)}, which wouldn't be counted. Is it extra principal paid on the loan? If "
                                     "yes, rename it \"Extra Principal\" and run again. If not, take that column out of the file."})
        if set(other) - set(may_pay):
            other_ = [h for h in other if h not in may_pay]
            checks.append({"check": "Loan file columns are named", "result": "fail",
                           "detail": f"{name} has amounts under {', '.join(other_)}, which wouldn't be counted. Is it a big replacement or "
                                     "improvement? If yes, put it in the CapEx column (add it to what's there) and run again. If not, "
                                     "take that column out of the file."})
        totals_only = [h for h in says if re.search(r"\btotal\b", h, re.I) and not NOT_PAID_PRINCIPAL.search(
            re.sub(r"\btotal\b", "", h, flags=re.I)) and not re.search(r"interest|\bint\b|p\s*&\s*i|escrow|insurance|\btax", h, re.I)]
        paid_cols = paid_cols or totals_only[:1]
        skipped = [h.strip() for h in says if h not in paid_cols]
        if skipped:
            warnings.append(f"Left out of the principal in {name}: {', '.join(skipped)}. "
                            + ("A balance, total or whole payment isn't the principal paid." if paid_cols else
                               "The principal paid each month is needed, in a column named Mortgage Principal."))
        quiet = [h.strip() for h in not_counted if column(h) and h.strip() not in other]
        if quiet:
            warnings.append(f"Not counted from {name}: {', '.join(quiet)}. Only principal and CapEx are read from this file.")
        columns = [("principal", h) for h in paid_cols] + [("capex", h) for h in headers if h.strip().lower() == "capex"]
        new = []
        for bucket, col in columns:
            vals = [cell_value(f"{col} {m} (extras file)", [(by_month.get(m) or {}).get(col)], 0) for m in months]
            new.append({"account": f"{col.strip()} (from {name})", "_label": col.strip(), "path": [], "bucket": bucket,
                        "values": vals, "verified": set(), "_file": True,
                        # The template's own column name says nothing about the loan when there's only one column.
                        "_template": col.strip().lower() == "mortgage principal"
                        and sum(1 for b, _ in columns if b == "principal") == 1})
        file_minus, rest = settle_loan_lines(new, name)  # no total on the report covers the file, so only the student can say
        for a in rest:
            settle_loan_line(a, name, None, file_minus)
        for r in total_rows:
            at = next(i for i, x in enumerate(rows) if x is r)
            before = [i for i, x in enumerate(rows[:at]) if any(x is t for t in total_rows)]
            year = re.search(r"\b(19|20)\d\d\b", str(r.get("Month")))
            spans = [range(len(rows)), range(at), range(before[-1] + 1 if before else 0, at)]  # everything, so far, or since the last total
            if year:
                spans.append([i for i, m in enumerate(row_months) if m and m.startswith(year.group())])
            wrong_total = [col.strip() for _, col in columns if (t := try_number(r.get(col))) is not None and all(abs(
                sum(try_number(rows[i].get(col)) or 0 for i in span if row_months[i]) - t) > tolerance(t) for span in spans)]
            if wrong_total:
                checks.append({"check": "Loan file total row adds up", "result": "fail",
                               "detail": f"In {name}, the rows don't add up to the total row for {', '.join(wrong_total)}. Is a month missing, or "
                                         "is one amount wrong? Check the loan statement, fix the file and run again."})
        regular_cols = [a for a in new if a["bucket"] == "principal" and not EXTRA_PRINCIPAL.search(a["_label"]) and used(a)]
        same_cols = [(a, b) for i, a in enumerate(regular_cols) for b in regular_cols[i + 1:] if a["values"] == b["values"]]
        add_unseen_loans([a for a in new if a["bucket"] == "principal"])
        # One payment in two columns ("Principal Billed", "Principal Paid").
        for a, b in same_cols:
            if loan_of(a) is loan_of(b):
                checks.append({"check": "Loan file columns are different payments", "result": "fail",
                               "detail": f"{a['_label']} and {b['_label']} in {name} show the same amounts every month. If they're one payment, "
                                         "take one column out. If they're two loans, name each column for its loan. Then run again."})
        file_principal = [(a, loan_of(a), list(a["values"])) for a in new if a["bucket"] == "principal"]
        file_given = [(a["bucket"], list(a["values"])) for a in new]
        extra_misfit, total_misfit = set(), []

        def level(values, extra_at, k):
            """What a month's regular principal would be with no extra in it, from the months around it, and how sure that is. Principal
            rises a little every month. This only checks the student's answer: it never decides."""
            usual = [(i, v) for i, v in enumerate(values) if v and not extra_at[i]]
            if not usual:
                return None
            at, near = min(usual, key=lambda x: abs(x[0] - k))
            if len(usual) < 3:
                return near, 1 + 0.01 * abs(near) * abs(k - at)
            steps = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(usual, usual[1:])]
            slope = sorted(steps)[len(steps) // 2]
            return near + slope * (k - at), 1 + max(abs(x - slope) for x in steps) * max(1, abs(k - at))

        def holds_extra(values, extra_at, k):
            """The month is above its level by just the extra payment, so an answer that it isn't in there doesn't fit."""
            plus, usual = extra_at[k], level(values, extra_at, k)
            return bool(usual) and plus > 4 * usual[1] and abs(values[k] - usual[0] - plus) <= usual[1]

        def lacks_extra(values, extra_at, k):
            """The month is at its usual level, so an answer that the extra payment is in there doesn't fit."""
            plus, usual = extra_at[k], level(values, extra_at, k)
            return bool(usual) and plus > 4 * usual[1] and abs(values[k] - usual[0]) <= usual[1]

        def same_loan(a, e):
            return loan_of(e) in (None, "all") or loan_of(a) in (loan_of(e), None, "all")

        report_regular = [a for a in accounts if a["bucket"] == "principal" and not a.get("_file") and used(a) and not EXTRA_PRINCIPAL.search(a["_label"])]
        file_extra = [a for a in new if a["bucket"] == "principal" and EXTRA_PRINCIPAL.search(a["_label"]) and used(a)]
        # An extra payment with its own column, next to a regular column in the same file that may already hold it.
        for e in file_extra:
            regs, shown_reg = [a for a in regular_cols if same_loan(a, e)], [a for a in report_regular if same_loan(a, e)]
            if not regs:
                continue
            both = [sum(a["values"][k] or 0 for a in regs) for k in range(nm)]
            usual = [v for k, v in enumerate(both) if v and not e["values"][k]]
            # The file's own Total can show which it is: with the extra added, or without it.
            # A regular payment that stays the same while the extra changes doesn't hold the extra.
            whole = [v + sum(a["values"][k] or 0 for a in interest_accts) for k, v in enumerate(both) if v]
            steady = len(whole) > 1 and max(whole) - min(whole) <= 1 and len({round(e["values"][k] or 0) for k, v in enumerate(both) if v}) > 1
            for h in [h for h in headers if extra_included and set(re.findall(r"[a-z]+", h.lower())) & {"total", "totals", "paid"}
                      and set(re.findall(r"[a-z]+", h.lower())) <= WHOLE_WORDS | {"payment", "payments", "pmt", "pmts"}]:
                ways = adds_up(h, e["_label"])
                if ways and all(ways) and extra_included == "yes" or (
                        ways and not any(ways) and extra_included == "no" and not usual and not steady and all(both[k] >= (e["values"][k] or 0) for k in range(nm))):
                    total_misfit.append(h.strip())
            # With no answer, only a total that adds up one way and not the other settles it.
            settled_by = extra_included
            for h in headers if not extra_included else ():
                given = column_at(h)
                if h in totals_only and h not in paid_cols:
                    fit = [all(abs(abs(t) - abs(b + (x or 0) * n)) <= tolerance(t) for t, b, x in zip(given, both, e["values"]) if t) and all(
                        t for t, x in zip(given, e["values"]) if x) for n in (0, 1)]
                    settled_by = "yes" if fit == [True, False] else "no" if fit == [False, True] else settled_by
                elif set(re.findall(r"[a-z]+", h.lower())) <= WHOLE_WORDS and all(t for t, x in zip(given, e["values"]) if x) and (ways := adds_up(h, e["_label"])) and all(ways):
                    settled_by = settled_by or "no"
            inside = []
            for k in [k for k in range(nm) if (e["values"][k] or 0) > 0]:
                plus, on_report = e["values"][k], sum(a["values"][k] or 0 for a in shown_reg)
                if on_report and abs(on_report - both[k] - plus) <= tolerance(on_report) < plus:
                    continue  # the report's one amount is the two columns added up
                on_report_only = on_report and not extra_included and abs(both[k] - plus - on_report) <= tolerance(on_report) < plus
                if extra_included == "yes" and (both[k] < plus or lacks_extra(both, e["values"], k)) or extra_included == "no" and holds_extra(both, e["values"], k):
                    extra_misfit.add(k)
                elif (settled_by == "yes" or on_report_only) and both[k] >= plus:  # or the report's regular line shows it
                    max(regs, key=lambda a: a["values"][k] or 0)["values"][k] -= plus
                    inside.append(months[k])
                elif settled_by is None and both[k] >= plus:
                    extra_unclear.add(k)
            if extra_unclear & set(kept):
                warnings.append(f"{name} has both {regs[0]['_label']} and {e['_label']}. Does the first one already include the extra payments? "
                                "Run again with --extra-included yes, or no.")
            elif inside:
                warnings.append(f"In {', '.join(inside)}, {regs[0]['_label']} in {name} already included the extra payment, so it was counted once. "
                                "Check that against the loan statement.")
        # The file's own Total Principal has to be the amount counted, now that the extra payments in the file are settled.
        in_file = [a for a in new if a["bucket"] == "principal"]
        trouble = []
        for parts in [in_file] + ([[a for a in in_file if a not in file_extra]] if extra_unclear else []):  # not settled yet: it may fit either way
            trouble.append([])
            principal_total_problem(trouble[-1], name, totals_only, by_month, months, start, parts)
        if all(trouble):
            checks += trouble[0]
        # Extra payments on the report, and whether the file's amounts already include them. The report's own regular line can
        # show it. When it doesn't, only the student can say.
        for e in [a for a in accounts if a["bucket"] == "principal" and not a.get("_file")
                  and EXTRA_PRINCIPAL.search(a["_label"]) and used(a)]:
            whose = loan_of(e)
            cols = [a for a in new if a["bucket"] == "principal" and not EXTRA_PRINCIPAL.search(a["_label"])
                    and (whose in (None, "all") or loan_of(a) in (whose, None, "all"))]
            paid_months = [k for k in range(nm) if e["values"][k]]
            cols = [a for a in cols if any(a["values"][k] for k in paid_months)]
            if not cols:
                continue
            included = []
            raw = {id(a): [v or 0 for v in a["values"]] for a in cols}
            on_report = [sum(a["values"][k] or 0 for a in report_regular if same_loan(a, e)) for k in range(nm)]
            for k in paid_months:
                plus = e["values"][k]
                fits_in = [a for a in cols if (a["values"][k] or 0) >= plus]
                if any(x["values"][k] and same_loan(x, e) for x in file_extra):
                    hit = []  # the file has its own column for it: settled above
                elif extra_included == "yes":
                    if plus > 0 and (not fits_in or all(lacks_extra(raw[id(a)], e["values"], k) for a in fits_in)):
                        extra_misfit.add(k)
                    hit = sorted(fits_in, key=lambda a: -a["values"][k])[:1]
                elif extra_included == "no" or not fits_in:
                    if extra_included == "no" and any(holds_extra(raw[id(a)], e["values"], k) for a in fits_in):
                        extra_misfit.add(k)
                    hit = []
                else:
                    more = sum(raw[id(a)][k] for a in cols) - on_report[k]  # what the file has beyond the report's regular line
                    fit = [on_report[k] and abs(more) <= tolerance(on_report[k]), on_report[k] and abs(more - plus) <= tolerance(on_report[k])]
                    hit = sorted(fits_in, key=lambda a: -a["values"][k])[:1] if fit[1] and not fit[0] else []
                    if bool(fit[0]) == bool(fit[1]):
                        extra_unclear.add(k)
                for a in hit:
                    a["values"][k] -= plus
                    included.append(months[k])
            named_cols = " and ".join(a["_label"] for a in cols)
            if extra_unclear & set(paid_months) & set(kept):
                warnings.append(f"The report shows {e['account']}, and the loan file has {named_cols}. Do the loan file's amounts "
                                "already include the extra payments? Run again with --extra-included yes, or no.")
            elif set(paid_months) & set(kept):
                warnings.append(f"{e['account']} on the report was added to {named_cols} from {name}"
                                + (f"; in {', '.join(included)} the file's amount already included it" if included else "")
                                + ". Check that against the loan statement.")
        regular_paid = [(loan_of(a), a, list(a["values"])) for a in regular_cols]  # without any extra payment that was inside
        with_extra = {}  # a file column -> the extra to add back when it's compared with the report's one amount
        # The other way around: an extra payment in the file, next to regular principal that only the report shows. The
        # report's amount may already hold it. Then the file's extra is left out, so it isn't counted twice.
        for e in [a for a in new if a["bucket"] == "principal" and EXTRA_PRINCIPAL.search(a["_label"]) and used(a)]:
            regular, regs = [a for a in report_regular if same_loan(a, e)], [a for a in regular_cols if same_loan(a, e)]
            if not regular:
                continue
            shown_ = [sum(a["values"][k] or 0 for a in regular) for k in range(nm)]
            extra_at = list(e["values"])
            if regs:  # the file splits what the report shows as one amount
                for k in [k for k in range(nm) if e["values"][k]]:
                    if shown_[k] and abs(shown_[k] - e["values"][k] - sum(a["values"][k] or 0 for a in regs)) <= tolerance(shown_[k]):
                        with_extra.setdefault(id(regs[0]), {})[k] = e["values"][k]
                        e["values"][k] = 0
                continue
            inside = []
            for k in [k for k in range(nm) if e["values"][k]]:
                plus = e["values"][k]
                if extra_included == "yes" and shown_[k] and (shown_[k] < plus or lacks_extra(shown_, extra_at, k)) or extra_included == "no" and holds_extra(shown_, extra_at, k):
                    extra_misfit.add(k)
                elif extra_included == "yes":
                    e["values"][k] = 0
                    inside.append(months[k])
                elif extra_included is None and shown_[k] >= plus:
                    extra_unclear.add(k)
            if extra_unclear & set(kept):
                warnings.append(f"The report shows {regular[0]['account']}, and {name} has {e['_label']}. Does the report's principal "
                                "already include the extra payments? Run again with --extra-included yes, or no.")
            else:
                warnings.append(f"{e['_label']} from {name} was added to {regular[0]['account']} on the report"
                                + (f"; in {', '.join(inside)} the report's amount already included it" if inside else "")
                                + ". Check that against the loan statement.")
        if total_misfit:
            checks.append({"check": "Extra payments fit the file's total", "result": "fail",
                           "detail": f"The answer about the extra payment doesn't fit {', '.join(dict.fromkeys(total_misfit))} in {name}: that total "
                                     + ("adds the extra payment to the regular principal, so the regular principal doesn't include it. " if extra_included == "yes" else
                                        "is reached without adding the extra payment, so the regular principal seems to include it already. ")
                                     + "Check the loan statement, then run again with the right answer. If that total is something else, take its column out of the file."})
        if extra_misfit & set(kept):
            checks.append({"check": "Extra payments fit the regular ones", "result": "fail",
                           "detail": f"The answer about the extra payment doesn't fit {', '.join(months[k] for k in sorted(extra_misfit))}: "
                                     + ("the answer says the regular principal already includes it, but the extra is the bigger of the two. " if extra_included == "yes" else
                                        "the answer says it's on top of the regular principal, but that month's principal is already higher by just that amount. ")
                                     + "Check the loan statement, then run again with the right answer. If your answer is right, put the whole principal paid that month in "
                                       "the regular column, take out the extra, and run again."})
        groups = {}
        for a in new:
            owner = loan_of(a) if a["bucket"] == "principal" else None
            extra = bool(a["bucket"] == "principal" and EXTRA_PRINCIPAL.search(a["_label"]))
            groups.setdefault((a["bucket"], owner if owner in ("all", None) else owner["account"], extra), []).append(a)
        for (bucket, owner, extra), accts in groups.items():
            col = " and ".join(a["_label"] for a in accts)
            vals = [sum(a["values"][k] + with_extra.get(id(a), {}).get(k, 0) for a in accts if a["values"][k] is not None)
                    if any(a["values"][k] is not None for a in accts) else None for k in range(nm)]
            printed = [a for a in accounts if a["bucket"] == bucket and not a.get("_file")]
            if bucket == "principal" and owner not in ("all", None) and len(interest_accts) > 1:
                printed = [a for a in printed if loan_of(a) not in ("all", None) and loan_of(a)["account"] == owner]
            if bucket == "principal":  # extra payments are compared with extra payments only
                printed = [a for a in printed if bool(EXTRA_PRINCIPAL.search(a["_label"])) == extra]
            if printed:
                # The report has this line for some months. Many exports print 0.00 in empty cells, so the file's amount
                # also fills a printed 0. The file fills only the months the report left blank;
                # where both have an amount for the same loan, they must agree.
                in_report = [sum(a["values"][k] for a in printed if a["values"][k] is not None)
                             if any(a["values"][k] is not None for a in printed) else None for k in range(nm)]
                in_report = [None if r == 0 and v else r for r, v in zip(in_report, vals)]
                clash = [months[k] for k in kept if vals[k] is not None and in_report[k] is not None
                         and abs(vals[k] - in_report[k]) > tolerance(in_report[k]) and not (bucket == "principal" and k in extra_unclear)]  # asked about first
                if clash and not any(a.get("_unsettled") for a in accts + printed):  # an unsettled sign is asked about first
                    checks.append({"check": f"{col} in {name} matches the report", "result": "fail",
                                   "detail": f"{name} and the report disagree on {col.lower()} in {', '.join(clash)}. "
                                             "Check the mortgage statement and fix one of them, then run again."
                                             + (" If the file holds a different loan's principal, name its column for "
                                                "that loan, like \"HELOC Principal\"." if bucket == "principal" else "")})
                for a in accts:
                    a["values"] = [v if in_report[k] is None else None for k, v in enumerate(a["values"])]
                filled = [months[k] for k in range(nm) if any(a["values"][k] is not None for a in accts)]
                if filled:
                    warnings.append(f"{col} for {', '.join(filled)} came from {name}; the report had it for the other months.")
            accounts += [a for a in accts if any(v is not None for v in a["values"])]
        def loan_named(h):
            """The interest line a loan file column is about: a line, "none" when the report has no such loan, or None if unclear."""
            words = loan_stem(h)
            fits = []
            for x in interest_accts:
                theirs = stem_of(x)
                kinds, numbers = (words & LOAN_KINDS, theirs & LOAN_KINDS), (words ^ theirs) & {"2", "3"}
                if not (kinds[0] and kinds[1] and not kinds[0] & kinds[1]) and not (words and numbers):
                    fits.append((len(words & theirs), x))
            best = [x for n, x in fits if n == max(n for n, _ in fits)]
            return best[0] if len(best) == 1 else None if best or not words else "none"

        differs, too_small, no_line = [], [], []
        for h in not_counted:
            is_interest = re.search(r"\bint(erest)?\b", h, re.I) and not re.search(r"rate|%|percent|total|ytd|to date|cumulative|accrued|balance|\bbal\b|payment|pmt", h, re.I)
            is_payment = re.search(r"\b(payments?|pmts?)\b", h, re.I) and not re.search(r"scheduled|required|minimum|date|due|day|number|\bno\b|total|ytd|extra|additional|escrow|fee|late", h, re.I)
            given = column_at(h)
            if not (is_interest or is_payment) or h.strip() in other or not any(given[start:]) or no_loan:
                continue
            loan = loan_named(h)
            if loan == "none" or not interest_accts:
                no_line.append(h.strip())
            elif loan and is_interest:
                off = [months[k] for k in kept if given[k] and loan["values"][k] is not None
                       and abs(abs(given[k]) - abs(loan["values"][k])) > tolerance(given[k])]
                differs += [(h.strip(), loan, off)] if off else []
            elif loan:
                paid_ = [k for k in kept if given[k] and k not in extra_unclear]
                # The file's own principal when it has one: the report's can hold an extra payment too.
                regular_ = [v for owner, _, v in regular_paid if owner in (loan, "all")] or [
                    a["values"] for a in report_regular if loan_of(a) is loan]
                short = [k for k in paid_ if (loan["values"][k] or 0) + sum(abs(v[k] or 0) for v in regular_) - abs(given[k]) > tolerance(given[k])]
                too_small += [(h.strip(), loan, [months[k] for k in short])] if 2 * len(short) > len(paid_) else []
        for h, loan, off in differs:
            checks.append({"check": "Loan file interest matches the report", "result": "fail",
                           "detail": f"{h} in {name} isn't the interest the report shows on {shown(loan)} in {', '.join(off)}. The report may have the whole "
                                     "payment booked as interest. Compare one month with the loan statement, then fix the books or the file and run again."})
        for h, loan, off in too_small:
            checks.append({"check": "Loan file payment matches the report", "result": "fail",
                           "detail": f"In {', '.join(off)}, the report's interest on {shown(loan)} plus the principal is more than {h} in {name}. The report may "
                                     "have the whole payment booked as interest. Compare one month with the loan statement, then fix it and run again."})
        if no_line:
            checks.append({"check": "Every loan in the file is on the report", "result": "fail",
                           "detail": f"{name} shows {', '.join(no_line)}, and the report has no interest line for that loan. Ask for a report that "
                                     "includes its interest, or take the column out if it isn't this property's loan."})
        extras_used = name
        if bad_cells and not any(c["check"] == "Amounts are numbers" for c in checks):
            checks.append({"check": "Amounts are numbers", "result": "fail",
                           "detail": "The loan/CapEx file has cells that aren't amounts: "
                                     + "; ".join(f"{lab} {col} ('{txt}')" for lab, col, txt in bad_cells[:8]) + "."})

    # Roll up into the review buckets, keeping blanks blank.
    totals = {b: [None] * nm for b in BUCKETS}
    for a in accounts:
        if a["bucket"] in BUCKETS:
            for k, v in enumerate(a["values"]):
                if v is not None:
                    totals[a["bucket"]][k] = (totals[a["bucket"]][k] or 0) + v

    def series(*names, sign=1):
        return [sign * sum((totals[n][k] or 0) for n in names) for k in range(nm)]

    income = series(*INCOME)
    opex = series(*OPEX)
    noi = [income[k] - opex[k] for k in range(nm)]
    net_income = [noi[k] - (totals["interest"][k] or 0) for k in range(nm)]
    ocf = [net_income[k] - (totals["principal"][k] or 0) for k in range(nm)]
    ncf = [ocf[k] - (totals["capex"][k] or 0) for k in range(nm)]
    # The report's own NOI and Net Income are built differently from the course's. QuickBooks'
    # Net Income also subtracts depreciation and every other line under Other Expenses, and its NOI leaves out
    # the Other Expenses section. Tie the report to its own definition (report_weight); the course numbers stay as they are.
    def section(a):
        return report_section(a["path"])

    def per_month(pred):
        return [sum((a["values"][k] or 0) for a in accounts if pred(a)) for k in range(nm)]

    in_other = lambda a: "other expense" in section(a)  # noqa: E731
    # QuickBooks prints Other Income below NOI too, so its Gross Profit and NOI leave it out.
    in_other_inc = lambda a: section(a).startswith("other income")  # noqa: E731
    left_out = lambda a: a["bucket"] == "excluded" and "expense" in section(a)  # noqa: E731
    left_out_inc = lambda a: a["bucket"] == "excluded" and in_other_inc(a)  # noqa: E731
    # The report's own lines only: principal and CapEx from the loan file aren't in the report's totals.
    printed_here = lambda a: not a.get("_file") and not a.get("_unseen")  # noqa: E731
    moved = sorted({a["account"] for a in accounts if (left_out(a) or left_out_inc(a) or (a["bucket"] in OPEX and in_other(a))
                                                      or (a["bucket"] in INCOME and in_other_inc(a)))
                    and any(a["values"])})
    if moved and any(k in summaries for k in ("grossProfit", "noi", "netIncome")):
        warnings.append("The report's own net operating income and net income count " + ", ".join(moved) + " "
                        "differently from the course (depreciation is left out; bank charges and card interest are "
                        "operating costs; Other Income lines count as other income). The report was checked its way, and the course numbers use the course's "
                        "way. Nothing is wrong with the report.")
    labels = {"grossProfit": "Gross profit", "noi": "Net operating income", "netIncome": "Net income",
              "ocf": "Operating cash flow", "ncf": "Net cash flow", "netOtherIncome": "Net other income",
              "paydownPlusCapex": "Loan paydown + CapEx"}

    def counted_in(key, a):
        """Whether the report's own summary row adds this line in. QuickBooks' Gross Profit and NOI leave out the
        sections below NOI, so a match there says nothing about a line in them."""
        if a["bucket"] not in SUMMARY_COVERS[key]:
            return False
        below = in_other(a) or in_other_inc(a)
        return not below if key in ("grossProfit", "noi") else below if key == "netOtherIncome" else True

    summary_ok = {}  # summary key -> months where the report printed it and it matched ours
    for key in SUMMARY_KEYS:
        if key not in summaries:
            continue
        theirs = agreed(summaries[key])
        if theirs is None:
            continue  # printed twice with different amounts: already a failed check, and neither one proves anything
        tries = [[summary_sum(accounts, key, k, layout) for k in range(nm)] for layout in
                 ([summary_layout] if summary_layout is not None else range(4))]
        if key == "paydownPlusCapex":  # it adds up the lines as printed, or as payments
            raw = [sum(a["_raw"][k] or 0 for a in accounts if printed_here(a) and a["bucket"] in ("principal", "capex")) for k in range(nm)]
            tries += [raw, [-v for v in raw]]
        misses = [[(months[k], mine[k] - theirs[k]) for k in range(nm) if theirs[k] is not None
                   and abs(mine[k] - theirs[k]) > tolerance(theirs[k])] for mine in tries]
        off = min(misses, key=len)
        mine = tries[misses.index(off)]
        checks.append({"check": f"Recomputed {labels[key]}", "result": "fail" if off else "pass",
                       **({"difference": round(max((d for _, d in off), key=abs), 2)} if off else {}),
                       "detail": ("Differs from the report in " + ", ".join(f"{m} (off by {abs(d):,.2f})"
                                                                           for m, d in off)) if off else
                                 f"Matches the report ({sum(mine):,.0f} for the period)"})
        if not off:
            summary_ok[key] = {k for k in range(nm) if theirs[k] is not None}
            for a in accounts:
                if counted_in(key, a):
                    a["verified"].update(summary_ok[key])
            if key in ("grossProfit", "noi", "netIncome", "ocf", "ncf"):
                section_ok["income"].update(summary_ok[key])
            if key in ("noi", "netIncome", "ocf", "ncf"):
                section_ok["expenses"].update(summary_ok[key])
    twice = sorted({n for n in closed_sections if closed_sections.count(n) > 1})
    if twice:
        checks.append({"check": "Each section appears once", "result": "fail",
                       "detail": f"The report has more than one section named {', '.join(twice)}, so the same money could be "
                                 "counted twice. Ask for a clean export of one property."})

    # Two rows with one name, in one place, that no total adds up: one payment printed twice would count twice.
    seen_line = {}
    for a in accounts:
        if a["bucket"] in ("principal", "capex") and not a.get("_file"):
            sure = a["verified"] | summary_ok.get("ncf", set()) | (summary_ok.get("ocf", set()) if a["bucket"] == "principal" else set())
            seen_line.setdefault((a["_label"].strip().lower(), tuple(a["path"])), []).append((a, sure))
    double = sorted({a["_label"].strip() for rows_ in seen_line.values() if len(rows_) > 1 for a, _ in rows_
                     if any(sum(1 for x, _ in rows_ if x["values"][k]) > 1 and not all(k in sure for _, sure in rows_) for k in kept)})
    # The same amount in two places: a payment in Other Expenses and again below net income, or a section printed twice. It's
    # two payments only when a total on the report counts both.
    places = {}
    for a in accounts:
        if a["bucket"] in ("interest", "principal", "capex") and not a.get("_file") and used(a):
            owner = a["account"] if a["bucket"] == "interest" else loan_of(a) if a["bucket"] == "principal" else None
            places.setdefault(a["bucket"], {}).setdefault((a.get("_groups") or (id(a),))[:1], []).append((a, owner))

    def same_amount(x, y):
        """Rounding only counts when one of the two is in whole dollars."""
        return abs(x - y) <= (0.5 if x == int(x) or y == int(y) else 0.011)

    def counts_both(one, two, k):
        ways = [summary_layout] if summary_layout is not None else range(4)
        return any(k in summary_ok.get(key, ()) and all(report_weight(key, a, w) for a in (one, two) for w in ways) for key in SUMMARY_KEYS if key != "paydownPlusCapex")

    def separate(a):
        """The student said it's a payment of its own."""
        used_answers.update(set(names_of(a)) & said_apart)
        return bool(set(names_of(a)) & said_apart)

    copied, in_file = set(), set()
    for bucket, spots in places.items():
        for (one, two) in itertools.combinations(spots.values(), 2):
            for k in kept:
                left, right = [(a, o) for a, o in one if a["values"][k]], [(a, o) for a, o in two if a["values"][k]]
                pairs = [(a, b) for a, x in left for b, y in right if same_amount(a["values"][k], b["values"][k])
                         and not (bucket == "principal" and isinstance(x, dict) and isinstance(y, dict) and x is not y)
                         and not (bucket == "interest" and loan_stem(a["_label"]) and loan_stem(b["_label"]) and loan_stem(a["_label"]) != loan_stem(b["_label"]))]
                if left and right and same_amount(round(sum(a["values"][k] for a, _ in left), 2), round(sum(b["values"][k] for b, _ in right), 2)):
                    pairs.append((left[0][0], right[0][0]))
                copied |= {a["_label"].strip() for pair in pairs if not counts_both(*pair, k) and not any(separate(a) for a in pair) for a in pair}
    # A big replacement in the loan file that the report already counts as a cost.
    for a in [a for a in accounts if a["bucket"] == "capex" and a.get("_file")]:
        for b in [b for b in accounts if b["bucket"] in OPEX and not b.get("_file") and not separate(b)]:
            if any(a["values"][k] and b["values"][k] and same_amount(a["values"][k], b["values"][k]) for k in kept):
                in_file.add(b["_label"].strip())
    if copied:
        checks.append({"check": "Each payment is on the report once", "result": "fail",
                       "detail": f"The report shows the same amount in two places ({', '.join(mask_text(x) for x in sorted(copied))}), so one payment may be counted twice. "
                                 "Is it one payment or two? If it's one, take one of the two out of a copy of the file and run again. If it's two, run again "
                                 "with --line-is, one of their names, then separate."})
    if in_file:
        checks.append({"check": "Each replacement is counted once", "result": "fail",
                       "detail": f"The CapEx in the loan file is the same amount as {', '.join(mask_text(x) for x in sorted(in_file))} on the report in the same month, so one bill may "
                                 "be counted twice. Is it one bill or two? If it's one, take it out of the file's CapEx column and run again: the report already counts it. "
                                 "If it's two, run again with --line-is, the report line's name, then separate."})
    for n in sorted((set(said_is) | said_apart) - used_answers):
        warnings.append(f"--line-is \"{mask_text(n)}\": ignored. No line by that name needed that answer.")
    if double:
        checks.append({"check": "Each loan and CapEx line appears once", "result": "fail",
                       "detail": f"The report prints {', '.join(mask_text(x) for x in double)} more than once, and no total shows whether it's one payment or two. "
                                 "Ask for a clean export."})

    if sign_asks:
        checks.append({"check": "Loan and CapEx signs confirmed", "result": "fail", "detail": ". ".join(sign_asks) + "."})
    for word in set(sign_answers) - sign_used - {""}:
        warnings.append(f"--negative-means \"{word}\": ignored. No column by that name has a negative amount.")

    # A total with no group above it means a label was split or misread, so the structure isn't proven, even when
    # NOI still ties (the account under the split label can land in the wrong line).
    def section_total(label):
        return whole_section(re.sub(r"^total\s+(for\s+)?", "", label.strip(), flags=re.I))

    # A section total with no heading still has to match that section's lines, as printed. Only the section it names
    # counts: a "Total Expenses" of $0 isn't proven by a report with no loan lines.
    def section_sums(label, first):
        name = section_name(re.sub(r"^total\s+(for\s+)?", "", label.strip(), flags=re.I))
        here = [a for a in accounts if printed_here(a) and a.get("_raw")]
        before = next(i for i, o in enumerate(orphans) if o[0] == label and o[2] == first)
        end = min([o[2] for o in orphans[before + 1:] if o[2] > first] or [len(here) + 10 ** 6])

        def add(pred):
            hit = [a for a in here if pred(a)]
            return [sum(a["_raw"][k] or 0 for a in hit) for k in range(nm)] if hit else None

        out = [add(lambda a: first <= a["_at"] < end), add(lambda a: section(a) == name)]
        if name in ("income", "other income"):
            out.append(add(lambda a: a["bucket"] in INCOME and in_other_inc(a) == (name != "income")))
        elif name == "expenses":
            costs = lambda a: a["bucket"] in OPEX or left_out(a)  # noqa: E731
            out += [add(costs), add(lambda a: costs(a) or a["bucket"] in ("interest", "principal", "capex"))]
        elif name == "other expenses":
            out.append(add(lambda a: a["bucket"] in ("interest", "principal", "capex")))
        return [x for x in out if x]

    off_totals = [o for o, theirs, first in orphans if section_total(o) and not any(all(
        theirs[k] is None or abs(mine[k] - theirs[k]) <= tolerance(theirs[k]) for k in range(nm)) for mine in section_sums(o, first))]
    orphans = [o for o, _, _ in orphans]
    if off_totals:
        checks.append({"check": "Section totals match their lines", "result": "fail",
                       "detail": ", ".join(f"'{o}'" for o in off_totals) + " doesn't match the lines on the report. "
                                 "Ask for a clean export."})
    if orphans and all(section_total(o) for o in orphans) and {"noi", "netIncome"} <= set(summary_ok):
        warnings.append("The report's account names lost their indentation (this happens when a QuickBooks file is "
                        "opened and saved again in Excel), so " + ", ".join(f"'{o}'" for o in orphans) + " had no "
                        "heading above it. Net operating income and net income still matched, so the review goes on.")
    elif orphans:
        checks.append({"check": "Group totals match their groups", "result": "fail",
                       "detail": "No matching group for " + ", ".join(f"'{o}'" for o in orphans)
                                 + ". An account name may be split over two lines. Fix the labels in the CSV "
                                   "and run again."})

    # Period checks.
    expected = []
    y, mo = map(int, months[0].split("-"))
    for _ in months:
        expected.append(f"{y:04d}-{mo:02d}")
        mo += 1
        if mo == 13:
            y, mo = y + 1, 1
    if expected != months:
        checks.append({"check": "Months in order", "result": "fail", "detail": "The month columns skip or repeat."})

    # Principal and CapEx coverage, month by month: an amount in that month (an explicit 0 counts), a cash flow
    # line the report printed for that month and that matched ours, or the student's confirmation. A row with one
    # month filled says nothing about the other months.
    def has_amount(bucket, k):
        return any(a["values"][k] is not None for a in accounts if a["bucket"] == bucket)

    interest_seen = any(v for a in accounts if a["bucket"] == "interest" for v in a["values"])
    principal_seen = any(v for a in accounts if a["bucket"] == "principal" for v in a["values"])
    if no_loan and (interest_seen or principal_seen):
        shown_lines = " and ".join(x for x, seen in (("mortgage interest", interest_seen),
                                                     ("mortgage principal", principal_seen)) if seen)
        checks.append({"check": "No-loan confirmation matches the report", "result": "fail",
                       "detail": f"This report shows {shown_lines}, so there is a loan. Send the mortgage statement."})
    loan_ok_none = no_loan and not interest_seen and not principal_seen
    capex_seen = any(v for a in accounts if a["bucket"] == "capex" for v in a["values"])
    if no_capex and capex_seen:
        # "No CapEx in this period" can't be true when the report shows CapEx; blank months stay missing.
        checks.append({"check": "No-CapEx confirmation matches the report", "result": "fail",
                       "detail": "This report shows CapEx in some months, so \"no CapEx\" can't cover the blank ones. "
                                 "Ask about each blank month, or get the amounts from the bank or the balance sheet."})
    capex_none = no_capex and not capex_seen

    # Interest, month by month. Only an interest line's own amount counts (an explicit 0 counts). A net income line can't prove interest was $0, because a
    # loan with no interest recorded prints the same net income. A blank is missing, never a zero.
    zero_months, line_gaps, paid_but_closed = [], {}, []
    # The student's answers, each for one month or one loan only.
    # Every answer is checked against the report's own amounts first: an answer the report contradicts is ignored
    # with a warning, so a wrong yes can't make a missing number look proven.
    idx = {m: k for k, m in enumerate(months)}
    names = {}
    for acct in interest_accts:
        # The masked label counts too: that's the name the student and the agent see.
        names[acct["account"].strip().lower()] = acct["account"]
        names[mask_text(acct["account"]).strip().lower()] = acct["account"]
    all_year = set()  # (flag, loan) answered for every month at once
    principal_accts = [acct for acct in accounts if acct["bucket"] == "principal"]

    def amount(acct, k):
        return acct["values"][k] or 0

    def answers(items, flag):
        whole, per_loan = set(), set()
        for item in items or ():
            parts = [item] if isinstance(item, str) else list(item)
            line, month = (None, parts[0]) if len(parts) == 1 else tuple(parts) if len(parts) == 2 else (None, None)
            key = names.get(str(line).strip().lower()) if line is not None else None
            if key and str(month).strip().lower() == "all":
                per_loan.update((key, mm) for mm in months[start:])  # "all": a 0% or unused loan, every month
                all_year.add((flag, key))
                continue
            if line is None and str(month).strip().lower() == "all":
                whole.update(months[start:])
                continue
            m = parse_month(str(month), fallback_year) if month is not None else None
            if not m or m not in idx or (line is not None and not key):
                warnings.append(f"{flag} {' '.join(str(x) for x in parts)}: ignored. Give a month on this report, like "
                                f"{months[-1]}, and if you name a loan, use its name as this review's notes show it.")
            elif key:
                per_loan.add((key, m))
            else:
                whole.add(m)
        return whole, per_loan

    no_pay, no_pay_loan = answers(no_payment, "--no-payment")
    zero_ok, zero_ok_loan = answers(zero_interest_ok, "--zero-interest-ok")
    # With one loan, principal paid in a month means its payment cleared, whatever the answer says.
    one_loan = len(interest_accts) <= 1

    def principal_paid(k):
        return sum(amount(acct, k) for acct in principal_accts) > 0

    targets = [(p, loan_of(p)) for p in principal_accts]
    # With two or more loans, a principal line that names none of them could be any loan's payment.
    unclear = [p for p, loan in targets if loan is None and len(interest_accts) > 1 and used(p)]

    # An extra payment changes the total, not whether a loan's regular principal is known, so it isn't asked about.
    ask_which = [p for p in unclear if not EXTRA_PRINCIPAL.search(p["_label"])]

    def paid_on(acct, k):
        return bool(amount(acct, k)) or any(loan is acct and amount(p, k) for p, loan in targets)

    def unclear_paid(k):
        return [p["account"] for p in ask_which if amount(p, k)]

    def interest_in(acct):
        return [months[k] for k in kept if amount(acct, k)]

    for m in sorted(no_pay):
        if any(amount(acct, idx[m]) for acct in interest_accts + principal_accts):
            no_pay.discard(m)
            warnings.append(f"--no-payment {m}: ignored, because this report shows a loan payment in {m}. "
                            + ("A payment cleared, so the interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected "
                               "report." if one_loan else f"If one loan had no payment, name it: --no-payment \"LINE\" {m}."))
    for flag, key in sorted(all_year):
        acct = next(x for x in interest_accts if x["account"] == key)
        paid = [months[k] for k in kept if paid_on(acct, k)]
        if flag == "--no-payment" and paid:
            no_pay_loan = {(x, m) for x, m in no_pay_loan if x != key}
            warnings.append(f"--no-payment \"{key}\" all: ignored, because the report shows a payment on it in "
                            f"{', '.join(paid)}. Name the months that had no payment.")
    for key, m in sorted(no_pay_loan):
        acct = next(x for x in interest_accts if x["account"] == key)
        if unclear_paid(idx[m]):
            no_pay_loan.discard((key, m))
            warnings.append(f"--no-payment \"{key}\" {m}: not used yet. {' and '.join(unclear_paid(idx[m]))} was paid in "
                            f"{m}, and the report doesn't say which loan that is. Settle that first.")
        elif paid_on(acct, idx[m]):
            no_pay_loan.discard((key, m))
            warnings.append(f"--no-payment \"{key}\" {m}: ignored, because the report shows a payment on it in {m}. "
                            "The interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected report.")
    # Principal paid means at least one loan's payment cleared, so "no payment" can't be true of every loan.
    for m in sorted({m for _, m in no_pay_loan}):
        if len(interest_accts) > 1 and principal_paid(idx[m]) and \
                all((acct["account"], m) in no_pay_loan for acct in interest_accts):
            no_pay_loan = {(key, mm) for key, mm in no_pay_loan if mm != m}
            warnings.append(f"--no-payment for every loan in {m}: ignored, because principal was paid that month, so "
                            "at least one payment cleared. Name only the loans that had no payment.")
    if zero_ok and len(interest_accts) > 1:
        warnings.append(f"--zero-interest-ok {', '.join(sorted(zero_ok))}: ignored, because this report has "
                        f"{len(interest_accts)} loans. Name the 0% loan: --zero-interest-ok \"LINE\" MONTH.")
        zero_ok = set()
    # A 0% loan never shows interest. A line with interest in any month isn't one.
    if zero_ok and interest_accts and interest_in(interest_accts[0]):
        warnings.append(f"--zero-interest-ok {', '.join(sorted(zero_ok))}: ignored, because {interest_accts[0]['account']} "
                        f"shows interest in other months, so it isn't a 0% loan.")
        zero_ok = set()
    for key in sorted({k for k, _ in zero_ok_loan}):
        acct = next(x for x in interest_accts if x["account"] == key)
        if interest_in(acct):
            zero_ok_loan = {(k, m) for k, m in zero_ok_loan if k != key}
            warnings.append(f"--zero-interest-ok \"{key}\": ignored, because that line shows interest in "
                            f"{', '.join(interest_in(acct))}, so it isn't a 0% loan.")

    def loan_dates(pairs, word):
        out = {}
        for line, month in pairs or ():
            key = names.get(str(line).strip().lower())
            m = parse_month(str(month), fallback_year)
            if not key or not m:
                warnings.append(f"--loan-{word} \"{line}\" {month}: no interest line by that name, or the month "
                                "couldn't be read. Use the line's name as the report prints it and a month like 2025-03.")
                continue
            acct = next(x for x in interest_accts if x["account"] == key)
            outside = [months[k] for k in kept if (months[k] > m if word == "end" else months[k] < m)
                       and paid_on(acct, k)]
            unsure = [months[k] for k in kept if (months[k] > m if word == "end" else months[k] < m) and unclear_paid(k)]
            if unsure:
                warnings.append(f"--loan-{word} \"{key}\" {month}: not used yet. Principal was paid in {', '.join(unsure)}, "
                                "and the report doesn't say which loan that is. Settle that first.")
                continue
            if outside:
                warnings.append(f"--loan-{word} \"{key}\" {month}: ignored, because the report shows a payment in "
                                f"{', '.join(outside)}, {'after' if word == 'end' else 'before'} that month.")
                continue
            out[key] = m
            # A start before the line's first amount (or an end after its last) leaves blank months the answer
            # doesn't cover: say so, instead of asking the same question again.
            filled = [k for k in kept if acct["values"][k] is not None]
            if filled:
                edge = filled[0] if word == "start" else filled[-1]
                gap = [months[k] for k in kept if (m <= months[k] < months[edge] if word == "start"
                                                        else months[edge] < months[k] <= m)]
                if gap:
                    warnings.append(f"--loan-{word} \"{key}\" {month}: that line still has no amount in "
                                    f"{', '.join(gap)}. Did that loan {'start' if word == 'start' else 'end'} in "
                                    f"{months[edge]}? If yes, use --loan-{word} \"{key}\" {months[edge]}.")
        return out

    starts, ends = loan_dates(loan_start, "start"), loan_dates(loan_end, "end")
    for line, loan in principal_map.items():
        if not any(line in line_names(p) for p in principal_accts + [a for a, _, _ in file_principal]) \
                or not (loan == "all" or any(loan in line_names(x) for x in interest_accts)):
            warnings.append(f"--principal-for \"{line}\" \"{loan}\": ignored. Give the principal line's name, then the "
                            "loan's interest line (or all), as this review's notes show them.")

    # "This loan pays no principal" (an interest-only HELOC, say), for some months or all of them.
    no_prin = set()
    for item in no_principal or ():
        parts = [item] if isinstance(item, str) else list(item)
        if str(parts[0]).strip().lower() == "all" or parse_month(str(parts[0]), fallback_year):
            line, when = (interest_accts[0]["account"] if one_loan and interest_accts else ""), parts
        else:
            line, when = str(parts[0]).strip(), parts[1:]
        loan = next((x for x in interest_accts if line and line.lower() in line_names(x)), None)
        row = None if loan else next((x for x in principal_accts if line and line.lower() in line_names(x)), None)
        ms = months[start:] if [str(w).strip().lower() for w in when] == ["all"] else [parse_month(str(w), fallback_year) for w in when]
        if not (loan or row) or not ms or any(m not in idx for m in ms):
            warnings.append(f"--no-principal {' '.join(str(x) for x in parts)}: ignored. Give the loan's line name, then "
                            "the months on this report (or all).")
            continue
        paid = [m for m in ms if (amount(row, idx[m]) if row else any(
            x is loan and amount(p, idx[m]) and not EXTRA_PRINCIPAL.search(p["_label"]) for p, x in targets))]
        unsure = [m for m in ms if unclear_paid(idx[m])]
        if paid or unsure:
            warnings.append(f"--no-principal \"{line}\": ignored, because the report shows principal "
                            + (f"on it in {', '.join(paid)}." if paid else f"in {', '.join(unsure)} without saying which "
                               "loan it is. Settle that first."))
            continue
        no_prin.update(((loan or row)["account"], m) for m in ms)

    principal_gaps = {}  # loan or principal line -> months its principal isn't proven

    def principal_proven(k):
        """Every loan being paid that month needs its own principal: an amount, or the student's answer. One loan's
        line never covers another's, and a line can't be blank, or $0 while interest was paid, without an answer."""
        if no_loan_month(k):
            return True
        # The report's own cash flow line covers a blank month of a principal line it has. With interest paid and no principal
        # line at all, the match only shows that principal was left out.
        if one_loan and any(k in summary_ok.get(line, ()) for line in ("ocf", "ncf")) and (
                any(not p.get("_file") and not EXTRA_PRINCIPAL.search(p["_label"]) for p in principal_accts) or not any(amount(x, k) for x in interest_accts)):
            return True
        m, ok = months[k], True
        if k in extra_unclear:
            return False

        def covered(rows, loan):
            if any(vals[k] is not None for a, owner, vals in file_principal
                   if (owner is loan or owner == "all" or one_loan) and not EXTRA_PRINCIPAL.search(a["_label"])):
                return True, None
            # Extra payments alone say nothing about the regular ones.
            main = [p for p in rows if not p.get("_file") and not EXTRA_PRINCIPAL.search(p["_label"])]
            need = [p for p in main if used(p)] or main
            interest = sum(amount(x, k) for x in interest_accts if loan in (None, "all") or x is loan)
            for p in need:
                v = p["values"][k]
                if (p["account"], m) not in no_prin and (v is None or (v == 0 and interest)):
                    return False, p["account"]
            return bool(need), None

        combined = [p for p, loan in targets if loan == "all" and not EXTRA_PRINCIPAL.search(p["_label"])]
        if combined or any(owner == "all" for _, owner, _ in file_principal):
            good, name = covered(combined, "all")
            if not good:
                principal_gaps.setdefault(name or "principal", []).append(m)
            return good
        for loan in interest_accts or [None]:
            if loan and (not active(loan, k) or (loan["account"], m) in no_pay_loan or (loan["account"], m) in no_prin):
                continue
            good, name = covered([p for p, x in targets if x is loan or not interest_accts], loan)
            if not good:
                principal_gaps.setdefault(name or (loan["account"] if loan else "principal"), []).append(m)
                ok = False
        return ok

    # A line named for a loan but not for interest ("Mortgage - Chase") may be the whole payment. It counts only
    # after the student confirms it holds only interest.
    interest_only = set()
    for line in interest_line or ():
        key = names.get(str(line).strip().lower())
        if key:
            interest_only.add(key)
        else:
            warnings.append(f"--interest-line \"{line}\": no line by that name. Use the line's name as the report prints it.")
    unconfirmed = [acct for acct in interest_accts if acct.get("note") == LOAN_LINE_NOTE
                   and acct["account"] not in interest_only and any(acct["values"])]

    # A whole payment booked as "Mortgage Interest" looks like interest, so principal added from the loan file would
    # be counted twice. On a loan that pays principal, interest goes down a little every month. When one amount fills
    # half the months or more, the student checks the line against the loan statement first.
    def looks_whole(acct):
        vals = [round(amount(acct, k), 2) for k in kept if amount(acct, k) and any(
            given[k] for _, owner, given in file_principal if owner is acct or owner == "all" or one_loan)]
        # Books kept in whole dollars repeat an amount for a few months, then drop by a dollar or two.
        rounded = len(vals) > 1 and vals[-1] < vals[0] and all(0 <= a - b <= 2 for a, b in zip(vals, vals[1:]))
        return bool(vals) and not rounded and 2 * max(vals.count(v) for v in vals) >= len(vals)

    maybe_whole = [acct for acct in interest_accts if acct not in unconfirmed
                   and acct["account"] not in interest_only and looks_whole(acct)]

    def active(acct, k):
        return not (acct["account"] in starts and months[k] < starts[acct["account"]]) and \
            not (acct["account"] in ends and months[k] > ends[acct["account"]])

    def no_loan_month(k):
        # No payment cleared that month at all, or every loan on the report started later or ended earlier.
        return months[k] in no_pay or (interest_accts and not any(active(acct, k) for acct in interest_accts))

    def interest_proven(k):
        # Each loan needs its own amount every month it was active. A blank is missing, never $0, whether or not
        # another loan has an amount that month, and however few months the loan shows.
        # Principal paid means some loan was still being paid that month. Whatever mix of answers (no payment,
        # loan start, loan end) leaves no loan open then can't all be true.
        if interest_accts and principal_paid(k) and not any(
                active(acct, k) and (acct["account"], months[k]) not in no_pay_loan for acct in interest_accts):
            paid_but_closed.append(k)
            return False
        if no_loan_month(k):
            return True
        if unconfirmed:
            return False
        if not interest_accts:
            # A 0% loan can have no interest line at all: the student's answer covers it.
            return months[k] in zero_ok
        live = [acct for acct in interest_accts if active(acct, k) and (acct["account"], months[k]) not in no_pay_loan]
        blank = [acct for acct in live if acct["values"][k] is None
                 and (acct["account"], months[k]) not in zero_ok_loan]
        for acct in blank:
            line_gaps.setdefault(acct["account"], []).append(k)
        if blank:
            return False
        # Many exports print 0.00 in every empty cell. Each loan is checked on its own, so one loan's interest
        # can't hide another's $0. A $0 on a loan that shows interest in other months, or with
        # principal paid and no interest anywhere, is a missed payment, a 0% loan, or interest booked elsewhere.
        # Principal paid in a month with a $0 loan line asks, whatever another loan shows.
        ok = True
        for acct in live:
            # A $0 always asks unless answered: even a line at $0 all year with no principal could be a 0% loan,
            # an unused line of credit, or interest booked elsewhere.
            if acct["values"][k] == 0 and months[k] not in zero_ok and (acct["account"], months[k]) not in zero_ok_loan:
                zero_months.append((acct["account"], months[k]))
                ok = False
        return ok and not any(acct in live for acct in maybe_whole)

    known = {"interest": [], "principal": [], "capex": []}
    for k in range(nm):
        for bucket, lines, confirmed_none in (("interest", (), loan_ok_none),
                                              ("principal", ("ocf", "ncf"), loan_ok_none),
                                              ("capex", ("ncf",), capex_none)):
            if bucket == "interest":
                reported = interest_proven(k)
            elif bucket == "principal":
                reported = not loan_ok_none and principal_proven(k)
            else:
                reported = has_amount(bucket, k) or any(k in summary_ok.get(line, ()) for line in lines)
            if reported:
                state = "reported"
            elif confirmed_none:
                state = "confirmedNone"
            else:
                state = "missing"
            known[bucket].append(state)

    # Every check above ran on the whole report. The review itself covers at most the last 12 months.
    full_period = f"{months[0]} to {months[-1]}"
    if start:
        warnings.append(f"This report covers {nm} months ({full_period}). The review uses the last 12 "
                        f"({months[start]} to {months[-1]}). Ask before using more (--all-months).")
    elif nm > 12:
        warnings.append(f"This review covers {nm} months ({full_period}), more than a year. "
                        "The ratios and patterns are for the whole period.")

    # Which parts of the report its own totals proved, for every month kept.
    def proven(buckets, vacuous):
        accts = [a for a in accounts if a["bucket"] in buckets]
        if not accts:
            return vacuous
        return all(k in a["verified"] for a in accts for k in kept)

    # No expenses at all is a fact to prove, not a default: a report cut off after its income looks the same.
    spent = any(v for a in accounts if a["bucket"] in OPEX for v in a["values"][start:])
    if no_expenses and spent:
        checks.append({"check": "No-expenses confirmation matches the report", "result": "fail",
                       "detail": "This report shows expenses, so \"no expenses\" can't be right. Run again without --no-expenses."})
    none_spent = no_expenses and not spent
    controls = {"income": proven(INCOME, False) and section_ok["income"] >= set(kept),
                "expenses": none_spent or (proven(OPEX, True) and section_ok["expenses"] >= set(kept))}
    interest_ok = proven(["interest"], True) and all(known["interest"][k] != "missing" for k in kept)
    cert_noi = controls["income"] and controls["expenses"]
    cert_net = cert_noi and interest_ok

    # Months when the student said no loan was open (every loan started later or ended earlier). The checks need
    # them, so a month before the loan began isn't called a missed payment.
    not_open = [months[k] for k in range(start, nm)
                if interest_accts and not any(active(acct, k) for acct in interest_accts) and not principal_paid(k)]

    months = months[start:]
    for a in accounts:
        a["values"] = a["values"][start:]
    for b in BUCKETS:
        totals[b] = totals[b][start:]
    income, opex, noi, net_income, ocf, ncf = (s[start:] for s in (income, opex, noi, net_income, ocf, ncf))
    known = {b: v[start:] for b, v in known.items()}

    # Tied-out cash flow lines prove the arithmetic, not the basis: an accrual report can print them too. With no
    # basis line, the student is asked.
    # Without bills or invoices, both bases give the same report, so one answer settles it.
    cash_basis = basis_value == "cash" or bills == "no"
    if not cash_basis:
        said = ("says both Cash Basis and Accrual Basis" if len(stated) > 1 else "is on Accrual basis" if basis_value == "accrual"
                else "doesn't say Cash Basis or Accrual Basis")
        if bills == "yes":
            warnings.append(f"This report {said}, and the books use bills or invoices, so it can count money before it moves. "
                            "Cash flow needs a cash-basis report (run the same P&L on Cash basis). NOI and net income still show."
                            + (" If this one was run on Cash basis, run again with --basis cash." if not stated else ""))
        else:
            warnings.append(f"This report {said}. Do you enter bills to pay later, or send invoices, in your books? If not, Cash "
                            "and Accrual show the same numbers: run again with --bills no. If so, run again with --bills yes. "
                            "NOI and net income still show; cash flow waits for the answer.")

    uncategorized_accts = [a for a in accounts if a.get("uncategorized") and any(a["values"])]
    unsorted_total = sum(abs(v or 0) for a in uncategorized_accts for v in a["values"])
    for a in uncategorized_accts:
        where = ", ".join(f"${abs(v):,.0f} in {months[k]}" for k, v in enumerate(a["values"]) if v)
        warnings.append(f"{a['account']}: {where}. That's money with no category. Ask where it belongs.")
    for label, vals in EXPORT_UNSORTED:
        # Only the months kept for the review, like income.
        in_window = [vals[j - 1] if 0 < j <= len(vals) else None for j, _ in month_cols][start:]
        unsorted_total += sum(abs(v or 0) for v in in_window)
        if any(in_window):
            uncategorized_accts.append({"account": label, "values": in_window})
    if uncategorized_accts and unsorted_total > 0.01 * abs(sum(income)):
        checks.append({"check": "Find where this amount belongs", "result": "fail",
                       "detail": f"${unsorted_total:,.0f} is in {', '.join(a['account'] for a in uncategorized_accts)}, more than 1% "
                                 "of income. Ask where it belongs, move it to the right account in the books, and "
                                 "export the report again."})

    missing = {b: [months[k] for k, state in enumerate(known[b]) if state == "missing"] for b in known}
    def answer(flag, line, month):
        return f"{flag} {month}" if one_loan else f"{flag} \"{line}\" {month}"

    def paid_ok(line, k):
        loan = next(a for a in interest_accts if a["account"] == line)
        return any(x is loan and amount(p, k) for p, x in targets)

    def same_loan(line):
        loan = next(a for a in interest_accts if a["account"] == line)
        others = [x for x in interest_accts if not x.get("_unseen")]
        if not loan.get("_unseen") or not others:
            return ""
        return " If it's the same loan as, or its interest is already inside, " + " or ".join(f"\"{x['account']}\"" for x in others) + \
            f", run again with --principal-for \"{loan['_unseen']}\" and that name."

    if paid_but_closed:
        shown = ", ".join(months[k - start] for k in sorted(set(paid_but_closed)) if k >= start)
        warnings.append(f"Principal was paid in {shown}, so at least one loan was still being paid, but the answers "
                        "(no payment, loan start or loan end) leave no loan open then. Which loan was paid? Run again "
                        "without the answer for that loan; if its interest is missing, ask for a corrected report.")
    for acct in maybe_whole:
        warnings.append(f"{acct['account']} doesn't go down month by month the way interest does, so it may be "
                        "the whole payment (interest, principal and maybe escrow). Adding principal would count it twice. "
                        "Compare one month with the interest on the loan statement. If it matches the interest only, run "
                        f"again with --interest-line \"{mask_text(acct['account'])}\". If it's the whole payment, it "
                        "needs splitting into interest and principal in the books; ask for a corrected report.")
    for acct in unconfirmed:
        warnings.append(f"{acct['account']} is named for a loan, not for interest, so it may be the whole payment "
                        "(interest and principal together). Check the loan statement: does this line match the interest "
                        f"only? If yes, run again with --interest-line \"{mask_text(acct['account'])}\". If it matches the "
                        f"principal only, --principal-line \"{mask_text(acct['account'])}\". If it's the whole "
                        "payment, it needs splitting into interest and principal in the books; ask for a corrected report.")
    for line in dict.fromkeys(x for x, _ in zero_months if not loan_ok_none):
        acct = next(x for x in interest_accts if x["account"] == line)
        # The report may have been cut to its last 12 months by now: index into what's kept.
        kept_idx = {m: k for k, m in enumerate(months)}
        ks = [kept_idx[m] for x, m in zero_months if x == line and m in kept_idx]
        shown = [k for k in range(len(acct["values"])) if amount(acct, k)]
        # The answer that fits each kind of $0, so the student isn't sent to one the reader will refuse.
        paid_ks = [k for k in ks if paid_on(acct, k)] if shown else []
        lead = [k for k in ks if shown and k < shown[0] and k not in paid_ks]
        trail = [k for k in ks if shown and k > shown[-1] and k not in paid_ks]
        rest = [k for k in ks if k not in paid_ks + lead + trail]
        if paid_ks:
            warnings.append(f"{line} shows $0 in {', '.join(months[k] for k in paid_ks)}, but principal was paid, so "
                            "a payment cleared. The interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected report.")
        if lead:
            # $0 is an amount: the loan may have been open with a missed payment.
            ms = ", ".join(months[k] for k in lead)
            warnings.append(f"{line} shows $0 in {ms}. Was that loan already open then? If yes and no payment cleared, run "
                            f"again with {answer('--no-payment', line, 'MONTH')} for each month. If it started in "
                            f"{months[shown[0]]}, --loan-start \"{line}\" {months[shown[0]]}.")
        if trail:
            warnings.append(f"{line} shows $0 after {months[shown[-1]]}. Was that loan paid off or refinanced then? "
                            f"If yes, run again with --loan-end \"{line}\" {months[shown[-1]]}.")
        if rest and not shown and any(paid_ok(line, k) for k in range(len(months))):
            warnings.append(NO_INTEREST.format(line=line, same=same_loan(line)))
        elif rest and not shown:
            warnings.append(f"{line} shows $0 every month. Was anything paid on that loan this year? If not (not used, "
                            f"or paid off before), run again with --no-payment \"{line}\" all. If it's a 0% loan, "
                            f"--zero-interest-ok \"{line}\" all. If interest was paid, "
                            "it isn't on this report (a filter can hide it, or the books may not have it): ask for the loan statement and a corrected report.")
        elif rest:
            warnings.append(f"{line} shows $0 in {', '.join(months[k] for k in rest)}. Did a payment clear that month? "
                            f"Check the bank or loan statement. If no payment cleared (a missed or late payment), run "
                            f"again with {answer('--no-payment', line, 'MONTH')} for each month. If the payment was "
                            "made, the interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected report.")
    line_gaps = {line: [k - start for k in ks if k >= start] for line, ks in line_gaps.items() if any(k >= start for k in ks)}
    if loan_ok_none:
        line_gaps = {}  # the student said there's no loan: the question is answered
    for line, ks in line_gaps.items():
        acct = next(a for a in interest_accts if a["account"] == line)
        filled = [k for k, v in enumerate(acct["values"]) if v is not None]
        if not filled and any(paid_ok(line, k) for k in range(len(months))):
            warnings.append(NO_INTEREST.format(line=line, same=same_loan(line)))
            continue
        if not filled and line in old_open:
            continue  # asked once, above, for every old loan together
        if not filled:
            # Blank every month: an unused line of credit, a 0% loan, or interest booked somewhere else.
            warnings.append(f"{line} has no amount in any month. Was anything paid on that loan this year? If not (not "
                            f"used, or paid off before), run again with --no-payment \"{line}\" all. If it's a 0% loan, "
                            f"--zero-interest-ok \"{line}\" all. If interest was paid, "
                            "it isn't on this report (a filter can hide it, or the books may not have it): ask for the loan statement and a corrected report.")
            continue
        lead = [k for k in ks if k < filled[0]]
        trail = [k for k in ks if k > filled[-1]]
        inner = [k for k in ks if filled[0] < k < filled[-1]]
        if lead:
            warnings.append(f"{line} has no amount before {months[filled[0]]}. Did that loan start in "
                            f"{months[filled[0]]}? If yes, run again with --loan-start \"{line}\" {months[filled[0]]}. "
                            "If it was paid before then, the interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected report.")
        if trail:
            warnings.append(f"{line} has no amount after {months[filled[-1]]}. Was that loan paid off or refinanced "
                            f"then? If yes, run again with --loan-end \"{line}\" {months[filled[-1]]}. If it was still "
                            "being paid, the interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected report.")
        # A month with principal paid had a payment, so "no payment" can't be the answer there.
        paid_inner = [k for k in inner if paid_ok(line, k)]
        if paid_inner:
            ms = ", ".join(months[k] for k in paid_inner)
            warnings.append(f"{line} is blank in {ms}, but principal was paid that month, so a payment cleared. The "
                            "interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected report.")
        inner = [k for k in inner if k not in paid_inner]
        if inner:
            ms = ", ".join(months[k] for k in inner)
            warnings.append(f"{line} is blank in {ms}. Did a payment clear that month? Check the bank or loan "
                            f"statement. If none cleared, run again with {answer('--no-payment', line, 'MONTH')}. If it was paid, the "
                            "interest isn't on this report (a filter can hide it, or the books may not have it): ask for a corrected report.")
    failed = [c for c in checks if c["result"] == "fail"]
    reason = ("a report check failed" if failed else "accrual basis" if basis_value == "accrual" and not cash_basis else
              "basis unknown" if not cash_basis else "missing interest" if missing["interest"] else
              "not verified: totals not checked" if not cert_net else
              "missing principal" if missing["principal"] else "missing CapEx" if missing["capex"] else None)
    ocf_ok = reason is None or reason == "missing CapEx"
    ncf_ok = reason is None
    controls["cashFlow"] = ncf_ok

    if nm - start < 12:
        warnings.append(f"Only {len(months)} month{'' if len(months) == 1 else 's'}. The four patterns and the 12-month metrics need 12.")
    # A loan with no interest all year is asked about first: if it was never used, this question goes away.
    idle = [x for x in interest_accts if not any(x["values"]) and not line_names(x) & unused
            and (x["account"], months[-1]) not in zero_ok_loan]
    for p in ask_which if not idle else ():
        twins = sum(1 for x in principal_accts if x["_label"] == p["_label"]) > 1
        warnings.append(f"{p['account']} doesn't say which loan it pays. Does it cover every loan, or one of them? Every "
                        f"loan: run again with --principal-for \"{mask_text(p['account'] if twins else p['_label'])}\" all. One loan: the same, with "
                        "that loan's name instead of all ("
                        + ", ".join(f"\"{x['account']}\"" for x in interest_accts) + ").")
    asked = False
    unseen = [x for x in interest_accts if x.get("_unseen") and (x["account"], months[-1]) not in zero_ok_loan]
    for line, ms in principal_gaps.items():
        # A month whose interest is still being asked about gets one question, not two: "no payment" answers both.
        pending = {m for x, m in zero_months if x == line} | {months[k] for k in line_gaps.get(line, ())}
        ms = [m for m in ms if m in months and m not in pending]
        if not ms or ask_which or line == "principal":
            continue
        if unseen and any(x["account"] == line and not x.get("_unseen") for x in interest_accts):
            asked = True
            continue  # the principal that has no interest line may be this loan's: that's asked first
        asked = True
        if any(x["account"] == line for x in unconfirmed):
            continue  # what this line holds is asked first
        loan = next((x for x in interest_accts if x["account"] == line), None)
        row = next((x for x in principal_accts if x["account"] == line), None)
        if loan is None and row and not any(row["values"]):
            warnings.append(f"{line} shows $0 or nothing in every month, but interest was paid. Is that loan interest only? "
                            f"If yes, run again with --no-principal \"{line}\" all. If it pays principal, get the monthly "
                            "amounts from the loan statement and put them in the loan file.")
        elif loan is None:
            warnings.append(f"{line} has no amount (or $0) in {', '.join(ms)}. How much principal was paid then? Check the "
                            "loan statement and put it in the loan file, or, if none was paid, run again with "
                            f"--no-principal \"{line}\" {' '.join(ms)}.")
        else:
            column = next((a["_label"] for a, _, _ in file_principal), None)
            warnings.append(f"No principal for {line} in {', '.join(ms)}. Does that loan pay principal, or interest only? "
                            f"Interest only: run again with --no-principal \"{line}\" {'all' if len(ms) == len(months) else ' '.join(ms)}. "
                            "If it pays principal, get it from the loan statement and add a column named "
                            f"\"{line if len(interest_accts) > 1 else 'Mortgage'} Principal\" to the loan file."
                            + (f" If {column} in the file already includes it, --principal-for \"{column}\" all."
                               if column and len(interest_accts) > 1 else ""))
    if missing["principal"] and not (asked or extra_unclear or ask_which or line_gaps or zero_months or paid_but_closed or unconfirmed):
        warnings.append("No mortgage principal for " + ", ".join(missing["principal"]) + ". Ask for the mortgage "
                        "statement (or confirm there's no loan). Cash flow can't be shown until then.")
    if missing["capex"]:
        warnings.append("No CapEx figure for " + ", ".join(missing["capex"]) + ". Ask whether anything was "
                        "replaced or improved (or confirm there was nothing). Net cash flow can't be shown until then.")
    if missing["interest"]:
        if principal_seen and not interest_seen and not zero_months and not unseen:
            warnings.append("Mortgage principal was paid, but there's no mortgage interest anywhere on the report. Ask "
                            "for the mortgage statement to check where the interest was recorded. Net income and cash "
                            "flow wait until then.")
        elif not (line_gaps or zero_months or paid_but_closed or unconfirmed or maybe_whole or unseen):
            # Each loan's own question above already names its months; this general line would list months
            # other loans do have.
            warnings.append("No mortgage interest for " + ", ".join(missing["interest"]) + ". Ask for the mortgage "
                            "statement (or confirm there's no loan). If it's a 0% loan, run again with "
                            "--zero-interest-ok all. Net income and cash flow wait until then; a "
                            "blank month isn't treated as $0.")

    # Fail closed. "Ready" means the report's own totals were checked and matched for income and expenses in every
    # month, not just that nothing failed. A real $0 (a vacant property) is fine when the totals prove it.
    income_accts = [a for a in accounts if a["bucket"] in INCOME]
    if not income_accts or sum(income) < 0:
        checks.append({"check": "Income found", "result": "fail",
                       "detail": f"Income adds to {sum(income):,.2f} for the period. The income lines weren't found "
                                 "or were read as expenses. Check that the export has its Income section."})
    elif sum(income) == 0:
        warnings.append("Income is $0 for the whole period. If the property was vacant, that's the answer; confirm it.")
    failed = [c for c in checks if c["result"] == "fail"]
    if not any(a["verified"] for a in accounts):
        warnings.append("No report totals to check against. Ask for the export with totals.")
    elif not cert_noi:
        unproven = [n for n, ok in (("income", controls["income"]), ("expenses", controls["expenses"])) if not ok]
        if not spent and not controls["expenses"]:
            warnings.append("This report shows no expenses, and nothing on it proves they were $0. It may be cut off. Ask: \"Did "
                            f"this property really have no expenses from {months[0]} to {months[-1]}?\" If it had some, ask for "
                            "the whole report. If it truly had none, run again with --no-expenses.")
        warnings.append(f"Not every month of {' and '.join(unproven)} was checked against a report total, so NOI and "
                        "net income aren't proven. Ask for the export with a total for each section (or NOI and net "
                        "income lines).")
    if failed:
        status = "Needs Review"
    elif not cert_noi:
        status = "Unverified"
    else:
        status = "Ready" if ncf_ok else "Waiting for Data"

    # Everything that changes the numbers, so a dashboard or history save can refuse a stale or mixed pair.
    run_parts = [report_bytes, extras_bytes, prop_name.encode("utf-8"), ",".join(months).encode(),
                 f"{basis_value}|{basis_from}|loan:{no_loan}|capex:{no_capex}|all:{all_months}|rent:{rent_account}|zero:{sorted(zero_ok)}|nopay:{sorted(no_pay)}|start:{sorted(starts.items())}|end:{sorted(ends.items())}"
                 f"|nopayloan:{sorted(no_pay_loan)}|zeroloan:{sorted(zero_ok_loan)}|interestonly:{sorted(interest_only)}|noprincipal:{sorted(no_prin)}|principalfor:{sorted(principal_map.items())}|principalline:{sorted(principal_line or ())}|extra:{extra_included}|sheet:{sheet}|old:{old_loans_closed}|bills:{bills}|noexpenses:{no_expenses}|negative:{sorted(sign_answers.items())}|lineis:{sorted(said_is.items())}".encode()]
    run_id = hashlib.sha256(b"\x1f".join(run_parts)).hexdigest()[:12]

    month_rows = []
    for k, m in enumerate(months):
        row = {"m": m}
        for b in BUCKETS:
            row[b] = totals[b][k]
        row["detail"] = {"repairs": [{"type": a.get("repairType", "general"), "account": a["account"],
                                      "amount": a["values"][k], **({"labelSuspect": True} if a.get("labelSuspect") else {})}
                                     for a in accounts if a["bucket"] == "repairs" and a["values"][k]]}
        month_rows.append(row)

    return mask_numbers({
        "status": status,
        "source": {"file": Path(path).name, "period": f"{months[0]} to {months[-1]}", "months": len(months),
                   "basis": basis_value, "basisFrom": basis_from, "billsOrInvoices": bills, "extras": extras_used, "id": source_id,
                   "fileId": file_id, "figures": {m: figures[m] for m in months if m in figures},
                   # The loan file by what's in it, when it holds any money at all.
                   "extrasId": hashlib.sha256(extras_bytes).hexdigest()[:12] if extras and any(
                       v for a in accounts if a.get("_file") for v in a["values"]) else None,
                   # Each payment on its own, so one roof or one loan on two properties is seen wherever it's written.
                   "paymentFigures": payment_figures(accounts, [(b, v[start:]) for b, v in file_given], months),
                   "runId": run_id, "tiedOut": cert_noi and not failed, "controls": controls,
                   "certified": {"noi": cert_noi and not failed, "netIncome": cert_net and not failed, "operatingCashFlow": ocf_ok,
                                 "netCashFlow": ncf_ok},
                   **({"fullPeriod": full_period, "trimmed": True} if start else {})},
        "property": {"name": prop_name, "reportTitle": report_title, "scope": scope, "scopeAll": scope_all, "scopeSeveral": several, "unlabeledExport": UNLABELED_NOTE in export_notes, "headerLines": header_lines,
                     # Full-name fingerprints, so the checks can match a name whose digits are masked here.
                     "labelKeys": {mask_text(x): name_key(x) for x in [report_title, *scope, *header_lines, *extras_props,
                                                                       Path(extras).stem if extras else ""] if x},
                     "extrasProperties": extras_props, "extrasFile": Path(extras).stem if extras else "",
                     "months": month_rows},
        "cashFlow": {"ocfVerified": ocf_ok, "ncfVerified": ncf_ok, "reason": reason,
                     "months": {m: {"interest": known["interest"][k], "principal": known["principal"][k],
                                    "capex": known["capex"][k]} for k, m in enumerate(months)},
                     "interest": known["interest"], "principal": known["principal"], "capex": known["capex"],
                     "missing": missing, "loanNotOpen": not_open,
                     # Months with no interest where the student's own answer said why (a 0% loan, or nothing paid). The
                     # checks honor it instead of calling the loan's interest missing.
                     "zeroInterestConfirmed": [m for k, m in enumerate(months) if known["interest"][k] == "reported"
                                               and not totals["interest"][k]]},
        "checks": checks,
        "warnings": warnings,
        "measures": {"netIncome": "Net income here is the course measure: NOI less mortgage interest. It can differ "
                                  "from the P&L's own net income line when the report has other items."},
        "accountSeries": [{"account": a["account"], "bucket": a["bucket"], "values": a["values"],
                           **({"labelSuspect": True} if a.get("labelSuspect") else {})}
                          for a in accounts if a["bucket"] in BUCKETS and a["bucket"] != "repairs"],
        "mapping": [{"account": a["account"], "group": " / ".join(a["path"]), "bucket": a["bucket"],
                     # An account with nothing in the months reviewed isn't worth a question.
                     **({"note": a["note"]} if a.get("note") and (not start or any(a["values"])) else {}),
                     **({"needsConfirmation": True} if a.get("needsConfirmation") and (not start or any(a["values"])) else {}),
                     **({"labelSuspect": True} if a.get("labelSuspect") else {})} for a in accounts],
        "totals": {"income": sum(income), "operatingExpenses": sum(opex), "noi": sum(noi),
                   "interest": sum(v or 0 for v in totals["interest"]) if not missing["interest"] else None,
                   "interestKnown": sum(v or 0 for v in totals["interest"]),
                   "netIncome": sum(net_income) if not missing["interest"] else None,
                   "principal": sum(v or 0 for v in totals["principal"]), "operatingCashFlow": sum(ocf) if ocf_ok else None,
                   "capex": sum(v or 0 for v in totals["capex"]), "netCashFlow": sum(ncf) if ncf_ok else None},
    })


def fmt(v):
    return "needs input" if v is None else f"{v:,.0f}"


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows prints cp1252 by default, which breaks accented names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("report")
    ap.add_argument("--property")
    ap.add_argument("--extras", help="CSV with Month, Mortgage Principal and CapEx columns (one "
                                         "more \"... Principal\" column for each other loan)")
    ap.add_argument("--no-loan", action="store_true", help="The student confirmed there's no mortgage on this property")
    ap.add_argument("--no-capex", action="store_true", help="The student confirmed nothing was replaced or improved")
    ap.add_argument("--no-expenses", action="store_true",
                    help="The student confirmed the property truly had no expenses in the report's months")
    ap.add_argument("--negative-means", action="append", nargs="+", default=[], metavar="COLUMN_THEN_WORD",
                    help="What negative principal or CapEx amounts are, from the student: payment or refund (after the "
                         "column's name when columns differ)")
    ap.add_argument("--line-is", action="append", nargs=2, default=[], metavar=("LINE", "COST_INCOME_OWNER_OR_SEPARATE"),
                    help="What a line like \"Reserve Contributions\" is, from the student: cost, income or owner. Or separate, when it "
                         "isn't the same payment as another line with the same amount")
    ap.add_argument("--all-months", action="store_true",
                    help="Keep every month of a report longer than 12 months (the student asked for it)")
    ap.add_argument("--basis", choices=["cash", "accrual"],
                    help="The student confirmed how the report was run, when the report doesn't say")
    ap.add_argument("--bills", choices=["yes", "no"],
                    help="Whether the student enters bills or invoices. No: cash and accrual reports are the same")
    ap.add_argument("--rent-account", help="The income line the student confirmed is the rent, when none is named rent")
    ap.add_argument("--zero-interest-ok", action="append", nargs="+", default=[], metavar="LINE_OR_MONTH",
                    help="The student confirmed $0 interest is real (a 0%% loan): MONTH, or \"LINE\" MONTH when "
                         "there is more than one loan. Once per month")
    ap.add_argument("--no-payment", action="append", nargs="+", default=[], metavar="LINE_OR_MONTH",
                    help="The student checked: no loan payment cleared that month: MONTH for every loan, or "
                         "\"LINE\" MONTH for one loan. Once per month")
    ap.add_argument("--loan-start", action="append", nargs=2, default=[], metavar=("LINE", "MONTH"),
                    help="The student confirmed this interest line's loan started that month")
    ap.add_argument("--loan-end", action="append", nargs=2, default=[], metavar=("LINE", "MONTH"),
                    help="The student confirmed this interest line's loan was paid off or refinanced that month")
    ap.add_argument("--interest-line", action="append", default=[], metavar="LINE",
                    help="The student checked the loan statement: this line holds only interest")
    ap.add_argument("--no-principal", action="append", nargs="+", default=[], metavar="LINE_THEN_MONTHS",
                    help="The student confirmed no principal was paid: \"LINE\" then months, or \"LINE\" all for an "
                         "interest-only loan")
    ap.add_argument("--principal-line", action="append", default=[], metavar="LINE",
                    help="The student confirmed this loan-named line holds only principal")
    ap.add_argument("--sheet", help="Which sheet to read, when the workbook has a report for each property")
    ap.add_argument("--old-loans-closed", action="store_true",
                    help="The student confirmed the loans with no interest in the months reviewed were paid off before them")
    ap.add_argument("--extra-included", choices=["yes", "no"],
                    help="Whether the loan file's amounts already include the report's extra principal payments")
    ap.add_argument("--principal-for", action="append", nargs=2, default=[], metavar=("PRINCIPAL_LINE", "LOAN_OR_ALL"),
                    help="The student said which loan a principal line or loan file column pays, or all")
    ap.add_argument("--out", help="Write the full result as JSON here")
    args = ap.parse_args()
    result = read_report(args.report, args.property, args.extras, args.no_loan, args.no_capex, args.all_months,
                         args.basis, args.rent_account, args.zero_interest_ok,
                         args.no_payment, args.loan_start, args.loan_end, args.interest_line, args.no_principal,
                         args.principal_for, args.principal_line, args.extra_included, args.sheet, args.old_loans_closed, args.bills,
                         args.no_expenses, args.negative_means, args.line_is)
    if args.out:
        # Strict JSON: a NaN or infinity here would break the dashboard, so refuse rather than write it.
        Path(args.out).write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    t = result["totals"]
    print(f"Status: {result['status']}")
    print(f"Source: {result['source']['file']} | {result['source']['period']} | basis: {result['source']['basis']} "
          f"| id {result['source']['id']} | run {result['source']['runId']}")
    print(f"Income {t['income']:,.0f} | Opex {t['operatingExpenses']:,.0f} | NOI {t['noi']:,.0f} | "
          f"Net income (NOI less interest) {fmt(t['netIncome'])} | Operating CF {fmt(t['operatingCashFlow'])} | "
          f"Net CF {fmt(t['netCashFlow'])}")
    passed = sum(1 for c in result["checks"] if c["result"] == "pass")
    print(f"Checks: {passed} passed, {len(result['checks']) - passed} failed")
    for c in result["checks"]:
        if c["result"] == "fail":
            print(f"  FAIL {c['check']}: {c['detail']}")
    for w in result["warnings"]:
        print(f"  NOTE {w}")
    for m in result["mapping"]:
        if m.get("note"):
            name = "(an account with an unusual name)" if m.get("labelSuspect") else m["account"]
            print(f"  MAP  {name} -> {m['bucket']}: {m['note']}")


if __name__ == "__main__":
    main()
