#!/usr/bin/env python3
"""Turn approved monthly review findings into follow-up drafts: emails, tasks, and owner-report lines.
Every draft is tagged with the finding it came from. Nothing is sent or created here; the student approves each one.

Usage:
  python make_followups.py NAME-findings.json [more findings.json ...] [--names names.json] [--due-days 7] [--out followups.json]

--names is optional JSON: {"student": "NAME", "bookkeeper": "NAME", "pm": "NAME", "vendor": "City Water"}
Drafts state only what the numbers show and ask about causes; they never assert a cause the student hasn't confirmed.
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
BUCKETS = {"rent": "Rent", "otherIncome": "Other income", "repairs": "Repairs", "mgmt": "Management",
           "utilities": "Utilities", "taxes": "Property taxes", "insurance": "Insurance", "hoa": "HOA",
           "otherOpex": "Other operating expenses", "interest": "Mortgage interest", "principal": "Mortgage principal",
           "capex": "CapEx"}
# Account names and file names come from the student's files. Text that reads like an instruction or an address
# must never ride into an outgoing draft (outside review M6), so the draft uses the bucket name instead.
NOTICE = "Student education. Based on the numbers you supplied. Not verified and not for lender reliance."
# The same rule as read_pl.py's SUSPECT.
INSTRUCTION_LIKE = re.compile(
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


def suspect_label(text):
    return bool(text) and (len(text) > 60 or bool(INSTRUCTION_LIKE.search(text)))


def safe_finding(f):
    raw = f.get("line") or ""
    if not (f.get("labelSuspect") or suspect_label(raw)):
        return f
    targets = (f.get("cells") or {}).get("targets") or [{}]
    name = BUCKETS.get(targets[0].get("bucket"), "This expense line")
    g = dict(f, line=name)
    for key in ("what", "observation", "ask", "evidenceNeeded", "causes", "possibleCause"):
        if isinstance(g.get(key), str):
            text = g[key].replace(raw, name) if raw else g[key]
            if INSTRUCTION_LIKE.search(text):
                text = f"The {name.lower()} line was flagged. See the dashboard for the numbers."
            g[key] = text
    return g


def cash_phrase(data, totals):
    """Say a cash flow figure only when the reader verified it; otherwise say why it isn't known."""
    cf = data.get("cashFlow") or {}
    reason = str(cf.get("reason") or "")
    unverified = data.get("readerStatus") == "Unverified"
    if totals.get("netCashFlow") is not None and cf.get("ncfVerified", True) and not unverified:
        return f"net cash flow {money(totals['netCashFlow'])}"
    controls = (data.get("source") or {}).get("controls") or {}
    if unverified and not any(controls.get(a) for a in ("income", "expenses")):
        return "net cash flow not shown (not verified: no report totals were checked)"
    if unverified or re.search(r"not verified|unverified", reason, re.I):
        # Say which area didn't tie out, not that nothing was checked.
        areas = [a for a in ("income", "expenses") if controls.get(a) is False]
        return ("net cash flow not shown (not verified: the report's totals didn't cover "
                + (" and ".join(areas) if areas else "every section") + " in every month)")
    if re.search(r"accrual", reason, re.I):
        return "net cash flow isn't shown yet for this accrual report; confirm whether the books use bills or invoices"
    if reason:
        return f"net cash flow not known yet ({reason})"
    return "net cash flow not known yet (waiting on the mortgage statement and CapEx)"


def lead_lower(text):
    # "The invoices..." reads wrong mid-sentence; keep acronyms like "HOA" as they are.
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


def months_reviewed(data):
    """The real number of months in the review, not an assumed 12."""
    if data.get("periodMonths"):
        return int(data["periodMonths"])
    if (data.get("source") or {}).get("months"):
        return int(data["source"]["months"])
    m = re.match(r"(\d{4})-(\d{2}) to (\d{4})-(\d{2})", data.get("period") or "")
    if m:
        y1, m1, y2, m2 = map(int, m.groups())
        return (y2 - y1) * 12 + m2 - m1 + 1
    return None


def money(v):
    return f"(${abs(v):,.0f})" if v < 0 else f"${v:,.0f}"


def mlab(m):
    y, mo = m.split("-")
    return f"{MON[int(mo) - 1]} {y}"


def recipient(who, names):
    w = (who or "").lower()
    if "property manager" in w:
        return "pm", names.get("pm", "[property manager]")
    if "bookkeeper" in w:
        return "bookkeeper", names.get("bookkeeper", "[bookkeeper]")
    if "utility" in w or "vendor" in w:
        return "vendor", names.get("vendor", "[utility company or vendor]")
    if "contractor" in w:
        return "pm", names.get("pm", "[property manager]")
    return "bookkeeper", names.get("bookkeeper", "[bookkeeper]")


