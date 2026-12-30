#!/usr/bin/env python3
"""Save an approved monthly review into the student's history files, and carry open items forward.

Usage:
  python update_history.py --pair NAME-read.json NAME-findings.json [--pair ...] \
      --history monthly-history.md --log decision-watch-log.md [--month YYYY-MM] \
      [--briefing LINK_OR_PATH] [--revise] [--not-final] [--resolve W3 ...] [--write]

Without --write it only prints what it would change, down to the exact lines, so the student can approve it first.
It creates and changes no file until --write.
Every pair is checked before anything is written; if one fails, nothing is saved.
  - Running the same month again with the same numbers and findings changes nothing.
  - The same month with different numbers or findings stops, unless --revise is given (it replaces
    that month's row and notes what it was before).
  - A month older than the newest month already saved for that property only adds its history row;
    the watch log is left alone.
  - A month missing its interest, principal or CapEx stops, unless --not-final is given: what's known is saved,
    the rest says "Needs input", and Notes starts with "Not final". Saving it again with the missing numbers
    finishes the row. Numbers in doubt (totals that don't tie out) are never saved this way.
  - An open item that doesn't show up this month is marked "not seen this month, confirm". It moves to
    Resolved only when the student confirms it with --resolve W#.
  - A resolved item comes back only when the report shows it in a later month than it had before.
  - --resolve W# on its own (no --pair) just moves confirmed items to Resolved.
"""
import argparse
import datetime
import difflib
import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

OPEX = ["repairs", "mgmt", "utilities", "taxes", "insurance", "hoa", "otherOpex"]
HIST_COLS = ["Month", "Property", "Income", "Operating expenses", "NOI", "Net income", "Operating cash flow",
             "CapEx", "Net cash flow", "Source", "Approved", "Briefing", "Check code", "Notes"]
OPEN_COLS = ["ID", "First seen", "Last seen", "Property", "Item", "Pattern", "Months running", "Status",
             "Next step", "Owner", "Due", "Notes", "Months it happened"]
RES_COLS = ["ID", "Resolved on", "Property", "Item", "How it was resolved", "Pattern", "Months it happened"]
NUM_COLS = [("income", "Income"), ("opex", "Operating expenses"), ("noi", "NOI"), ("ni", "Net income"),
            ("ocf", "Operating cash flow"), ("capex", "CapEx"), ("ncf", "Net cash flow")]
NOT_SEEN = "not seen this month, confirm"
STILL, PAST = "still happening", "in the past, confirm it's resolved"
# Statuses this script writes. Anything else (like "approved") was typed by the student and is kept as is.
AUTO_STATUS = ("", STILL, PAST, NOT_SEEN)
NOT_SEEN_NOTE = "Not seen this month, confirm"
BLOCKED_STATUS = ("Unverified", "Needs Review", "Waiting for Data")
MONTH_RE = re.compile(r"\d{4}-\d{2}$")
NEEDS = "Needs input"
NOT_FINAL = "Not final"
# What can't be known without each part.
NEEDS_PART = {"interest": ("ni", "ocf", "ncf"), "principal": ("ocf", "ncf"), "capex": ("capex", "ncf")}
PART_NAMES = {"interest": "mortgage interest", "principal": "mortgage principal", "capex": "CapEx"}
ID_RE = re.compile(r"W(\d+)$")


# One rule for "is this the same report?", kept in the script that adds properties together.
_spec = importlib.util.spec_from_file_location("combine_properties", Path(__file__).resolve().parent / "combine_properties.py")
combine = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(combine)


class Stop(Exception):
    """Something the student has to look at. Nothing is written."""


def money(v):
    # Cents are kept in the file so a later check can tie back to the books exactly.
    return f"(${abs(v):,.2f})" if v < 0 else f"${v:,.2f}"


def parse_money(s):
    s = s.strip()
    digits = re.sub(r"[^0-9.]", "", s)
    try:
        v = float(digits)
    except ValueError:
        return None
    return -v if s.startswith("(") or s.startswith("-") else v


def cell(s):
    # A pipe or line break inside a cell would split the table and lose data on the next run.
    return str(s).replace("|", "/").replace("\n", " ").strip()


def month_numbers(read, month):
    m = next((x for x in read["property"]["months"] if x["m"] == month), None)
    if m is None:
        return None
    z = lambda k: m.get(k) or 0  # noqa: E731
    income = z("rent") + z("otherIncome")
    opex = sum(z(b) for b in OPEX)
    noi = income - opex
    ni = noi - z("interest")
    ocf = ni - z("principal")
    n = {"income": income, "opex": opex, "noi": noi, "ni": ni, "ocf": ocf, "capex": z("capex"), "ncf": ocf - z("capex")}
    return {k: round(v, 2) for k, v in n.items()}


