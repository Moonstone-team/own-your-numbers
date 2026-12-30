#!/usr/bin/env python3
"""Build the Own Your Numbers dashboard (one self-contained HTML file) from the monthly review outputs.

Usage:
  python build_dashboard.py --pair NAME-read.json NAME-findings.json [--pair ...]
                            [--profile portfolio-profile.md] [--log decisions.json]
                            [--loans-ok "A" "B"] [--loan-file-ok "A" "B"] [--status "Needs Review"] [--next-review "Nov 18: bring ..."] --out dashboard.html

--pair takes the reader output and the checks output for one property; repeat it for each property.
--log is optional JSON: {"decisions": [{"what", "owner", "date"}], "watch": [{"item", "property", "firstSeen", "months", "status"}]}
The template does all the math. This script only collects the data and drops it in.
It refuses a pair whose reader and checks files came from different reports, and any number that isn't finite.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "assets" / "dashboard.html"
MON = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
       "November", "December"]


def combine_rules():
    """The monthly review's own rules for adding properties together, so the dashboard and the combined table agree."""
    path = HERE.parent.parent / "oyn-monthly-review" / "scripts" / "combine_properties.py"
    if not path.exists():
        sys.exit("More than one property needs the oyn-monthly-review skill next to this one: its rules catch a loan or a report "
                 "counted twice. The dashboard was not built.")
    spec = importlib.util.spec_from_file_location("combine_properties", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def portfolio_questions(pairs, loans_ok, same_ok, file_ok=()):
    """What has to be answered before the loan lines of these [(read, findings)] can be added up."""
    if len(pairs) < 2:
        return []
    rules = combine_rules()
    props = [rules.facts(found) for _, found in pairs]
    twice = rules.same_report_problem([(p["all"], read.get("source") or {}) for p, (read, _) in zip(props, pairs)], same_ok)
    if twice:
        sys.exit(f"{twice} The dashboard was not built.")
    # Compared over the months the portfolio adds up: the ones every property has.
    shared = set.intersection(*[{m["m"] for m in read["property"]["months"]} for read, _ in pairs])
    for p, (read, _) in zip(props, pairs):
        seen = [m.get("interest") for m in read["property"]["months"] if m["m"] in shared]
        p["row"]["interest"] = rules.cents(sum(v or 0 for v in seen)) if any(seen) else None
        paid = [m.get("principal") for m in read["property"]["months"] if m["m"] in shared]
        p["row"]["principal"] = rules.cents(sum(v or 0 for v in paid)) if any(paid) else None
        p["loanFile"] = (read.get("source") or {}).get("extrasId")
    return rules.loan_questions(props, rules.settled(props, loans_ok),
                                rules.settled(props, file_ok, "--loan-file-ok"))


class BadNumber(ValueError):
    pass


def _finite(text):
    v = float(text)
    if not math.isfinite(v):
        raise BadNumber(text)
    return v


def _no_constant(text):
    raise BadNumber(text)


def strict_json(text, where):
    # NaN or Infinity in the data breaks the dashboard's JavaScript, and a blank shown as a number is a lie. Stop here.
    try:
        return json.loads(text, parse_float=_finite, parse_constant=_no_constant)
    except BadNumber as e:
        sys.exit(f"{where} has a number that is not a real number ({e}). Fix the report or rerun the reader; "
                 "the dashboard was not built.")


def load_profile(path):
    if not path:
        return {}
    m = re.search(r"```json\s*(\{.*?\})\s*```", Path(path).read_text(encoding="utf-8"), re.S)
    return strict_json(m.group(1), path) if m else {}


def same_report(read, found):
    """The checks file must come from the same report as the reader file (outside review H2)."""
    rs, fs = read.get("source") or {}, found.get("source") or {}
    if rs.get("runId") and fs.get("runId"):
        # One run ID covers the file, the extras, the months used and the checks, so stale findings can't ride along.
        if rs["runId"] != fs["runId"]:
            return False
    if rs.get("id") and fs.get("id"):
        return rs["id"] == fs["id"]
    if fs:
        return (rs.get("file"), rs.get("period")) == (fs.get("file"), fs.get("period"))
    # Older checks files carry only the period and the property name.
    return found.get("period") == rs.get("period") and found.get("property") == read["property"]["name"]


def checks_id(run_id, prop, portfolio):
    """Same ID the checks compute: the reader run plus the profile facts they used (keep in step with review_checks)."""
    facts = {"property": {k: v for k, v in (prop or {}).items() if not str(k).startswith("_")},
             "portfolio": portfolio or {}}
    blob = json.dumps({"run": run_id, **facts}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def stale_profile(read, found, profile):
    """With --profile, the checks must have used this profile's facts for this property, not an older version."""
    if "checksId" not in found:
        return ""
    if not profile:
        # Checks that used a profile's facts can only be shown alongside that profile, or a stale pair slips through.
        return ("these checks used the Portfolio Profile, so the dashboard needs it too (--profile) to confirm "
                "they match the current one") if found.get("profileProperty") else ""
    name = found.get("profileProperty")
    props = [p for p in profile.get("properties", []) if name and str(p.get("name", "")).strip().lower() == name.strip().lower()]
    prop = props[0] if props else {}
    portfolio = {k: v for k, v in profile.items() if k != "properties"}
    if checks_id((read.get("source") or {}).get("runId"), prop, portfolio if prop else {}) != found["checksId"]:
        return "the profile changed since these checks ran (or they used another property's facts)"
    return ""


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

def unverified(read):
    return read.get("status") == "Unverified" or not read.get("checks")


def cash_flow(read, found=None):
    cf = dict(read.get("cashFlow") or {"ocfVerified": False, "ncfVerified": False, "missing": {}})
    if unverified(read):
        # No report totals were checked, so cash flow is never a headline number, whatever the reader computed.
        cf.update(ocfVerified=False, ncfVerified=False, reason="not verified: no report totals were checked")
    # The checks make the final call (a profile that contradicts the report blocks cash flow), so the dashboard
    # shows a number only when both the reader and the checks verified it. One decision, used everywhere.
    fcf = (found or {}).get("cashFlow")
    if fcf is None or "netIncomeVerified" not in fcf:
        cf.update(ocfVerified=False, ncfVerified=False, netIncomeVerified=False,
                  reason="the checks are from an older version; re-run them")
        return cf
    for key in ("ocfVerified", "ncfVerified", "netIncomeVerified"):
        cf[key] = bool(cf.get(key, True) and fcf.get(key))
    if found.get("blocked"):
        cf["blocked"] = found["blocked"]
    if not cf["ncfVerified"] or not cf["netIncomeVerified"]:
        cf["reason"] = found.get("blocked") or fcf.get("reason") or cf.get("reason")
    # Cash flow with info missing: only the checks work it out, and never for a report whose totals weren't checked.
    so_far = fcf.get("soFar")
    if so_far and not cf["ncfVerified"] and not found.get("blocked") and not unverified(read) \
            and len(so_far.get("months") or []) == len(read["property"]["months"]):
        cf["soFar"] = so_far
    return cf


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


def neutral_labels(read):
    # An account name that read like an instruction or a link is shown under a plain name, the same one the
    # checks give it.
    odd = {a["account"] for a in read.get("accountSeries", []) + read.get("mapping", []) if a.get("labelSuspect")}
    names = {raw: "Unusual line " + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4] for raw in odd}

    def swap(val):
        if isinstance(val, str):
            for raw, plain in names.items():
                val = val.replace(raw, plain)
            return val
        if isinstance(val, list):
            return [swap(v) for v in val]
        if isinstance(val, dict):
            return {k: swap(v) for k, v in val.items()}
        return val
    return swap(read) if names else read


def property_block(read, found):
    read = neutral_labels(read)
    months = read["property"]["months"]
    accounts = [{"account": a["account"], "bucket": a["bucket"], "values": a["values"]}
                for a in read.get("accountSeries", [])]
    # Repairs keep their type (plumbing, HVAC...) so the repeat pattern can highlight the right rows.
    repairs = {}
    for k, m in enumerate(months):
        for d in m.get("detail", {}).get("repairs", []):
            r = repairs.setdefault(d["account"], {"account": d["account"], "bucket": "repairs",
                                                  "repairType": d["type"], "values": [None] * len(months)})
            r["values"][k] = (r["values"][k] or 0) + d["amount"]
    accounts += list(repairs.values())
    src = read["source"]
    source_line = f"{src['file']}, {src['period']}" + (f", {src['basis']} basis" if src.get("basis") else "")
    findings = []
    for f in found.get("findings", []):
        f = dict(f)
        f.setdefault("source", source_line)
        findings.append(f)
    return {
        "name": read["property"]["name"],
        "months": [{k: v for k, v in m.items() if k != "detail"} for m in months],
        "accounts": accounts,
        "findings": findings,
        "goodNews": found.get("goodNews", []),
        "ratios": found.get("ratios", []),
        "notes": found.get("notes", []),
        "trendSignals": found.get("trendSignals", []),
        # Without this the template shows cash flow as "Needs input" rather than guessing principal or CapEx is zero.
        "cashFlow": cash_flow(read, found),
        "increased": found.get("leaksIncreasedThisMonth", []),
        # Unverified when no report total was checked: the dashboard must never say "tied out" then.
        "quality": {"source": src, "status": read.get("status"), "unverified": unverified(read),
                    "checks": read.get("checks", []), "warnings": read.get("warnings", []),
                    "mapping": read.get("mapping", [])},
    }


def md_table(text, heading):
    """Rows of the first Markdown table under a "## heading", as dicts keyed by its header."""
    part = re.split(r"(?m)^##\s+" + re.escape(heading) + r"\s*$", text, maxsplit=1)
    if len(part) < 2:
        return []
    lines = [l.strip() for l in part[1].split("\n## ")[0].splitlines() if l.strip().startswith("|")]
    if len(lines) < 2:
        return []
    cells = lambda l: [c.strip() for c in l.strip().strip("|").split("|")]  # noqa: E731
    head = cells(lines[0])
    return [dict(zip(head, cells(l))) for l in lines[2:]]


def read_log(path):
    """The Decision & Watch Log as saved (Markdown), or a JSON file with "decisions" and "watch". The saved log is
    what the student has after the review, so the dashboard reads it as is."""
    text = Path(path).read_text(encoding="utf-8")
    if text.lstrip().startswith("{"):
        return strict_json(text, path)
    watch = [{"item": r.get("Item", ""), "property": r.get("Property", ""), "firstSeen": r.get("First seen", ""),
              "months": r.get("Months running", ""), "status": r.get("Status", "")} for r in md_table(text, "Open") if r.get("Item")]
    decisions = [{"what": r.get("Decision", ""), "owner": r.get("Who decided", ""), "date": r.get("Date", "")}
                 for r in md_table(text, "Decisions") if r.get("Decision")]
    return {"watch": watch, "decisions": decisions}


def set_first(props, wanted):
    """The finding the approved briefing chases first, so the dashboard doesn't pick a different one."""
    for item in wanted:
        name, _, fid = item.rpartition(":")
        fid = fid.strip().upper()
        if not name and len(props) > 1:
            sys.exit(f'--first {item}: with more than one property, name it, like "{props[0]["name"]}:{fid}". '
                     "The dashboard was not built.")
        clean = lambda x: re.sub(r"\s+", " ", x).strip().lower()  # noqa: E731
        prop = props[0] if not name else next((p for p in props if clean(p["name"]) == clean(name)), None)
        if prop is None or not any(f.get("id") == fid for f in prop["findings"]):
            sys.exit(f"--first {item}: no finding matches. Use an id from the findings file. The dashboard was not built.")
        prop["chaseFirst"] = fid


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows prints cp1252 by default, which breaks accented names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pair", nargs=2, action="append", metavar=("READ_JSON", "FINDINGS_JSON"), required=True)
    ap.add_argument("--profile")
    ap.add_argument("--log")
    ap.add_argument("--status")
    ap.add_argument("--next-review")
    ap.add_argument("--first", action="append", default=[], metavar="ID",
                    help='the finding the briefing says to chase first: F5, or "Property:F5" with more than one property')
    ap.add_argument("--loans-ok", nargs="+", action="append", default=[], metavar="NAME",
                    help="Same answer as combine_properties.py: separate loans, or the interest together matches the lender's")
    ap.add_argument("--loan-file-ok", nargs="+", action="append", default=[], metavar="NAME",
                    help="The student said each of these properties really paid the amounts in the loan file they share")
    ap.add_argument("--same-numbers-ok", nargs="+", action="append", default=[], metavar="NAME",
                    help="Same answer as combine_properties.py: two properties that really do have the same numbers")
    ap.add_argument("--title")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    profile = load_profile(args.profile)
    props, seen, pairs = [], {}, []
    for read_path, found_path in args.pair:
        read = strict_json(Path(read_path).read_text(encoding="utf-8"), read_path)
        found = strict_json(Path(found_path).read_text(encoding="utf-8"), found_path)
        if not same_report(read, found):
            sys.exit(f"{read_path} and {found_path} don't come from the same report (source "
                     f"{(read.get('source') or {}).get('file')}, {(read.get('source') or {}).get('period')} vs "
                     f"{(found.get('source') or {}).get('file', found.get('property'))}, "
                     f"{(found.get('source') or {}).get('period', found.get('period'))}). "
                     "Rerun the checks on this reader output. The dashboard was not built.")
        if "checksId" not in found:
            sys.exit(f"{found_path} was made by an older version of the checks. Rerun the checks on {read_path}. "
                     "The dashboard was not built.")
        stale = stale_profile(read, found, profile)
        if stale:
            sys.exit(f"{found_path}: {stale}. Rerun the checks with the current profile. The dashboard was not built.")
        # One property, one pair: match on the profile property the checks used (a report renamed to match the
        # profile is still the same property), and on the reader's own name, ignoring case and spacing.
        keys = {re.sub(r"\s+", " ", str(x)).strip().lower() for x in (read["property"]["name"], found.get("profileProperty")) if x}
        dup = next((k for k in keys if k in seen), None)
        if dup:
            sys.exit(f"This property is in the dashboard twice: {read['property']['name']} ({seen[dup]} and {read_path}). "
                     "Give each property one pair. The dashboard was not built.")
        for k in keys:
            seen[k] = read_path
        if read.get("status") == "Needs Review":
            print(f"Warning: {read['property']['name']} didn't tie out. The dashboard will show it on the Data Quality tab.")
        props.append(property_block(read, found))
        pairs.append((read, found))

    questions = portfolio_questions(pairs, args.loans_ok, args.same_numbers_ok, args.loan_file_ok)
    set_first(props, args.first)
    last = max(m["m"] for p in props for m in p["months"])
    first = min(m["m"] for p in props for m in p["months"])
    y, mo = last.split("-")
    any_findings = any(p["findings"] for p in props)
    any_fail = any(c["result"] == "fail" for p in props for c in p["quality"]["checks"])
    any_reader_problem = any(p["quality"]["status"] == "Needs Review" for p in props)
    no_totals_checked = any(p["quality"]["unverified"] for p in props)
    any_cash_unknown = bool(questions) or any(not p["cashFlow"].get("ncfVerified") for p in props)
    status = ("Needs Review" if any_fail or any_reader_problem else "Unverified" if no_totals_checked
              else "Waiting for Data" if any_cash_unknown else "Needs Review" if any_findings else "Ready")
    # --status can only lower certainty, never raise it: a run whose numbers need input can't be labeled Ready or
    # Complete. Complete means the student went through the findings, so it's allowed only when
    # the numbers are proven and findings are all that's left.
    rank = {"Ready": 0, "Complete": 0, "Needs Review": 1, "Waiting for Data": 2, "Unverified": 3}
    findings_only = status == "Needs Review" and not (any_fail or any_reader_problem)
    if args.status and args.status != status:
        allowed = (args.status == "Complete" and (status == "Ready" or findings_only)) or \
            (args.status != "Complete" and rank.get(args.status, -1) > rank.get(status, 99))
        if allowed:
            status = args.status
        else:
            print(f"Warning: --status {args.status} ignored. The evidence says {status}.")
    log = read_log(args.log) if args.log else {}

    if args.title and (len(args.title) > 80 or INSTRUCTION_LIKE.search(args.title)):
        print("Note: that title reads like an instruction or a link, so the dashboard uses its standard title.")
        args.title = None
    data = {
        "meta": {"title": args.title or f"{MON[int(mo) - 1]} {y} Monthly Review",
                 "period": f"{first} to {last}", "generated": datetime.date.today().isoformat(),
                 "status": status, "nextReview": args.next_review},
        "portfolio": {"reserves": profile.get("reserves"), "freedom": profile.get("freedom"),
                      "loanQuestions": questions},
        "properties": props,
        "decisions": log.get("decisions", []),
        "watch": log.get("watch", []),
        "logRead": bool(args.log),
    }
    data = mask_numbers(data)  # titles, decisions and watch text too, not just the properties
    html = TEMPLATE.read_text(encoding="utf-8")
    if "__OYN_DATA__" not in html:
        sys.exit("The dashboard template is missing its data slot. Use the template from the skill folder.")
    # Keep the JSON from closing the script tag early.
    try:
        blob = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    except ValueError:
        sys.exit("The dashboard data has a number that is not a real number (NaN or Infinity). The dashboard was not built.")
    Path(args.out).write_text(html.replace("__OYN_DATA__", blob), encoding="utf-8")
    print(f"Dashboard written: {args.out} ({len(props)} {'property' if len(props) == 1 else 'properties'}, "
          f"{sum(len(p['findings']) for p in props)} findings, status {status})")
    for q in questions:
        print(f"ASK {q}")
    if questions:
        print("NOTE The portfolio's net income and cash flow wait for that answer, so one loan isn't counted twice.")


if __name__ == "__main__":
    main()