def email_for(f, prop, names, period_months=None):
    role, to = recipient(f.get("who"), names)
    you = names.get("student", "[You]")
    months = ", ".join(mlab(m) for m in f.get("months", [])[:3])
    p, line = f["pattern"], f["line"]
    seen = f.get("observation") or f["what"]
    evidence = f"\n\nIt would help to see {lead_lower(f['evidenceNeeded'].rstrip('.'))}." if f.get("evidenceNeeded") else ""
    if p == "missing" and line == "Property taxes":
        subject = f"Property taxes on {prop}"
        # Only say escrow paid them when the profile says the property is escrowed (outside review H6, L5).
        if f.get("escrowed") is True:
            body = (f"Hi {to},\n\nI was going through the P&L for {prop} and I am not seeing a property tax expense for the year. "
                    "The loan escrows property taxes. Can you check whether they were paid in this period and how "
                    f"that was recorded?{evidence}\n\nThank you,\n" + you)
        else:
            body = (f"Hi {to},\n\nI was going through the P&L for {prop} and I am not seeing a property tax expense for the year.\n\n"
                    "Can you check whether the property taxes were paid this year, and if they were, where they were "
                    f"recorded?{evidence}\n\nThank you,\n" + you)
        template = "B2"
    elif p == "missing" and line == "Mortgage payment":
        subject = f"{prop}, {months}"
        body = (f"Hi {to},\n\nI could not find the mortgage payment on {prop} for {months}. Every other month has it.\n\n"
                "Can you take a look and let me know where it's sitting? It may have landed in a different category "
                f"or property, or the payment may not have gone out.{evidence}\n\nThanks,\n" + you)
        template = "B4"
    elif p == "jump" and line == "Rent":
        subject = f"{prop}, {months} statement"
        body = (f"Hi {to},\n\nI was reviewing the {months} statement for {prop}. {seen}\n\n"
                "Can you let me know what happened? Was it a partial payment, or a disbursement that wasn't split "
                f"between income and expenses?{evidence}\n\nThanks,\n" + you)
        template = "PM fee or rent"
    elif p == "jump" and line == "Management":
        subject = f"{prop}, {months} statement"
        # Ask, don't assert: a double charge is one possible cause, not a finding.
        body = (f"Hi {to},\n\n{seen}\n\nCan you let me know what happened? Can you tell me whether the fee was "
                f"charged twice?{evidence}\n\nThanks,\n" + you)
        template = "PM fee or rent"
    elif p == "repeat":
        subject = f"{line} at {prop}"
        total = f["what"].split(", ")[-1].replace(" in total.", "")
        so_far = f", about {total} so far" if total.startswith("$") else ""
        of = f" of the {period_months} months I reviewed" if period_months else ""
        body = (f"Hi {to},\n\nI am seeing {line.lower()} at {prop} in {len(f.get('months', []))}{of}{so_far}.\n\n"
                "Before we keep paying for these one at a time, can we get someone to look at the whole "
                f"system and quote a fix or a replacement?{evidence}\n\nThanks,\n" + you)
        template = "PM repeat repairs"
    elif p == "creep" and role == "vendor":
        subject = f"{line} bill at {prop}"
        body = (f"Hi,\n\nThe {line.lower()} bill at {prop} has been going up. {seen}\n\n"
                f"Can you check the meter and the account for a leak or a billing problem, and tell me what you find?{evidence}\n\n"
                "Thanks,\n" + you)
        template = "Utility or vendor"
    else:
        subject = f"{prop}: {line}"
        body = (f"Hi {to},\n\nI was reviewing {prop} and noticed this: {seen}\n\n{f['ask']}{evidence}\n\nThanks,\n" + you)
        template = "General"
    return {"to": to, "role": role, "subject": subject, "body": body, "template": template}


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows prints cp1252 by default, which breaks accented names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("findings", nargs="+")
    ap.add_argument("--names")
    ap.add_argument("--due-days", type=int, default=7)
    ap.add_argument("--out")
    args = ap.parse_args()
    names = json.loads(Path(args.names).read_text(encoding="utf-8")) if args.names else {}
    due = (datetime.date.today() + datetime.timedelta(days=args.due_days)).isoformat()

    drafts, report = [], []
    for path in args.findings:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        prop = data["property"]
        if suspect_label(prop):
            prop = "the property"
        period_months = months_reviewed(data)
        findings = [safe_finding(f) for f in data.get("findings", [])]
        for f in findings:
            tag = f"{prop} {f['id']}: {f['pattern']} on {f['line']}"
            drafts.append({"kind": "email", "from": tag, "status": "draft, needs your yes",
                           **email_for(f, prop, names, period_months)})
            notes = f"{f.get('observation') or f['what']} Ask: {f['ask']}"
            if f.get("evidenceNeeded"):
                notes += f" Evidence needed: {f['evidenceNeeded']}"
            drafts.append({"kind": "task", "from": tag, "status": "draft, needs your yes",
                           "title": f"{prop}: follow up on {f['line'].lower()}", "due": due, "notes": notes})
        t = data["totals"]
        top = findings[0] if findings else None
        cash = cash_phrase(data, t)
        certified = (data.get("source") or {}).get("certified") or {}
        if t.get("netIncome") is None:
            ni = "net income needs input (" + ((data.get("cashFlow") or {}).get("reason") or "missing interest") + ")"
        elif (certified.get("netIncome") is False or data.get("readerStatus") == "Unverified"
              or (data.get("cashFlow") or {}).get("netIncomeVerified") is False):
            ni = f"net income {money(t['netIncome'])} (not verified against the report's totals)"
        else:
            ni = f"net income {money(t['netIncome'])}"
        report.append({"property": prop, "period": data["period"],
                       "line": (f"{ni[:1].upper() + ni[1:]}, {cash}. "
                                + (f"Chasing first: {top['line'].lower()} ({top.get('observation') or top['what']})"
                                   if top else "Nothing flagged.") + " " + NOTICE)})
    drafts, report = mask_numbers(drafts), mask_numbers(report)
    out = {"drafts": drafts, "ownerReport": report,
           "notice": NOTICE,
           "note": "Drafts only. Nothing is sent, scheduled, or created until the student says yes to each one."}
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    emails = [d for d in drafts if d["kind"] == "email"]
    print(f"{len(emails)} email drafts and {len(drafts) - len(emails)} task drafts, each tagged with its finding.")
    for d in emails:
        print(f"  [{d['from']}] to {d['to']}: {d['subject']} (template {d['template']})")


if __name__ == "__main__":
    main()