def norm(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().lower()


def stored_name(read, found):
    """The name a property is saved under: the profile's name when the checks matched one, so a report named
    "Maple A" and the profile's "Sample Property" are one property in history and the watch log, in either order."""
    return str(found.get("profileProperty") or read["property"]["name"])


def load_profile(path):
    if not path:
        return {}
    m = re.search(r"```json\s*(\{.*?\})\s*```", Path(path).read_text(encoding="utf-8"), re.S)
    return json.loads(m.group(1)) if m else {}


def checks_id(run_id, prop, portfolio):
    """Same ID the checks compute (keep in step with review_checks and build_dashboard)."""
    facts = {"property": {k: v for k, v in (prop or {}).items() if not str(k).startswith("_")},
             "portfolio": portfolio or {}}
    blob = json.dumps({"run": run_id, **facts}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def stale_profile(read, found, profile):
    """Checks that used the profile must match the current profile, or old facts (an old rental type) reach history."""
    name = found.get("profileProperty")
    if not name:
        return ""
    if not profile:
        return "these checks used the Portfolio Profile, so the save needs it too (--profile) to confirm they match"
    props = [p for p in profile.get("properties", []) if str(p.get("name", "")).strip().lower() == name.strip().lower()]
    prop = props[0] if props else {}
    portfolio = {k: v for k, v in profile.items() if k != "properties"}
    if checks_id((read.get("source") or {}).get("runId"), prop, portfolio if prop else {}) != found.get("checksId"):
        return "the profile changed since these checks ran (or they used another property's facts). Re-run the checks"
    return ""


def prop_keys(read, found):
    return {k for k in (norm(read["property"]["name"]), norm(found.get("profileProperty"))) if k}


def cash_ok(read, found):
    """Both the reader and the checks must have verified cash flow (the checks add the profile cross-check)."""
    fcf = found.get("cashFlow") or {}
    return bool((read.get("cashFlow") or {}).get("ncfVerified") and fcf.get("ncfVerified")
                and fcf.get("netIncomeVerified") and not found.get("blocked"))


def can_save_not_final(read, found):
    """Only what's missing keeps this review from being final. The checks decide that (cashFlow.soFar): it's never
    there when a total didn't tie out or wasn't checked, the profile disagrees, or an amount is in doubt."""
    statuses = {read.get("status"), found.get("readerStatus")} - {None}
    return bool((found.get("cashFlow") or {}).get("soFar") and not found.get("blocked")
                and not cash_ok(read, found) and statuses <= {"Ready", "Waiting for Data"}
                and not any(c.get("result") == "fail" for c in read.get("checks") or []))


def not_final_month(read, found, month, n):
    """This month's numbers with the unknown ones blanked out, and the note that says what's missing."""
    cover = ((read.get("cashFlow") or {}).get("months") or {}).get(month) or {}
    gaps = [p for p in NEEDS_PART if cover.get(p, "missing") == "missing"]
    basis = found["cashFlow"]["soFar"].get("basis")
    unknown = {k for p in gaps for k in NEEDS_PART[p]} | ({"ocf", "ncf"} if basis else set())
    why = ([f"missing {', '.join(PART_NAMES[p] for p in gaps)}"] if gaps else []) \
        + (["Cash or Accrual question not answered"] if basis else [])
    note = f"{NOT_FINAL}: " + (", ".join(why) or "the review is missing numbers in other months") \
        + f". Cash flow without them: {money(n['ncf'])}"
    return {k: None if k in unknown else v for k, v in n.items()}, note


def drop_not_final(notes):
    return "; ".join(x for x in notes.split("; ") if x and not x.startswith(NOT_FINAL + ":"))


def show(v):
    return NEEDS if v is None else money(v)


def period_bounds(found):
    m = re.match(r"(\d{4}-\d{2}) to (\d{4}-\d{2})", str(found.get("period") or (found.get("source") or {}).get("period") or ""))
    return m.groups() if m else None


def pair_mismatch(read, found, month):
    """The reader file and the findings file must be the same approved run, and the month must be inside it."""
    rs, fs = read.get("source") or {}, found.get("source") or {}
    if rs.get("runId") or fs.get("runId"):
        same = rs.get("runId") == fs.get("runId")
    elif rs.get("id") and fs.get("id"):  # older files with no run ID: the source ID is all there is to match
        same = rs["id"] == fs["id"]
    else:
        same = (rs.get("file"), rs.get("period")) == (fs.get("file"), fs.get("period")) if fs else True
    if not same:
        return "These files are from different runs. Re-run the checks on this reader output, then save."
    bounds = period_bounds(found)
    if month and bounds and not bounds[0] <= month <= bounds[1]:
        return f"{month} is outside the period the findings cover ({bounds[0]} to {bounds[1]})."
    return ""


def finding_keys(found):
    return sorted((f["pattern"], f["line"], bool(f.get("stillHappening", True))) for f in found.get("findings", []))


def check_code(numbers, found, not_final=False):
    # A short fingerprint of the month's numbers (in cents) and findings, so a replay can be told from a change.
    blob = json.dumps({"n": {k: None if v is None else round(v * 100) for k, v in numbers.items()},
                       "f": finding_keys(found), **({"notFinal": True} if not_final else {})}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:10]


def source_of(read, month):
    """The review's ID, plus the report's own and this month's amounts, so a later save can tell that another property was
    already saved from the same report."""
    src = read.get("source") or {}
    numbers = (src.get("figures") or {}).get(month)
    return " ".join([src.get("id") or src.get("file") or ""] + ([f"report {src['fileId']}"] if src.get("fileId") else [])
                    + ([f"numbers {numbers}"] if numbers else []))


def saved_from_same(rows, read, keys, month, okay):
    """Another property's saved row that came from this report, or that has this month's same amounts."""
    src = read.get("source") or {}
    numbers = (src.get("figures") or {}).get(month)
    okay = [{norm(n) for n in names} for names in okay or ()]
    for r in rows:
        if norm(r["Property"]) in keys:
            continue
        if src.get("fileId") and f"report {src['fileId']}" in r["Source"]:
            return r, "file"
        if numbers and r["Month"] == month and f"numbers {numbers}" in r["Source"] \
                and not any(norm(r["Property"]) in s and s & keys for s in okay):
            return r, "numbers"
    return None, ""


def happened(f, month):
    """The months a finding points at. That's what tells an old event still inside the 12-month window from a new one."""
    ms = (f.get("cells") or {}).get("months") or f.get("months") or []
    ms = {m for m in ms if MONTH_RE.match(str(m))}
    return ms or ({month} if f.get("stillHappening", True) else set())


def months_in(text):
    return set(re.findall(r"\d{4}-\d{2}(?!-)", text or ""))


def already_settled(row, f, month):
    """Whether this finding only repeats what a resolved item covered. A later month is a new event. Items resolved
    before the months were kept are judged by the day they were resolved."""
    now, before = happened(f, month), months_in(row["Months it happened"])
    if before:
        return not now or max(now) <= max(before)
    if f.get("stillHappening", True):
        return False
    return not now or max(now) < row["Resolved on"][:7]


# ---------- Markdown tables ----------

def split_cells(line):
    inner = line.strip()
    inner = inner[1:] if inner.startswith("|") else inner
    inner = inner[:-1] if inner.endswith("|") and not inner.endswith("\\|") else inner
    return [c.strip() for c in re.split(r"(?<!\\)\|", inner)]


def find_table(text, first_cells):
    """Find the table whose header starts with first_cells. Returns (start, end, header, rows) or None."""
    lines = text.split("\n")
    offs, pos = [], 0
    for line in lines:
        offs.append(pos)
        pos += len(line) + 1
    want = [c.lower() for c in first_cells]
    for i, line in enumerate(lines):
        if not line.startswith("|"):
            continue
        cells = split_cells(line)
        if [c.lower() for c in cells[:len(want)]] != want:
            continue
        j = i + 1
        while j < len(lines) and lines[j].startswith("|"):
            j += 1
        body = lines[i + 1:j]
        if body and re.fullmatch(r"\|?[\s:|-]+\|?", body[0].strip()):
            body = body[1:]
        end = offs[j - 1] + len(lines[j - 1])
        return offs[i], end, cells, [split_cells(b) for b in body]
    return None


def remap(header, rows, cols, notes_col):
    """Put each row's cells under the current column names. Nothing is dropped: a column the current
    template doesn't have goes into the notes column, and cells beyond the header stay at the end of the row."""
    lower = [h.lower() for h in header]
    out, blank = [], 0
    for raw in rows:
        if not any(c for c in raw):
            blank += 1
            continue
        row = {c: "" for c in cols}
        extra_notes = []
        for k, h in enumerate(lower):
            v = raw[k] if k < len(raw) else ""
            match = next((c for c in cols if c.lower() == h), None)
            if match:
                row[match] = v
            elif v:
                extra_notes.append(f"{header[k]}: {v}")
        if extra_notes:
            row[notes_col] = "; ".join(x for x in [row[notes_col]] + extra_notes if x)
        row["_extra"] = raw[len(header):]
        row["_raw"] = "| " + " | ".join(raw) + " |"
        out.append(row)
    return out, blank


def render(cols, rows):
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        lines.append("| " + " | ".join([r.get(c, "") for c in cols] + list(r.get("_extra", []))) + " |")
    return "\n".join(lines)


def replace_table(text, first_cells, cols, rows):
    start, end, _, _ = find_table(text, first_cells)
    return text[:start] + render(cols, rows) + text[end:]


def load_history(text):
    t = find_table(text, ["Month", "Property"])
    if t is None:
        raise Stop("Couldn't find the key-numbers table in the Monthly History file. Use the template.")
    _, _, header, raw = t
    rows, blank = remap(header, raw, HIST_COLS, "Notes")
    bad = [r["_raw"] for r in rows if not MONTH_RE.match(r["Month"]) or not r["Property"]]
    if bad:
        raise Stop("Nothing saved. These Monthly History rows can't be read (each needs a YYYY-MM month and a "
                   "property). Fix them by hand, then run again:\n  " + "\n  ".join(bad))
    return rows, blank


NO_BRIEFING = "No briefing file name or link was saved with this month."
BRIEF_BLANK = re.compile(r"^### \[YYYY-MM\][ \t]*\n+\[briefing or link\][ \t]*(?:\n|\Z)", re.M)
BRIEF_HEAD = re.compile(r"^### (\d{4}-\d{2})[ \t]*$", re.M)


def fill_briefings(text, rows, month, old_names):
    """Keep the Briefings section in step with the table: the saved month gets its own heading with the briefing's file
    name or link under it, newest first, and the template's blank is replaced. What a student pasted there stays."""
    def names(m):
        return list(dict.fromkeys(r["Briefing"] for r in rows if r["Month"] == m and r["Briefing"]))

    at = text.find("\n## Briefings")
    if at < 0:
        return text
    head, part = text[:at + 1], text[at + 1:]
    stop = part.find("\n## ", 1)
    part, tail = (part, "") if stop < 0 else (part[:stop], part[stop:])
    had_blank = BRIEF_BLANK.search(part) is not None
    part = BRIEF_BLANK.sub("", part)
    # A file that still has the blank never got its earlier months listed, so they're all added now.
    for m in sorted({r["Month"] for r in rows} if had_blank else {month}):
        body = "\n\n".join(names(m)) or NO_BRIEFING
        heads = list(BRIEF_HEAD.finditer(part))
        mine = next((h for h in heads if h.group(1) == m), None)
        if mine:
            end = next((h.start() for h in heads if h.start() > mine.start()), len(part))
            lines = {x.strip() for x in part[mine.end():end].splitlines() if x.strip()}
            if lines <= {NO_BRIEFING, "[link]", "[briefing or link]", *old_names, *names(m)}:
                part = part[:mine.end()] + f"\n\n{body}\n\n" + part[end:]
            continue
        spot = next((h.start() for h in heads if h.group(1) < m), len(part))
        part = part[:spot].rstrip("\n") + f"\n\n### {m}\n\n{body}\n\n" + part[spot:]
    return head + part.rstrip("\n") + "\n" + tail


def load_log(text):
    if find_table(text, ["ID", "First seen"]) is None:
        text += "\n\n## Open\n\n" + render(OPEN_COLS, []) + "\n"
    if find_table(text, ["ID", "Resolved on"]) is None:
        text += "\n\n## Resolved\n\n" + render(RES_COLS, []) + "\n"
    _, _, o_head, o_raw = find_table(text, ["ID", "First seen"])
    open_rows, blank1 = remap(o_head, o_raw, OPEN_COLS, "Notes")
    _, _, r_head, r_raw = find_table(text, ["ID", "Resolved on"])
    res_rows, blank2 = remap(r_head, r_raw, RES_COLS, "How it was resolved")
    bad = [r["_raw"] for r in open_rows
           if not ID_RE.match(r["ID"]) or (r["Months running"] and not r["Months running"].isdigit())
           or any(r[c] and not MONTH_RE.match(r[c]) for c in ("First seen", "Last seen"))]
    bad += [r["_raw"] for r in res_rows if not ID_RE.match(r["ID"])]
    if bad:
        raise Stop("Nothing saved. These watch-log rows can't be read (each needs an ID like W3, months as YYYY-MM "
                   "and a whole number for months running). Fix them by hand, then run again:\n  " + "\n  ".join(bad))
    return text, open_rows, res_rows, blank1 + blank2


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


def shows_account_number(text):
    """A full account, card or ID number someone would want kept out of the history files: an SSN, a number of 6 or
    more digits right after acct/account/routing/card/SSN/#, or any run of 12 or more digits. Phone numbers, ZIP codes,
    dollar amounts and last-4 references aren't (a $125,000 reserve and a phone number were refused)."""
    sep = r"[\s\-.]?"
    text = re.sub(r"[*_`~]+", " ", text)  # **Routing:** 123456789 is still a routing number
    if re.search(r"\b\d{3}[-.\s]\d{2}[-.\s]\d{4}\b", text):
        return True
    if re.search(r"\b(acct|accounts?|routing|card|ssn|iban)\b\W{0,4}(no\.?|number|#)?\W{0,3}\d(?:" + sep + r"\d){5,}", text, re.I):
        return True
    if re.search(r"#\s?\d(?:" + sep + r"\d){7,}", text):
        return True
    # Phone numbers (labeled, or starting with +) and dates (2025-01-01) aren't account numbers (recheck 3).
    text = re.sub(r"\b(phone|tel|mobile|cell|whatsapp|fax)\b[^\n]{0,30}", " ", text, flags=re.I)
    text = re.sub(r"\+\d[\d\s().-]{6,}", " ", text)
    text = re.sub(r"\b(19|20)\d\d-\d\d-\d\d\b", " ", text)
    return bool(re.search(r"(?<![\w.,$])\d(?:" + sep + r"\d){11,}(?![\w])", text))


def link_has_account(url):
    """A web link that shows an account number in a value or a file name. Document IDs (long runs of letters and
    digits) and sheet tabs (gid=) aren't."""
    from urllib.parse import unquote, urlparse, parse_qsl
    parts = urlparse(url)
    pieces = [unquote(v) for k, v in parse_qsl(parts.query) + parse_qsl(parts.fragment) if k.lower() not in ("gid", "id", "usp")]
    pieces += [unquote(k) for k, _ in parse_qsl(parts.query)]
    segs = parts.path.split("/")
    # Only a document ID right after /d/ or /folders/ is skipped; a file name that only looks like one is checked.
    google = (parts.hostname or "").lower() in ("docs.google.com", "drive.google.com", "sheets.google.com")
    pieces += [unquote(seg) for k, seg in enumerate(segs) if seg and not (google and k and segs[k - 1] in ("d", "folders")
                                                                          and re.fullmatch(r"[A-Za-z0-9_-]{16,}", seg))]
    return any(shows_account_number(x) for x in pieces) or shows_account_number(unquote(parts.query))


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

# ---------- Main ----------

def plan(args, today):
    pairs = []
    for r, f in args.pair or []:
        try:
            pairs.append((mask_numbers(json.loads(Path(r).read_text(encoding="utf-8"))), mask_numbers(json.loads(Path(f).read_text(encoding="utf-8")))))
        except (OSError, ValueError) as e:
            raise Stop(f"Nothing saved. Couldn't read {r} / {f}: {e}")
    if args.month and not MONTH_RE.match(args.month):
        raise Stop(f"Nothing saved. --month must look like 2026-01, not {args.month}.")
    resolve_ids = [x.strip().upper() for v in (args.resolve or []) for x in v.split(",") if x.strip()]
    # The files must be one set. Mixing a Save 2 log with a Save 1 history would merge two points in time.
    numbers = (save_number(args.texts[args.history]) if args.history else None, save_number(args.texts[args.log]))
    if args.history and numbers[0] != numbers[1]:
        raise Stop(f"Nothing saved. These files come from different saves (Monthly History is Save {numbers[0]}, the "
                   f"Decision & Watch Log is Save {numbers[1]}). Use the newest set where all three files have the same "
                   "save number, then run again.")
    # Two chats that both started from Save 1 each make a Save 2. The set ID tells them apart.
    ids = (set_id(args.texts[args.history]), set_id(args.texts[args.log]))
    if ids[0] != ids[1]:
        raise Stop(f"Nothing saved. These files have the same save number but come from different saves (set "
                   f"{ids[0] or 'none'} and set {ids[1] or 'none'}): probably two chats saved from the same set. "
                   "Find the Monthly History and Decision & Watch Log with the same set ID, show the student both "
                   "versions if there are two, and use the one they pick.")
    # The profile carries the same set ID from its first stamped save on. A profile with no set
    # ID belongs only with a first save: later, it's an older copy missing the student's changes.
    prof_id = set_id(Path(args.profile).read_text(encoding="utf-8")) if getattr(args, "profile", None) else ""
    if getattr(args, "profile", None) and ids[0] and not prof_id:
        raise Stop(f"Nothing saved. This Portfolio Profile has no set ID, so it's older than the Monthly History and "
                   f"Decision & Watch Log (set {ids[0]}). Use the Portfolio Profile saved with them, named with the "
                   "same save number.")
    # A stamped profile with blank history files would start a second Save 1 that looks complete.
    # Blank history goes only with a blank profile: a new portfolio.
    if prof_id and not (ids[0] or ids[1]):
        raise Stop(f"Nothing saved. The Portfolio Profile is from an earlier save (set {prof_id}), but the Monthly "
                   "History and Decision & Watch Log are blank. Find the two files saved with it, named with the same "
                   "save number, and use all three together.")
    if prof_id and ids[0] and prof_id != ids[0]:
        raise Stop(f"Nothing saved. The Portfolio Profile comes from a different save (set {prof_id}) than the "
                   f"Monthly History and Decision & Watch Log (set {ids[0]}). Use the three files with the same set "
                   "ID; show the student both versions if there are two, and use the one they pick.")
    if not pairs and not resolve_ids:
        raise Stop("Nothing to do: give at least one --pair, or --resolve W#.")
    if args.briefing:
        # The saved link has to open the briefing later, so it's never masked. A web link stays as it is; a file name
        # that shows an account number is renamed first.
        if not re.match(r"https?://", args.briefing.strip(), re.I) and mask_text(args.briefing) != args.briefing:
            raise Stop("Nothing saved. The briefing's file name looks like it has an account number in it. Rename the "
                       "briefing without the number (for example \"2025-12 Monthly Briefing\"), then save with the new name.")
        # A web link is saved as given, so one carrying an account number is refused, never masked.
        if re.match(r"https?://", args.briefing.strip(), re.I) and link_has_account(args.briefing.strip()):
            raise Stop("Nothing saved. The briefing's link looks like it has an account number in it. Rename the briefing "
                       "without the number and share a fresh link (or give its file name), then save again.")
    # The profile is saved as given, so an account number in its notes would be kept in every later save.
    if getattr(args, "profile", None) and Path(args.profile).exists():
        prof_text = SETID_RE.sub("", Path(args.profile).read_text(encoding="utf-8"))  # the set ID is ours, not an account number
        if shows_account_number(prof_text):
            raise Stop("Nothing saved. The Portfolio Profile looks like it has an account number or ID number in it. Ask the "
                       "student to remove it (keep only the last 4 digits, if any), then save with the cleaned profile.")
    if args.briefing and ("|" in args.briefing or "\n" in args.briefing):
        raise Stop("Nothing saved. The --briefing link can't contain | or a line break.")
    profile = load_profile(getattr(args, "profile", None))
    month = args.month or (max(p[0]["property"]["months"][-1]["m"] for p in pairs) if pairs else None)

    # ----- Check every pair before anything is written -----
    blocked, seen_keys = [], {}
    for read, found in pairs:
        # One property once per save, whatever the capitalization, and a report matched to a profile property
        # under another name is still that property.
        for k in prop_keys(read, found):
            if k in seen_keys and seen_keys[k] is not read:
                blocked.append(f"{read['property']['name']} is listed more than once (or is the same profile property "
                               "as another pair). Give each property once per save.")
            seen_keys[k] = read
    twice = combine.same_report_problem([([read["property"]["name"], stored_name(read, found)], read.get("source") or {})
                                         for read, found in pairs], getattr(args, "same_numbers_ok", None))
    if twice:
        blocked.append(twice)
    for read, found in pairs:
        name = read["property"]["name"]
        if "checksId" not in found:
            blocked.append(f"{name}: the findings were made by an older version of the checks. Re-run the checks on "
                           "this reader output, then save.")
            continue
        partial = can_save_not_final(read, found)
        not_final = partial and getattr(args, "not_final", False)
        offer = (" Or, on the student's yes, save it as not final with --not-final and add the missing numbers later."
                 if partial else "")
        if not_final:
            pass  # only what's missing is missing: saved below with "Needs input" and a Not final note
        elif read.get("status") in BLOCKED_STATUS:
            blocked.append(f"{name}: the report reader marked this review {read['status']}. Fix that before saving.{offer}")
        elif found.get("readerStatus") in BLOCKED_STATUS:
            blocked.append(f"{name}: the findings were made from a review marked {found['readerStatus']}, so they "
                           "can't be saved as a complete month. Fix that and re-run the checks.")
        stale = stale_profile(read, found, profile)
        if stale:
            blocked.append(f"{name}: {stale}.")
        why = pair_mismatch(read, found, month)
        if why:
            blocked.append(f"{name}: {why}")
        if not any(m["m"] == month for m in read["property"]["months"]):
            blocked.append(f"{name}: the report has no {month} column. Check the month or the report.")
        # History is the record a student trusts later: a month with no principal or CapEx would otherwise
        # be saved with made-up cash flow.
        missing = (read.get("cashFlow") or {}).get("missing")
        if missing is None:
            blocked.append(f"{name}: this review was made before the cash flow check. Re-run it.")
            continue
        # Cash flow eligibility is the reader's call (basis, totals tied out, principal and CapEx present). History
        # never re-does that arithmetic, so an accrual or unverified report can't put cash flow in the record.
        if not_final:
            continue
        basis = (read.get("source") or {}).get("basis")
        if basis not in (None, "cash") and (read.get("source") or {}).get("billsOrInvoices") != "no":
            blocked.append(f"{name}: this is a {basis}-basis report, and history saves cash flow. Ask whether the student "
                           "enters bills or invoices. If not, re-run the review with --bills no. If so, ask for a "
                           "cash-basis export.")
        elif "netIncomeVerified" not in (found.get("cashFlow") or {}):
            blocked.append(f"{name}: the findings were made by an older version of the checks. Re-run the checks on "
                           "this reader output, then save.")
            continue
        elif not cash_ok(read, found):
            why = found.get("blocked") or (found.get("cashFlow") or {}).get("reason") or (read.get("cashFlow") or {}).get("reason")
            blocked.append(f"{name}: the reader didn't verify cash flow for this review"
                           + (f" ({why})" if why else "") + ". Cash flow can't be saved until it does: fix what's "
                           "missing and re-run the review.")
            continue
        gaps = [b for b, months in (("mortgage interest", missing.get("interest", [])),
                                    ("mortgage principal", missing.get("principal", [])),
                                    ("CapEx", missing.get("capex", []))) if month in months]
        if gaps:
            blocked.append(f"{name}: {month} is missing {' and '.join(gaps)}. Cash flow needs input first: ask for "
                           "the mortgage statement and CapEx, or confirm there are none, then re-run the review.")
    if blocked:
        raise Stop("Nothing saved. Fix these first:\n  " + "\n  ".join(blocked))

    changes = []
    log_text, open_rows, res_rows, blank = load_log(args.texts[args.log])
    if blank:
        changes.append(f"Watch log: {blank} empty row(s) removed.")

    # ----- Monthly History -----
    hist_text = None
    watch_pairs = []
    if pairs:
        if not args.history:
            raise Stop("Nothing saved. --history is needed when saving a month.")
        hist_text = args.texts[args.history]
        hist_rows, hblank = load_history(hist_text)
        if hblank:
            changes.append(f"History: {hblank} empty row(s) removed.")
        conflicts, replay_present = [], []
        old_names = {r["Briefing"] for r in hist_rows if r["Month"] == month and r["Briefing"]}
        old_table = render(HIST_COLS, hist_rows)
        for read, found in pairs:
            prop = stored_name(read, found)
            n, not_final, gap_note = month_numbers(read, month), not cash_ok(read, found), ""
            if not_final:
                n, gap_note = not_final_month(read, found, month, n)
            code = check_code(n, found, not_final)
            keys = prop_keys(read, found)
            same = [r for r in hist_rows if r["Month"] == month and norm(r["Property"]) in keys]
            other, how = saved_from_same(hist_rows, read, keys, month, getattr(args, "same_numbers_ok", None))
            if other:
                conflicts.append(
                    f"{prop}: this report was already saved as {other['Property']} ({other['Month']}). One report can't be two "
                    f"properties. Ask which one it's for. If {other['Property']} was the mistake, save its own report over it "
                    "first with --revise." if how == "file" else
                    f"{prop}: every amount for {month} is the same as {other['Property']}'s saved month. Ask: \"Is this one report "
                    "downloaded twice, or do both properties really have the same numbers?\" If they really match, run again with "
                    f"--same-numbers-ok \"{prop}\" \"{other['Property']}\".")
                continue
            if same and any(r["Property"] != prop for r in same):
                conflicts.append(f"{prop}: {month} is already saved as \"{same[0]['Property']}\", the same property "
                                 "under another name. Use one name for it, then run again.")
                continue
            # A name saved by an older kit, not in the profile, in any month may be this property under an alias.
            # Never merge it silently, and never carry history into a later month past it, or its watch items
            # come back twice.
            known = {norm(p.get("name")) for p in (profile or {}).get("properties", [])}
            strays = sorted({r["Property"] for r in hist_rows if known
                             and norm(r["Property"]) not in known and norm(r["Property"]) not in keys})
            if strays and found.get("profileProperty"):
                conflicts.append(f"{prop}: history has months saved for \"{strays[0]}\", which isn't in the Portfolio "
                                 f"Profile. Ask the student whether that's the same property. If yes, run once with "
                                 f"--rename-property \"{strays[0]}\" \"{prop}\" --profile PROFILE --write to move its rows and watch "
                                 "items under one name, then save again. If no, add it to the profile.")
                continue
            newest = max([r["Month"] for r in hist_rows if norm(r["Property"]) in keys], default="")
            backfill = bool(newest) and month < newest
            # The watch log takes findings only when they were analysed through this month. Findings from a
            # longer period would put later events (a December rent jump) into an earlier month.
            bounds = period_bounds(found)
            analysed_to = bounds[1] if bounds else month
            if len(same) > 1:
                conflicts.append(f"{prop} has {len(same)} rows for {month}. Keep one by hand, then run again:\n    "
                                 + "\n    ".join(r["_raw"] for r in same))
                continue
            new_row = {"Month": month, "Property": prop, "Source": cell(source_of(read, month)), "Approved": today,
                       "Briefing": cell(args.briefing or ""), "Check code": code, "Notes": gap_note, "_extra": []}
            new_row.update({col: show(n[k]) for k, col in NUM_COLS})
            if same:
                old = same[0]
                was_not_final = any(x.startswith(NOT_FINAL + ":") for x in old["Notes"].split("; "))
                if not_final and not was_not_final:
                    conflicts.append(f"{prop}: {month} is already saved as final, and this review is missing numbers. "
                                     "Keep the saved month, or run the review again with everything it had.")
                    continue
                if old["Check code"]:
                    identical = old["Check code"] == code
                else:  # rows saved before check codes: compare whole dollars, since those were rounded
                    identical = all(parse_money(old[col]) is not None and n[k] is not None and round(parse_money(old[col])) == round(n[k])
                                    for k, col in NUM_COLS)
                new_brief = bool(args.briefing) and args.briefing != old["Briefing"]
                if identical and not (new_brief and old["Briefing"]):
                    if new_brief:
                        old["Briefing"] = cell(args.briefing)
                        changes.append(f"History: {month} for {prop} is already recorded. Added the briefing link.")
                    else:
                        changes.append(f"History: {month} for {prop} is already recorded. Not changed.")
                    # An exact replay leaves the watch log alone too, but its findings still say what's happening
                    # this month, so --resolve can't close something still going on.
                    replay_present.append((read, found))
                    continue
                # Filling in what was missing isn't a correction, as long as no number already saved changes.
                filled = [col for k, col in NUM_COLS if old[col] == NEEDS and new_row[col] != NEEDS]
                kept = all(old[col] in (NEEDS, new_row[col]) for k, col in NUM_COLS)
                if was_not_final and not identical and kept and (filled or not not_final):
                    done = f"Numbers added {today}" + (f": {', '.join(filled)}" if filled else "") \
                        + ("" if not_final else f"; Final since {today}")
                    new_row["Notes"] = "; ".join(x for x in [gap_note, drop_not_final(old["Notes"]), done] if x)
                    if not args.briefing:
                        new_row["Briefing"] = old["Briefing"]
                    new_row["_extra"] = old["_extra"]
                    hist_rows[hist_rows.index(old)] = new_row
                    changes.append(f"History: {month} for {prop} is " + ("still not final" if not_final else "now final")
                                   + f" (net income {new_row['Net income']}, net cash flow {new_row['Net cash flow']}). "
                                   + (gap_note + "." if not_final else "The missing numbers are in."))
                    if backfill:
                        changes.append(f"Older month: watch log not changed. ({prop}: {month} is before {newest}.)")
                    elif analysed_to == month:
                        watch_pairs.append((read, found))
                    continue
                if not args.revise:
                    what = "a different briefing link" if identical else "different numbers or findings"
                    conflicts.append(f"{prop}: {month} is already saved with {what}. If this is a correction, "
                                     "run again with --revise.")
                    continue
                before = ", ".join(f"{col} {old[col]}" for k, col in NUM_COLS if old[col] != new_row[col])
                if not before:
                    before = "briefing " + (old["Briefing"] or "none") if identical else "different findings"
                note = f"Revised {today}; before: {before}" \
                    + (f"; old check code {old['Check code']}" if old["Check code"] else "")
                new_row["Notes"] = "; ".join(x for x in [gap_note, drop_not_final(old["Notes"]), note] if x)
                if not args.briefing:
                    new_row["Briefing"] = old["Briefing"]
                new_row["_extra"] = old["_extra"]
                hist_rows[hist_rows.index(old)] = new_row
                changes.append(f"History: revise {month} for {prop} (net income {new_row['Net income']}, "
                               f"net cash flow {new_row['Net cash flow']}). The old values are kept in Notes.")
            else:
                hist_rows.append(new_row)
                changes.append(f"History: add {month} for {prop}{', not final' if not_final else ''} (net income "
                               f"{new_row['Net income']}, net cash flow {new_row['Net cash flow']})."
                               + (f" {gap_note}." if not_final else ""))
            if backfill:
                changes.append(f"Older month: watch log not changed. ({prop}: {month} is before {newest}.)")
            elif analysed_to != month:
                changes.append(f"Watch log not changed: these findings run through {analysed_to}, not {month}. "
                               f"Numbers for {month} only. To update the watch log for {month}, review a report "
                               f"that ends in {month}.")
            else:
                watch_pairs.append((read, found))
        if conflicts:
            raise Stop("Nothing saved.\n  " + "\n  ".join(conflicts))
        hist_rows.sort(key=lambda r: (r["Month"], r["Property"]))  # a backfilled month lands in its place
        hist_text = replace_table(hist_text, ["Month", "Property"], HIST_COLS, hist_rows)
        if render(HIST_COLS, hist_rows) != old_table:
            hist_text = fill_briefings(hist_text, hist_rows, month, old_names)

    # ----- Decision & Watch Log -----
    # IDs come from both tables so a resolved item's ID is never handed out again.
    next_id = 1 + max([int(ID_RE.match(r["ID"]).group(1)) for r in open_rows + res_rows] + [0])
    seen_ids = set()
    still_ids = set()  # still happening in this review, so they can't be resolved. A past event the student fixed can.
    for read, found in watch_pairs:
        prop = stored_name(read, found)
        keys = set()
        for f in found.get("findings", []):
            item = cell(f["line"])  # stored items went through cell(), so compare the same form
            keys.add((f["pattern"], item))
            still = f.get("stillHappening", True)
            status = STILL if still else PAST
            row = next((r for r in open_rows
                        if (r["Property"], r["Pattern"], r["Item"]) == (prop, f["pattern"], item)), None)
            if row is None:  # rows from an older template may have no pattern recorded
                row = next((r for r in open_rows
                            if (r["Property"], r["Item"]) == (prop, item) and not r["Pattern"]), None)
                if row:
                    row["Pattern"] = f["pattern"]
            if row:
                seen_ids.add(row["ID"])
                if still:
                    still_ids.add(row["ID"])
                if row["Last seen"] and month < row["Last seen"]:
                    continue  # the log already has newer evidence for this item
                before = dict(row)
                row["Months it happened"] = ", ".join(sorted(months_in(row["Months it happened"]) | happened(f, month)))
                # Counters only move forward in time, so a replayed or revised month can't inflate them.
                if month > row["Last seen"]:
                    row["Last seen"] = month
                    if still:
                        row["Months running"] = str(int(row["Months running"] or 0) + 1)
                if row["Status"] in AUTO_STATUS:
                    row["Status"] = status
                if row["Notes"].startswith(NOT_SEEN_NOTE):
                    row["Notes"] = row["Notes"].split("; ", 1)[1] if "; " in row["Notes"] else ""
                if row != before:
                    mr = row["Months running"] or "1"
                    changes.append(f"Watch log: {row['ID']} {f['line']} ({prop}) carried forward, {mr} "
                                   f"{'month' if mr == '1' else 'months'} running, {status}.")
                continue
            was = [r for r in res_rows if (r["Property"], r["Item"]) == (prop, item) and r["Pattern"] in ("", f["pattern"])]
            # A 12-month report keeps showing an old event for months after it was resolved. That isn't a new one.
            settled = next((r for r in reversed(was) if already_settled(r, f, month)), None)
            if settled:
                changes.append(f"Watch log: {settled['ID']} {f['line']} ({prop}) stays resolved. The report still shows the same "
                               "past event, nothing newer.")
                continue
            prior = [r["ID"] for r in was]
            note = f"recurs {prior[-1]}" if prior else ""
            open_rows.append({"ID": f"W{next_id}", "First seen": month, "Last seen": month, "Property": prop,
                              "Item": item, "Pattern": f["pattern"], "Months running": "1",
                              "Status": status, "Next step": cell(f.get("ask", "")), "Owner": "me", "Due": "",
                              "Notes": note, "Months it happened": ", ".join(sorted(happened(f, month))), "_extra": []})
            seen_ids.add(f"W{next_id}")
            if still:
                still_ids.add(f"W{next_id}")
            changes.append(f"Watch log: new W{next_id} {f['line']} ({prop}), {status}"
                           + (f", {note} (it was resolved before)." if note else "."))
            next_id += 1
        if not cash_ok(read, found):
            continue  # an item may be absent only because its numbers are missing, so nothing is marked "not seen"
        for r in open_rows:
            if r["Property"] != prop or (r["Pattern"], r["Item"]) in keys or r["ID"] in seen_ids:
                continue
            if r["Last seen"] and r["Last seen"] > month:
                continue
            if r["Status"] in AUTO_STATUS and r["Status"] != NOT_SEEN:
                r["Status"] = NOT_SEEN
            elif r["Status"] not in AUTO_STATUS and not r["Notes"].startswith(NOT_SEEN_NOTE):
                r["Notes"] = "; ".join(x for x in [NOT_SEEN_NOTE + f" ({month})", r["Notes"]] if x)
            else:
                continue
            changes.append(f"Watch log: {r['ID']} {r['Item']} ({prop}) didn't show up in {month}. Marked "
                               f"'{NOT_SEEN}'. Once you've confirmed it's fixed, save with --resolve {r['ID']}.")

    # ----- Confirmed resolutions (only on the student's word) -----
    if pairs and hist_text is not None:
        for read, found in replay_present:
            prop = stored_name(read, found)
            present = {(f["pattern"], cell(f["line"])) for f in found.get("findings", []) if f.get("stillHappening", True)}
            for r in open_rows:
                if r["Property"] == prop and ((r["Pattern"], r["Item"]) in present
                                              or (not r["Pattern"] and any(i == r["Item"] for _, i in present))):
                    still_ids.add(r["ID"])
    for rid in resolve_ids:
        row = next((r for r in open_rows if r["ID"] == rid), None)
        if row is None:
            raise Stop(f"Nothing saved. {rid} isn't in the Open table of the watch log.")
        if rid in still_ids:
            raise Stop(f"Nothing saved. {rid} {row['Item']} still shows up in the {month} review, so it can't be "
                       "resolved yet.")
        open_rows.remove(row)
        how = "; ".join(x for x in [f"Confirmed fixed by you on {today}.", row["Notes"]] if x)
        res_rows.append({"ID": rid, "Resolved on": today, "Property": row["Property"], "Item": row["Item"],
                         "How it was resolved": how, "Pattern": row["Pattern"],
                         "Months it happened": row["Months it happened"], "_extra": row["_extra"]})
        changes.append(f"Watch log: {rid} {row['Item']} ({row['Property']}) moved to Resolved.")

    log_text = replace_table(log_text, ["ID", "First seen"], OPEN_COLS, open_rows)
    log_text = replace_table(log_text, ["ID", "Resolved on"], RES_COLS, res_rows)
    return hist_text, log_text, changes


SAVE_RE = re.compile(r"^Save number: (\d+)\s*$", re.M)


SETID_RE = re.compile(r"^Set ID: ([0-9a-f]+)\s*$", re.M)


def set_id(text):
    m = SETID_RE.search(text or "")
    return m.group(1) if m else ""


def stamp(text, number, new_id):
    """Save number and set ID go together under the title of each file."""
    text = set_save_number(text, number)
    line = f"Set ID: {new_id}"
    if SETID_RE.search(text):
        return SETID_RE.sub(line, text, count=1)
    return SAVE_RE.sub(lambda m: m.group(0) + "\n" + line, text, count=1)


def rename_property(hist_text, log_text, old, new):
    """One-time move of a property's rows and watch items from an old name to the profile's name."""
    rows, _ = load_history(hist_text)
    hit = 0
    for r in rows:
        if norm(r["Property"]) == norm(old):
            r["Property"], hit = new, hit + 1
    clash = {(r["Month"]) for r in rows if r["Property"] == new}
    if len(clash) < len([r for r in rows if r["Property"] == new]):
        raise Stop(f"Nothing saved. \"{old}\" and \"{new}\" both have a row for the same month. Keep one by hand "
                   "with the student, then run again.")
    hist_text = replace_table(hist_text, ["Month", "Property"], HIST_COLS, rows)
    log_text, open_rows, res_rows, _ = load_log(log_text)
    for r in open_rows + res_rows:
        if norm(r["Property"]) == norm(old):
            r["Property"], hit = new, hit + 1
    log_text = replace_table(log_text, ["ID", "First seen"], OPEN_COLS, open_rows)
    log_text = replace_table(log_text, ["ID", "Resolved on"], RES_COLS, res_rows)
    if not hit:
        raise Stop(f"Nothing saved. There's nothing saved under \"{old}\".")
    return hist_text, log_text, hit


def save_number(text):
    m = SAVE_RE.search(text or "")
    return int(m.group(1)) if m else 0


def set_save_number(text, number):
    line = f"Save number: {number}"
    if SAVE_RE.search(text):
        return SAVE_RE.sub(line, text, count=1)
    if not text.lstrip().startswith("#"):
        # No title line (a profile that's just its JSON block): the stamp goes above it, never inside the block.
        return f"{line}\n\n{text}"
    head, sep, rest = text.partition("\n")
    return f"{head}\n\n{line}\n{sep if not rest.startswith(chr(10)) else ''}{rest}"


def exact_changes(title, old, new):
    """The lines a save adds (+) and takes out (-), read from the same text the save writes."""
    lines = [x for x in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)][2:]
    return [f"{title}:"] + ["  " + x[0] + " " + x[1:] for x in lines if x[:1] in "+-" and x[1:].strip()]


def write_all(items):
    # Write temp copies first, then swap them in. If a swap fails, put back the files already swapped so the set
    # is never half old and half new.
    tmps, originals, done = [], {}, []
    try:
        for path, text in items:
            originals[path] = path.read_text(encoding="utf-8") if path.exists() else None
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmps.append((tmp, path))
        for tmp, path in tmps:
            os.replace(tmp, path)
            done.append(path)
    except Exception:
        for path in done:
            if originals[path] is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(originals[path], encoding="utf-8")
        for tmp, _ in tmps:
            tmp.unlink(missing_ok=True)
        raise


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows prints cp1252 by default, which breaks accented names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pair", nargs=2, action="append", metavar=("READ_JSON", "FINDINGS_JSON"))
    ap.add_argument("--history", required=True)
    ap.add_argument("--profile", help="The current Portfolio Profile, when the checks used one")
    ap.add_argument("--log", required=True)
    ap.add_argument("--month")
    ap.add_argument("--briefing", help="Link or path to the approved Monthly Briefing, saved in the same row")
    ap.add_argument("--revise", action="store_true", help="Replace a month already saved (a correction)")
    ap.add_argument("--not-final", action="store_true",
                    help="On the student's yes: save a month whose interest, principal or CapEx is still missing")
    ap.add_argument("--same-numbers-ok", nargs="+", action="append", default=[], metavar="NAME",
                    help="The student said these are two properties whose reports really do show the same numbers")
    ap.add_argument("--resolve", action="append", metavar="W#", help="Move a confirmed-fixed item to Resolved")
    ap.add_argument("--rename-property", nargs=2, metavar=("OLD", "NEW"),
                    help="Once, on the student's yes: move rows and watch items saved under OLD to the profile's NEW")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    today = datetime.date.today().isoformat()
    # First save: no history yet. Start each file from the skill's own blank template, so the first save works as
    # written (the documented first save crashed on missing files).
    # They're read into memory here and created only by an approved save, so a preview or a refused save leaves nothing.
    started, args.texts = [], {}
    for path, name in ((args.history, "monthly-history.md"), (args.log, "decision-watch-log.md")):
        source = Path(path)
        if not source.exists():
            source = Path(__file__).resolve().parent.parent / "templates" / name
            if not source.exists():
                sys.exit(f"Nothing saved. {path} doesn't exist, and the blank template {name} isn't in the skill.")
            started.append(path)
        args.texts[path] = source.read_text(encoding="utf-8")
    old_log, old_hist = args.texts[args.log], args.texts[args.history]
    if started:
        print("First save: starting " + " and ".join(started) + " from the blank templates.")
    try:
        if args.rename_property:
            if args.pair or args.resolve:
                raise Stop("Nothing saved. Rename first, on its own, then save the month.")
            if save_number(old_hist) != save_number(old_log) or set_id(old_hist) != set_id(old_log):
                raise Stop("Nothing saved. These files come from different saves. Use one matching set first.")
            if not args.profile:
                raise Stop("Nothing saved. Give the Portfolio Profile too (--profile).")
            prof_text = Path(args.profile).read_text(encoding="utf-8")
            if set_id(old_hist) and set_id(prof_text) != set_id(old_hist):
                raise Stop("Nothing saved. The Portfolio Profile comes from a different save than the Monthly History. "
                           "Use the three files with the same set ID.")
            # A rename only moves rows from a name the profile doesn't have onto one it does: it never merges two
            # real properties.
            names = {norm(x.get("name")) for x in load_profile(args.profile).get("properties", [])}
            old_name, new_name = args.rename_property
            if norm(old_name) in names:
                raise Stop(f"Nothing saved. \"{old_name}\" is a property in the Portfolio Profile, so its months aren't "
                           "a stray name. Only a name the profile doesn't have can be moved.")
            if norm(new_name) not in names:
                raise Stop(f"Nothing saved. \"{new_name}\" isn't in the Portfolio Profile. Move rows only onto a "
                           "property the profile lists, spelled as it is there.")
            hist, log, hit = rename_property(old_hist, old_log, *args.rename_property)
            changes = [f"Moved {hit} row(s) and item(s) from \"{args.rename_property[0]}\" to "
                       f"\"{args.rename_property[1]}\"."]
        else:
            hist, log, changes = plan(args, today)
    except Stop as e:
        sys.exit(str(e))
    if hist is None:  # a resolution-only save still moves the whole set to the new save number
        hist = old_hist
    changed = log != old_log or hist != old_hist
    # The Portfolio Profile carries the set ID too, so a save that leaves it out would strand it on an older set
    # and the next save would stop with no way through.
    if args.write and changed and not args.profile:
        sys.exit("Nothing saved. Give the Portfolio Profile too (--profile), so all three files move to the same save "
                 "number and set ID.")
    if changed:
        # One save number for the whole set, higher on every save, so a fresh chat picks the newest set even when
        # it was a correction to an older month.
        number = 1 + max(save_number(old_log), save_number(old_hist or ""))
        # Worked out from what's being saved, so the preview and the save show the same set ID.
        new_id = hashlib.sha256(json.dumps([number, old_hist, old_log, hist, log]).encode("utf-8")).hexdigest()[:8]
        log = stamp(log, number, new_id)
        hist = stamp(hist, number, new_id)
        old_prof = Path(args.profile).read_text(encoding="utf-8") if args.profile else None
        if old_prof is not None and shows_account_number(SETID_RE.sub("", old_prof)):
            sys.exit("Nothing saved. The Portfolio Profile looks like it has an account number or ID number in it. Ask the "
                     "student to remove it (keep only the last 4 digits, if any), then save with the cleaned profile.")
        prof = stamp(old_prof, number, new_id) if old_prof is not None else None
        # The stamped profile must still read back, or the next review couldn't load it.
        for before, after in ((old_prof, prof),):
            if before is not None:
                m0 = re.search(r"```json\s*(\{.*?\})\s*```", before, re.S)
                m1 = re.search(r"```json\s*(\{.*?\})\s*```", after, re.S)
                if m0 and not (m1 and json.loads(m1.group(1)) == json.loads(m0.group(1))):
                    sys.exit("Nothing saved. Stamping the Portfolio Profile would break its JSON block. Put a title "
                             "line (# Portfolio Profile) above the block and run again.")
        changes.append(f"Save number {number}. Set ID {new_id}. Name all three files with the save number, like \"Save {number} Monthly History\", "
                       f"\"Save {number} Decision & Watch Log\" and \"Save {number} Portfolio Profile\".")
    print("Saving these changes:" if args.write else "Here's what I'll save once you say yes:")
    for c in changes:
        print("  " + c)
    if changed:
        print("Exact entries (+ is added, - is replaced or taken out)"
              + (":" if args.write else ". Copy every line below into your message, in a code block, before you ask for the yes:"))
        for title, old, new in (("Monthly History", old_hist, hist), ("Decision & Watch Log", old_log, log),
                                ("Portfolio Profile", old_prof, prof)):
            if new is not None:
                for line in exact_changes(title, old, new):
                    print("  " + line)
    if args.write and changed:
        try:
            write_all([(Path(args.log), log), (Path(args.history), hist)]
                      + ([(Path(args.profile), prof)] if prof is not None else []))
        except OSError as e:
            sys.exit(f"Nothing was changed: saving failed ({e}). Your earlier files are as they were.")
        print("Saved.")


if __name__ == "__main__":
    main()
