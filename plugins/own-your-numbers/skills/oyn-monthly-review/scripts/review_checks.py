#!/usr/bin/env python3
"""Run the monthly review checks on a property's numbers: the four patterns, the ratios, the three tests,
leak detection, and the trend signals.

Usage:
  python review_checks.py READ_PL_RESULT.json [--profile portfolio-profile.md] [--property NAME] [--out findings.json]

Refuses a reader result with status Needs Review. Status here is Needs Review (findings to look at) or Ready
(nothing flagged); "Complete" is only set once the student approves and the review is saved.

Input is the JSON written by read_pl.py. The profile is the student's Portfolio Profile (markdown with a json
block); it supplies what they underwrote, the management agreement, escrow, and the expected-items list.
The script only reports what happened. It never recommends what to do with a property.
"""
import argparse
import hashlib
import json
import re
import statistics
import sys
from pathlib import Path

OPEX = ["repairs", "mgmt", "utilities", "taxes", "insurance", "hoa", "otherOpex"]
LINE_NAMES = {"rent": "Rent", "otherIncome": "Other income", "repairs": "Repairs and maintenance",
              "mgmt": "Management", "utilities": "Utilities", "taxes": "Property taxes", "insurance": "Insurance",
              "hoa": "HOA", "otherOpex": "Other operating expenses", "interest": "Mortgage interest",
              "principal": "Mortgage principal", "capex": "CapEx"}
# Benchmarks by rental type, from 02-benchmarks.md. Each property is judged by its own type, because a
# short-term rental runs far over the long-term 50% rule and that's normal, not a leak.
# (low, high, older-home ceiling). Only the total operating expense ratio raises a flag for STR and MTR,
# since their vendor-sourced ranges are rough.
BENCH = {
    "LTR": {"repairs": (0.05, 0.10, 0.15), "mgmt": (0.08, 0.10, None), "opex": (0.35, 0.50, None)},
    "STR": {"repairs": (0.05, 0.10, None), "mgmt": (0.10, 0.30, None), "utilities": (0.05, 0.10, None),
            "opex": (0.40, 0.60, None)},
    "MTR": {"repairs": (0.05, 0.08, None), "mgmt": (0.10, 0.20, None), "utilities": (0.08, 0.12, None),
            "opex": (0.40, 0.50, None)},
}
TYPE_NAMES = {"LTR": "long-term", "STR": "short-term", "MTR": "mid-term"}
TYPE_WORDS = {"LTR": r"\bltr\b|\blong", "STR": r"\bstr\b|\bshort|airbnb|vrbo|vacation",
              "MTR": r"\bmtr\b|\bmid\b|\bmid-|\bmedium|\bfurnished"}
# How many months it takes before a bill of each frequency must have shown up at least once.
FREQ_MONTHS = {"monthly": 1, "quarterly": 3, "semiannual": 6, "semi-annual": 6, "annual": 12, "yearly": 12}
# Scheduled services recur by design, so several months of them aren't a failing system (read_pl's repair types).
SCHEDULED = {"pest", "landscaping", "pool", "snow", "gutters"}
# Short-term rental running costs (same words as read_pl's STR_COSTS). With utilities they follow the season.
STR_SEASONAL = re.compile(r"cleaning|supplies|platform|service fee|furnish", re.I)


def rental_type(value):
    """Read the profile's strategy as "LTR", "STR", "MTR", "mix", or None when it's blank or unclear.
    A mix and an unclear type get no benchmark. Blank is never assumed to be long-term."""
    text = str(value or "").strip().lower()
    if not text:
        return None
    if "mix" in text or "/" in text:
        return "mix"
    hits = [code for code, rx in TYPE_WORDS.items() if re.search(rx, text)]
    # "furnished long-term" or "short-term and long-term" name two types: ask rather than guess.
    return hits[0] if len(hits) == 1 else None


def load_profile(path, property_name, profile_property=None):
    if not path:
        return {}
    text = Path(path).read_text(encoding="utf-8")
    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    if not m:
        sys.exit("The Portfolio Profile has no json block. Add one (see the template) and run again.")
    data = json.loads(m.group(1))
    props = data.get("properties", [])
    listed = ", ".join(f"\"{p.get('name', '')}\"" for p in props)
    report_name = property_name or "an unnamed property"
    note = None
    if profile_property:
        # The student confirmed which profile property this report is for.
        chosen = str(profile_property).strip().lower()
        matches = [p for p in props if str(p.get("name", "")).strip().lower() == chosen]
        if not matches:
            sys.exit(f"The profile has no property named \"{profile_property}\". It lists {listed or 'no properties'}.")
        if chosen != (property_name or "").strip().lower():
            note = (f"The report is for \"{report_name}\". It was matched to the profile's "
                    f"\"{matches[0].get('name', '')}\" because you confirmed they're the same property.")
    else:
        wanted = (property_name or "").strip().lower()
        matches = [p for p in props if str(p.get("name", "")).strip().lower() == wanted] if wanted else []
    if matches:
        prop = matches[0]
    elif props:
        # Never borrow a property's rent, rental type or escrow facts on a guess, even when the profile has only one.
        sys.exit(f"Which property in your profile is this? The report is for \"{report_name}\", and the profile lists "
                 f"{listed}. Run again with --property and the exact name, or, if it's the same property under "
                 "another name, with --profile-property and the profile's name.")
    else:
        prop = {}
    prop = dict(prop)
    if note:
        prop["_matchNote"] = note
    prop["_portfolio"] = {k: v for k, v in data.items() if k != "properties"}
    prop["_propertyCount"] = len(data.get("properties") or [])
    return prop


def profile_facts(prop):
    """The profile facts the checks use, in a stable form (no notes added at run time)."""
    return {"property": {k: v for k, v in (prop or {}).items() if not str(k).startswith("_")},
            "portfolio": (prop or {}).get("_portfolio") or {}}


def checks_id(run_id, prop):
    blob = json.dumps({"run": run_id, **profile_facts(prop)}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def usual_fee(series, labels, k, typical):
    """"It had been about $96 since May 2025" when the fee was steady from some month on (the earlier months at another
    rate), else "In most other months it was about $96" (Jan-Apr were $112)."""
    near = lambda v: v is not None and abs(v - typical) <= max(1, typical * 0.02)  # noqa: E731
    j = len(series) - 1
    start = None
    while j >= 0:
        if j != k:
            if not near(series[j]):
                break
            start = j
        j -= 1
    if start is not None and start > 0 and j >= 0:
        return f"It had been about {money(typical)} a month since {mlabel(labels[start])}."
    return f"In most other months it was about {money(typical)}."


def money(v):
    if v is None:
        return "needs input"
    return f"(${abs(v):,.0f})" if v < 0 else f"${v:,.0f}"


def mlabel(m):
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    y, mo = m.split("-")
    return f"{names[int(mo) - 1]} {y}"


SO_FAR_REASONS = {"accrual basis", "basis unknown", "missing interest", "missing principal", "missing CapEx"}


def cash_so_far(result, cash, values, blocked):
    """Cash flow from what the report does show, plus what isn't in it. Always shown with its note.
    None when a number is in doubt, not just missing: a total didn't tie or wasn't checked, the profile disagrees,
    or an interest or principal amount is on the report but may be the whole payment."""
    if blocked or cash.get("reason") not in SO_FAR_REASONS or result["status"] in ("Needs Review", "Unverified"):
        return None
    if any(c.get("result") == "fail" for c in result.get("checks", [])):
        return None
    months, cover = result["property"]["months"], cash.get("months") or {}
    labels = [m["m"] for m in months]
    missing = {}
    for part in ("interest", "principal", "capex"):
        gaps = [m for m in labels if (cover.get(m) or {}).get(part, "missing") == "missing"]
        if part != "capex" and any((m.get(part) or 0) for m in months if m["m"] in gaps):
            return None
        if gaps:
            missing[part] = gaps

    def when(gaps):
        if len(gaps) == len(labels):
            return ""
        runs = []
        for m in gaps:
            if runs and labels.index(m) == labels.index(runs[-1][-1]) + 1:
                runs[-1].append(m)
            else:
                runs.append([m])
        return " for " + ", ".join(mlabel(r[0]) + (f" to {mlabel(r[-1])}" if len(r) > 1 else "") for r in runs)

    names = {"interest": "Mortgage interest", "principal": "Mortgage principal (see your loan statement)",
             "capex": "CapEx (big replacements or improvements)"}
    note = [names[p] + when(g) for p, g in missing.items()]
    # Books caught up at year end can hold several payments in one month, so a blank month isn't always uncounted.
    if "interest" in missing and any(m.get("interest") for m in months):
        note[0] += ", unless another month already includes it"
    basis = ("This is an accrual report. If you enter bills or invoices, some of this money may not have moved yet."
             if cash["reason"] == "accrual basis" else
             "The report doesn't say Cash or Accrual. If you enter bills or invoices, some of this money may not have moved yet."
             if cash["reason"] == "basis unknown" else None)
    return {"total": round(sum(values), 2), "months": [round(v, 2) for v in values], "missing": note, "basis": basis}


def shared_loan(profile):
    """The profile's sharedLoan as (other properties, how it's divided), or None when the loan covers one property.
    {"with": ["Oak"], "split": "half each, from my CPA"} is the full answer. A bare name or true means the split
    was never settled."""
    value = profile.get("sharedLoan")
    if not value:
        return None
    if isinstance(value, dict):
        names, split = value.get("with"), str(value.get("split") or "").strip()
    else:
        names, split = value, ""
    names = [names] if isinstance(names, str) else names if isinstance(names, list) else []
    return [str(x).strip() for x in names if str(x).strip()], split


def run(result, profile):
    months = result["property"]["months"]
    labels = [m["m"] for m in months]
    n = len(months)
    findings, good, notes = [], [], []

    def col(bucket):
        return [m.get(bucket) for m in months]

    def zero(xs):
        return [x or 0 for x in xs]

    income = [(m.get("rent") or 0) + (m.get("otherIncome") or 0) for m in months]
    opex = [sum(m.get(b) or 0 for b in OPEX) for m in months]
    noi = [income[k] - opex[k] for k in range(n)]
    net_income = [noi[k] - (months[k].get("interest") or 0) for k in range(n)]
    ocf = [net_income[k] - (months[k].get("principal") or 0) for k in range(n)]
    ncf = [ocf[k] - (months[k].get("capex") or 0) for k in range(n)]
    total_income = sum(income)
    # The reader says whether principal and CapEx are known for every month. Without them, cash flow and the
    # principal test are unknown, not zero, so nothing below may state them.
    cash = result.get("cashFlow") or {}
    ocf_ok, ncf_ok = cash.get("ocfVerified", False), cash.get("ncfVerified", False)
    # Interest coverage is month by month too. A reader file from before that check can't prove interest, so net
    # income waits rather than treating a blank as $0.
    interest_gaps = (cash.get("missing") or {}).get("interest", labels if "interest" not in cash else [])
    ni_ok = not interest_gaps

    # Account-level series, so one noisy account (like quarterly trash) can't hide another (like water).
    accounts = {}
    for k, m in enumerate(months):
        for d in m.get("detail", {}).get("repairs", []):
            accounts.setdefault(("repairs", d["account"]), [None] * n)[k] = d["amount"]
    for a in result.get("accountSeries", []):
        accounts[(a["bucket"], a["account"])] = a["values"]

    def present(xs):
        return [x is not None and x != 0 for x in xs]

    if profile.get("_matchNote"):
        notes.append(profile["_matchNote"])
    if profile.get("_titleNote"):
        notes.append(profile["_titleNote"])
    strategy = rental_type(profile.get("strategy"))
    if strategy is None:
        notes.append("Rental type not set (long-term, mid-term, short-term or a mix), so no benchmark is used. "
                      "Ask which it is.")
    is_str = strategy == "STR"
    if is_str:
        notes.append("Short-term rental: income and a percentage management fee rise and fall with bookings, so "
                     "the rent drop and management fee checks were skipped. Use the booking platform's report (nights "
                     "booked, nights available, average nightly rate) for the same months instead.")

    # ---------- The jump ----------
    expected_rent = profile.get("expectedRent")
    rent = col("rent")
    has_rent_line = any(r is not None for r in rent)  # an explicit $0 (a vacancy) is still a rent line
    if not has_rent_line:
        notes.append("Couldn't find a rent line, so the rent check was skipped. Confirm which income line is rent.")
    blank_rent = [labels[k] for k in range(n) if rent[k] is None]
    if any(rent) and blank_rent:
        notes.append(f"Rent is blank in {', '.join(mlabel(m) for m in blank_rent)}. A blank isn't counted as $0; "
                     "confirm whether rent came in.")
    for k in range(n):
        if is_str or not any(rent) or rent[k] is None:
            continue
        base = expected_rent
        if base is None:
            prior = [r for r in rent[max(0, k - 3):k] if r]
            base = statistics.median(prior) if prior else None
        if base and rent[k] < 0.8 * base:
            # The management fee that month, against the agreement on rent collected: a full fee on short rent is a
            # second thing to check on the same statement ($96 on $200 is 48%, the agreement is 8%).
            fee_note = ""
            mg = col("mgmt")
            agree = profile.get("mgmtAgreement")
            if mg and k < len(mg) and mg[k] and rent[k] > 0 and agree and mg[k] > 2 * agree * rent[k]:
                fee_note = (f" The management fee that month was {money(mg[k])}, {mg[k] / rent[k]:.0%} of the rent "
                            f"recorded; the agreement says {agree:.0%}. The owner statement shows what the fee was "
                            f"charged on.")
            findings.append({"pattern": "jump", "line": "Rent", "months": [labels[k]],
                             "what": f"Rent came in at {money(rent[k])} in {mlabel(labels[k])}. "
                                     f"It had been {money(base)} a month." + fee_note,
                             "causes": "Possibly a tenant who didn't pay or paid partly, a property manager disbursement "
                                       "that wasn't split between income and expenses, or a vacancy.",
                             "ask": "Ask the property manager or bookkeeper what happened to the rest.",
                             "evidenceNeeded": f"The rent roll or owner statement for {mlabel(labels[k])}.",
                             "who": "property manager or bookkeeper", "severity": "high"})

    def jump_check(name, series, bucket):
        # Only recurring lines can jump. An annual bill or a one-off repair isn't a jump.
        if sum(present(series)) < 6 or bucket in ("taxes", "insurance", "capex", "rent", "otherIncome", "repairs"):
            return set()
        hits = set()
        for k in range(n):
            others = [series[j] for j in range(n) if j != k and series[j]]
            if not others or not series[k]:
                continue
            med = statistics.median(others)
            if series[k] > 1.5 * med and series[k] - med >= 50:
                hits.add(k)
        return hits

    # ---------- The creep ----------
    def creep_run(series):
        best = None
        k = 1
        while k < n:
            if series[k] and series[k - 1] and series[k] > series[k - 1]:
                start = k - 1
                while k < n and series[k] and series[k - 1] and series[k] > series[k - 1]:
                    k += 1
                end = k - 1
                if end - start >= 3 and series[end] >= 1.5 * series[start]:
                    best = (start, end)
            else:
                k += 1
        return best

    repeat_types = {}
    seasonal = []
    for (bucket, name), series in sorted(accounts.items()):
        # A short-term rental's cleaning, supplies and utilities follow bookings and the season, so a summer
        # rise isn't a leak. Until there's last year's report to compare, they're listed instead of flagged.
        if is_str and (bucket == "utilities" or (bucket != "repairs" and STR_SEASONAL.search(name))):
            if any(series):
                seasonal.append(name)
            continue
        # Income can't creep (more rent isn't a leak), and an STR's percentage fee follows bookings.
        skip_creep = bucket in ("rent", "otherIncome") or (is_str and bucket == "mgmt")
        run_ = None if skip_creep else creep_run(series)
        jumps = set() if is_str and bucket == "mgmt" else jump_check(name, series, bucket)
        if run_:
            s, e = run_
            base = statistics.median([series[j] for j in range(0, s + 1) if series[j]])
            while s + 1 < e and series[s + 1] <= base * 1.10:
                s += 1
            findings.append({"pattern": "creep", "line": name, "months": [labels[s + 1], labels[e]],
                             "what": f"{name} was about {money(base)} a month through {mlabel(labels[s])}, then "
                                     + ", ".join(money(series[j]) for j in range(s + 1, e + 1)) + ".",
                             "causes": ("Possibly a leak, a running toilet, or tenant use." if re.search(r"water|sewer", name, re.I)
                                        else "Possibly a rate change, a fee that drifted, or usage going up."),
                             "ask": ("Call the utility company and send someone to check for a leak."
                                     if re.search(r"water|sewer", name, re.I)
                                     else "Ask the vendor why it went up, and check the contract."),
                             "evidenceNeeded": "The bills for those months, with usage and rate.",
                             "who": "the vendor or utility company", "severity": "high"})
            jumps -= set(range(s, e + 1))  # the spike at the end of a creep is the creep, not a separate jump
        for k in sorted(jumps):
            others = [series[j] for j in range(n) if j != k and series[j]]
            if bucket == "mgmt":
                findings.append({"pattern": "jump", "line": "Management", "months": [labels[k]],
                                 "what": f"The management fee was {money(series[k])} in {mlabel(labels[k])}. "
                                         + usual_fee(series, labels, k, statistics.median(others)),
                                 "causes": "Not explained by the report. Possibly charged twice (for example after a "
                                           "tenant payment bounced and was charged again), or a one-off fee.",
                                 "ask": "Ask the property manager whether the fee was charged twice.",
                                 "evidenceNeeded": f"The owner statement for {mlabel(labels[k])}, showing each fee.",
                                 "who": "property manager", "severity": "medium"})
                continue
            findings.append({"pattern": "jump", "line": name, "months": [labels[k]],
                             "what": f"{name} was {money(series[k])} in {mlabel(labels[k])}. "
                                     f"Most months it's about {money(statistics.median(others))}.",
                             "causes": "Possibly a double charge, a bounced payment that was charged again, or a "
                                       "category error.",
                             "ask": "Ask for the statement or invoice for that month.",
                             "evidenceNeeded": f"The statement or invoice for {mlabel(labels[k])}.",
                             "who": "property manager or bookkeeper", "severity": "medium"})

    if seasonal:
        notes.append(f"Seasonal lines for a short-term rental ({', '.join(seasonal)}): not checked for creep or jumps, "
                     "because they rise and fall with bookings. Compare each month with the same season last year.")

    # ---------- The repeat ----------
    for m in months:
        for d in m.get("detail", {}).get("repairs", []):
            if d["type"] != "general" and d["type"] not in SCHEDULED:
                repeat_types.setdefault(d["type"], set()).add(m["m"])
    for rtype, ms in repeat_types.items():
        if len(ms) >= 3:
            amt = sum(d["amount"] for m in months for d in m.get("detail", {}).get("repairs", [])
                      if d["type"] == rtype)
            findings.append({"pattern": "repeat", "line": f"{rtype.capitalize()} repairs", "months": sorted(ms),
                             "what": f"{rtype.capitalize()} repairs in {len(ms)} of {n} months, {money(amt)} in total.",
                             "causes": "Possibly something at the end of its life, being paid for in pieces.",
                             "ask": f"Ask a {'plumber' if rtype == 'plumbing' else 'contractor'} to look at the whole {rtype} system "
                                    "and say whether it's one problem. If it gets replaced, ask your bookkeeper how to "
                                    "record it.",
                             "evidenceNeeded": "The invoices for each repair, with what was fixed.",
                             "who": "a contractor, through the property manager", "severity": "high"})

    # ---------- A one-time repair ----------
    # One repair account with a single month far above the property's usual repairs. It isn't a pattern, but
    # it's too big to pass silently. Accounts already in a repeat finding are left to that finding.
    repeating = {t for t, ms in repeat_types.items() if len(ms) >= 3}
    repair_total = zero(col("repairs"))
    # Small repairs are normal, so a single month has to be big to stand out: at least $500, or half a month's rent.
    rent_months = [r for r in rent if r] or [x for x in income if x]
    floor = max(500.0, 0.5 * statistics.median(rent_months)) if rent_months else 500.0
    for (bucket, name), series in sorted(accounts.items()):
        if bucket != "repairs":
            continue
        types = {d["type"] for m in months for d in m.get("detail", {}).get("repairs", []) if d["account"] == name}
        if types & repeating:
            continue
        spikes = []
        for k in range(n):
            if not series[k] or series[k] < floor:
                continue
            # Compare with the months that had repairs; months with none would make every repair look huge.
            others = [repair_total[j] for j in range(n) if j != k and repair_total[j]]
            base = statistics.median(others) if others else None
            if base is None or (series[k] > 1.5 * base and series[k] - base >= 50):
                spikes.append((k, base))
        if len(spikes) == 1:
            k, base = spikes[0]
            usual = (f"In the months with repairs, they're usually about {money(base)}." if base is not None else
                     "No other repair months in this period to compare with.")
            findings.append({"pattern": "jump", "oneTime": True, "line": name, "months": [labels[k]],
                             "what": f"{name} was {money(series[k])} in {mlabel(labels[k])}. {usual}",
                             "causes": "A one-off repair, or CapEx booked as a repair; confirm.",
                             "ask": "Ask what the work was, and whether it was a repair or a replacement.",
                             "evidenceNeeded": f"The invoice for {mlabel(labels[k])}, with what was done.",
                             "who": "property manager or bookkeeper", "severity": "medium"})

    # ---------- The missing ----------
    loan = profile.get("loan", True)
    # A month before the loan started, or after it ended, has no payment to miss.
    not_open = set(cash.get("loanNotOpen") or [])
    open_n = sum(m not in not_open for m in labels)
    for bucket in ("interest", "principal"):
        series = col(bucket)
        if loan and sum(present(series)) >= max(3, open_n - 3):
            # Only a month the report shows as $0 is a possible missed payment. A blank month is a hole in the data,
            # already reported as "needs input".
            states = cash.get(bucket) or []
            gaps = [labels[k] for k in range(n) if not series[k] and labels[k] not in not_open
                    and not (k < len(states) and states[k] == "missing")]
            if gaps:
                findings.append({"pattern": "missing", "line": LINE_NAMES[bucket], "months": gaps,
                                 "what": f"No {LINE_NAMES[bucket].lower()} in {', '.join(mlabel(g) for g in gaps)}. "
                                         + ("Every other month the loan was open has it." if not_open else
                                            "Every other month has it."),
                                 "causes": "Possibly a missed payment, or a payment recorded in the wrong place.",
                                 "ask": "Check the mortgage statement for that month.",
                                 "evidenceNeeded": "The mortgage statement for those months.",
                                 "who": "bookkeeper or lender", "severity": "high"})
    merged = [f for f in findings if f["pattern"] == "missing" and f["line"] in ("Mortgage interest", "Mortgage principal")]
    if len(merged) == 2 and merged[0]["months"] == merged[1]["months"]:
        findings.remove(merged[1])
        merged[0]["line"] = "Mortgage payment"
        merged[0]["what"] = (f"No mortgage interest or principal in {', '.join(mlabel(g) for g in merged[0]['months'])}. "
                             f"That's {open_n - len(merged[0]['months'])} payments in {open_n} months"
                             + (" with the loan open." if not_open else "."))

    escrowed = profile.get("escrowed")
    esc = escrowed if isinstance(escrowed, bool) else None
    schedule = {i.get("line"): i for i in profile.get("expectedItems", [])}
    for bucket in ("taxes", "insurance"):
        name = LINE_NAMES[bucket]
        item = schedule.get(bucket) or {}
        freq = str(item.get("freq", "annual")).lower()
        needed = FREQ_MONTHS.get(freq, 12)
        # The profile says someone else pays this bill (a tenant or the HOA), so its absence is expected.
        if item.get("payer") and not str(item["payer"]).strip().lower().startswith("me"):
            continue
        # Absent means no entries at all. A charge and a refund that cancel out are present, just worth a look.
        # An account whose mapping still needs the student's confirmation ("Taxes & Licenses") doesn't prove the
        # property tax was paid; the finding stays, naming that account.
        unsure = {m["account"] for m in result.get("mapping", []) if m.get("needsConfirmation") and m.get("bucket") == bucket}
        unsure_total = sum(v for (b, a), s in accounts.items() if b == bucket and a in unsure for v in s if v)
        sure = [(a, v) for (b, a), s in accounts.items() if b == bucket and a not in unsure for v in s if v]
        has_accounts = any(b == bucket for b, _ in accounts)
        entries = [v for _, v in sure] if has_accounts else [v for v in col(bucket) if v]
        if entries:
            if abs(sum(zero(col(bucket)))) < 0.005:
                notes.append(f"{name}: the entries for this period net to $0 (a charge and a refund or reversal). "
                             "Confirm whether the bill was paid.")
            continue
        if n < needed:
            # A yearly bill can fall outside a short window, so absence proves nothing yet.
            notes.append(f"{name}: not checked. {'An' if freq[:1] in 'aeiou' else 'A'} {freq} bill needs {needed} months of reports to check, "
                         f"and this one has {n}.")
            continue
        plural = name.endswith("s")
        it, were = ("they", "were") if plural else ("it", "was")
        if esc:
            causes = ("Possibly paid from escrow and not moved to the P&L (the escrow true-up), recorded somewhere "
                      "else, or not paid. The P&L alone doesn't show which.")
            ask = (f"The loan escrows {name.lower()}. Can you check whether {it} {were} paid in this period and how "
                   "that was recorded? The escrow activity on the mortgage statement shows it (email B2).")
        else:
            causes = ("Possibly paid from another account, recorded somewhere else, paid by someone else, or not paid. "
                      "The P&L alone doesn't show which.")
            ask = (f"Ask the bookkeeper whether the {name.lower()} {were} paid from another account and where "
                   f"{it} {were} recorded. "
                   + ("A skipped tax bill can become a lien on the property." if bucket == "taxes" else
                      "Without a payment, the policy may have lapsed."))
            if esc is None:
                ask += " Is this loan escrowed?"
        unsure_note = (f" Only {', '.join(sorted(unsure))} ({money(unsure_total)}) could be it; confirm whether that's "
                       "the property tax." if unsure else "")
        findings.append({"pattern": "missing", "line": name, "months": [labels[0], labels[-1]], "escrowed": esc,
                         "what": f"{name} {'never appear' if plural else 'never appears'} in these {n} months."
                                 + unsure_note,
                         "causes": causes, "ask": ask,
                         "evidenceNeeded": ("The mortgage statement's escrow activity, or the tax bill and receipt."
                                            if bucket == "taxes" and esc else
                                            "The tax bill and proof of payment." if bucket == "taxes" else
                                            "The policy declarations page and proof of payment."),
                         "who": "bookkeeper", "severity": "high"})

    for item in profile.get("expectedItems", []):
        if item.get("freq", "monthly") != "monthly" or item.get("payer", "me") != "me":
            continue
        rx = re.compile(item.get("match", re.escape(item["item"])), re.I)
        # Every account that fits counts: with two water accounts, or an old and a new loan, one being empty in the
        # latest month doesn't mean the bill is missing.
        fits = [s for (bucket, name), s in accounts.items() if rx.search(name)]
        series = [sum(s[k] or 0 for s in fits) for k in range(n)] if fits else None
        if series is None:
            bucket_series = col(item.get("line", ""))
            series = bucket_series if any(bucket_series) else None
        if series is None:
            findings.append({"pattern": "missing", "line": item["item"], "months": [labels[0], labels[-1]],
                             "what": f"{item['item']} is on your expected list, but it doesn't appear on the report.",
                             "causes": "Possibly recorded somewhere else, the autopay stopped, or the bill never arrived.",
                             "ask": "Find the last bill, and check where it was recorded.",
                             "evidenceNeeded": "The last bill and where it was recorded.",
                             "who": "bookkeeper or vendor", "severity": "medium"})
        elif not series[-1] and labels[-1] in not_open and (
                item.get("line") in ("interest", "principal") or "mortgage" in item["item"].lower()):
            continue  # The loan was paid off before the latest month, so no payment is expected.
        elif not series[-1] and not (
                (item.get("line") in ("interest", "principal") or "mortgage" in item["item"].lower())
                and any(f["pattern"] == "missing" and "mortgage" in f["line"].lower() and labels[-1] in f.get("months", [])
                        for f in findings)):
            # (A mortgage gap finding already covering this month says it once.)
            findings.append({"pattern": "missing", "line": item["item"], "months": [labels[-1]],
                             "what": f"No {item['item'].lower()} in {mlabel(labels[-1])}.",
                             "causes": "Possibly recorded somewhere else, the autopay stopped, or the bill never arrived.",
                             "ask": "Find the bill, and check where it was recorded (email B4).",
                             "evidenceNeeded": f"The bill for {mlabel(labels[-1])}.",
                             "who": "bookkeeper or vendor", "severity": "medium"})

    # ---------- Not a leak (good news) ----------
    mgmt = col("mgmt")
    rate = [(mgmt[k] / rent[k]) if mgmt[k] and rent[k] and rent[k] >= 0.8 * max(r or 0 for r in rent) else None
            for k in range(n)]
    clean = [r for r in rate if r is not None]
    fee_amounts = {round(mgmt[k], 2) for k in range(n) if rate[k] is not None}
    # A flat fee divided by rent that changed with bookings isn't a lower fee rate; only a varying fee is.
    if len(clean) >= 6 and not is_str and len(fee_amounts) > 1:
        first, last = statistics.median(clean[:3]), statistics.median(clean[-3:])
        if last < first - 0.01:
            change_at = next(k for k in range(n) if rate[k] is not None and abs(rate[k] - last) < 0.005)
            good.append({"line": "Management", "what": f"Management dropped from about {first:.0%} to {last:.0%} "
                                                       f"of rent starting {mlabel(labels[change_at])}.",
                         "note": "That one's good news. Only the ratio shows it."})

    # ---------- Ratios ----------
    ratios = []
    uw = profile.get("underwriting", {})
    bench = BENCH.get(strategy, {})
    type_label = f" ({TYPE_NAMES[strategy]})" if strategy in ("STR", "MTR") else ""
    for bucket in OPEX:
        amt = sum(zero(col(bucket)))
        if not amt or not total_income:
            continue
        r = amt / total_income
        row = {"line": LINE_NAMES[bucket], "amount": amt, "pctOfIncome": round(r, 4)}
        if bucket in uw:
            row["underwrote"] = uw[bucket]
        if bucket == "mgmt" and profile.get("mgmtAgreement") is not None:
            row["agreement"] = profile["mgmtAgreement"]
        if bucket in bench:
            lo, hi, older = bench[bucket]
            row["benchmark"] = (f"{lo:.0%} to {hi:.0%}" + (f", up to {older:.0%} for older homes" if older else "")
                                + type_label)
        flag = (bucket in uw and r > uw[bucket] * 1.25 and r - uw[bucket] > 0.02) or \
               (bucket == "repairs" and strategy == "LTR" and r > 0.15)
        row["flag"] = bool(flag)
        ratios.append(row)
    opex_ratio = sum(opex) / total_income if total_income else None
    if opex_ratio is not None:
        lo, hi, _ = bench.get("opex", (None, None, None))
        ratios.append({"line": "Total operating expenses", "amount": sum(opex), "pctOfIncome": round(opex_ratio, 4),
                       "benchmark": f"{lo:.0%} to {hi:.0%}{type_label}" if hi else
                                    ("no single benchmark for a mix; judge each property by its own type"
                                     if strategy == "mix" else "rental type not set, so no benchmark"),
                       "flag": bool(hi) and opex_ratio > hi})

    # ---------- The three tests ----------
    # A loan shows up as principal on the report or as loan: true in the profile. With a loan and no interest
    # anywhere, "still covers interest" would pass on a missing number, so it waits for the mortgage statement.
    principal_paid = any(col("principal"))
    # The student already answered for every month with no interest (a 0% loan, or nothing paid), and the reader checked
    # that answer against the report.
    answered = set(cash.get("zeroInterestConfirmed") or [])
    zero_confirmed = ni_ok and not any(col("interest")) and bool(answered) and answered | not_open >= set(labels)
    if zero_confirmed:
        notes.append("No mortgage interest on the report. You confirmed that's right for this loan, so interest is $0.")
    no_interest = (not any(col("interest")) and not zero_confirmed
                   and (principal_paid or profile.get("loan") is True)) or not ni_ok
    if no_interest and not any(col("interest")):
        notes.append("No mortgage interest anywhere on the report, but this property has a loan"
                     + (" (principal was paid)" if principal_paid else "") + ". The interest test waits for the "
                     "mortgage statement; check where the interest was recorded.")
    # The profile says there's a loan, but the reader was told there isn't one.
    if profile.get("loan") is True and "confirmedNone" in (cash.get("principal") or []):
        notes.append("Your profile says this property has a loan, but the report was read as having no loan "
                     "(--no-loan). Check which is right before using the cash flow.")
        conflict = True
    else:
        conflict = False
    # A blocking conflict, unlike a finding, means the cash flow numbers can't be trusted at all: one decision here
    # governs the briefing, dashboard, drafts and history.
    blocked = None
    # The profile says no loan, but the report shows one: likely the wrong property's profile facts.
    if profile.get("loan") is False and (any(col("interest")) or principal_paid):
        notes.append("Your profile says this property has no loan, but the report shows mortgage interest or principal. "
                     "Check the report is for this property and which is right before using the cash flow.")
        blocked = "the profile says there's no loan, but the report shows mortgage payments"
    if conflict:
        blocked = "the profile says there's a loan, but the report was read as having no loan"
    elif no_interest and profile.get("loan") is True and ni_ok and not any(col("interest")):
        blocked = "the profile says there's a loan, but the report has no mortgage interest"
    # One loan on two or more properties: its interest can sit on each of them, or in full on one and in part on
    # another. Until the student says how it's divided, this property's share isn't known.
    shared = shared_loan(profile)
    if shared:
        others = " and ".join(shared[0]) or "another property"
        if shared[1]:
            notes.append(f"One loan covers this property and {others}, divided this way: {shared[1]}. Add the interest "
                         "on all of them and compare it with the lender's statement or Form 1098, so it isn't "
                         "counted twice.")
        else:
            notes.append(f"One loan covers this property and {others}. Ask: \"How is that loan divided between them?\" "
                         "Don't pick a split. If they don't know, it's a question for their bookkeeper or CPA.")
            blocked = blocked or f"one loan covers this property and {others}, and how it's divided isn't settled"
    elif (profile.get("sharedLoan") is None and profile.get("_propertyCount", 0) > 1
          and (any(col("interest")) or principal_paid)):
        notes.append("Ask once: \"Does this property's loan cover any other property too?\" Save the answer in the "
                     "profile (sharedLoan).")
    if blocked:
        ocf_ok = ncf_ok = False
    if not ni_ok:
        ocf_ok = ncf_ok = False
    tests = {
        "rentCoversOperatingExpenses": {"year": sum(noi) > 0,
                                        "monthsFailed": [labels[k] for k in range(n) if noi[k] <= 0]},
        "stillCoversInterest": ({"year": None, "monthsFailed": [], "needsInput": interest_gaps or labels}
                                if no_interest or blocked else
                                {"year": sum(net_income) > 0,
                                 "monthsFailed": [labels[k] for k in range(n) if net_income[k] <= 0]}),
        "stillCoversPrincipal": ({"year": sum(ocf) > 0,
                                  "monthsFailed": [labels[k] for k in range(n) if ocf[k] <= 0]} if ocf_ok else
                                 {"year": None, "monthsFailed": [],
                                  "needsInput": (cash.get("missing") or {}).get("principal", labels)}),
    }
    capex_total = sum(zero(col("capex")))
    if ncf_ok and sum(ocf) > 0 and sum(ncf) < 0 and capex_total:
        reserves = (profile.get("_portfolio", {}).get("reserves") or {}).get("reserve")
        notes.append(f"Operating cash flow was {money(sum(ocf))}, and net cash flow was {money(sum(ncf))} only because "
                     f"of {money(capex_total)} of CapEx."
                     + (f" The reported reserve balance ({money(reserves)}) is larger than the bill."
                        if reserves and reserves >= capex_total else " Check where the money came from.")
                     + " Worth confirming whether it was a one-time event or part of a pattern.")

    # ---------- Leak detection, part A: what increased this month ----------
    increased = []
    last = n - 1
    for bucket in OPEX:
        if is_str and bucket in ("utilities", "mgmt"):
            continue  # seasonal for a short-term rental: compare with the same month last year instead
        s = zero(col(bucket))
        if is_str:
            # Seasonal accounts (cleaning, supplies) inside this bucket follow bookings, as in the creep check above.
            for (b, name), series in accounts.items():
                if b == bucket and b != "repairs" and STR_SEASONAL.search(name):
                    s = [x - (y or 0) for x, y in zip(s, series)]
        # Every month in the report counts, a $0 month too: the report's totals already proved each month's amounts, and
        # a month with nothing recorded is a real $0 (September's $0 was dropped, $175 instead of $116.67).
        prior = s[max(0, last - 3):last]
        if not prior or not s[last]:
            continue
        avg = sum(prior) / len(prior)
        if s[last] > avg * 1.10 and s[last] - avg >= 25:
            increased.append({"line": LINE_NAMES[bucket], "month": labels[last], "amount": s[last],
                              "priorAverage": round(avg, 2)})
    year_over_year = "Not checked. Needs the same month from last year's report."

    # ---------- Trend signals ----------
    signals = []
    # A short-term rental's months move with the season, so a run of slower months is described, not treated as a
    # problem: the fair comparison is the same months last year.
    if ocf_ok and n >= 4 and ocf[-1] < ocf[-2] < ocf[-3] < ocf[-4]:
        signals.append("Cash flow was lower three months running. For a short-term rental that's often the season: "
                       "compare these months with the same months last year before changing anything." if is_str else
                       "Cash flow declined three months running. Run both leak passes and compare rent to market.")
    if n >= 3 and all(opex[k] - opex[k - 1] > income[k] - income[k - 1] and opex[k] > opex[k - 1]
                      for k in (n - 1, n - 2)):
        signals.append("Expenses rose faster than income two months running. For a short-term rental, check the same "
                       "months last year first." if is_str else "Expenses grew faster than income two months running.")

    # Flat mortgage interest means a copied entry, not the real statement split.
    interest = col("interest")
    vals = [x for x in interest if x]
    if len(vals) >= 6 and len(set(round(v, 2) for v in vals)) == 1:
        findings.append({"pattern": "other", "line": "Mortgage interest", "months": [labels[0], labels[-1]],
                         "what": f"Mortgage interest is exactly {money(vals[0])} every month.",
                         "causes": "Possibly the same entry copied forward instead of using the statement's split, "
                                   "or an interest-only loan.",
                         "ask": "Check how the payment is recorded (email B3).", "who": "bookkeeper",
                         "evidenceNeeded": "Two or three mortgage statements, to compare the interest split.",
                         "severity": "medium"})

    # Tell the dashboard exactly which table cells each finding points to.
    def expand(f):
        ms = f["months"]
        if f["pattern"] == "creep" or (f["pattern"] == "missing" and len(ms) == 2 and ms[0] == labels[0]
                                        and ms[1] == labels[-1] and "never" in f["what"]):
            i, j = labels.index(ms[0]), labels.index(ms[-1])
            return labels[i:j + 1]
        return ms
    bucket_of = {v: k for k, v in LINE_NAMES.items()}
    acct_names = {name: bucket for (bucket, name) in accounts}
    for f in findings:
        line = f["line"]
        if line == "Mortgage payment":
            targets = [{"bucket": "interest"}, {"bucket": "principal"}]
        elif line in bucket_of:
            targets = [{"bucket": bucket_of[line]}]
        elif line in acct_names:
            targets = [{"bucket": acct_names[line], "account": line}]
        elif f["pattern"] == "repeat":
            rtype = line.split()[0].lower()
            targets = [{"bucket": "repairs", "repairType": rtype}]
        else:
            targets = []
        f["cells"] = {"targets": targets, "months": expand(f)}

    # Is it still happening in the latest month, or is it in the past? A trailing 12-month window keeps old
    # spikes in view, so the briefing needs to tell "still happening" from "already behind you".
    for f in findings:
        ms = f["cells"]["months"]
        if f["pattern"] == "repeat":
            f["stillHappening"] = labels[-1] in ms or (len(labels) > 1 and labels[-2] in ms)
        elif f["pattern"] == "missing" and "never" in f["what"]:
            f["stillHappening"] = True
        else:
            f["stillHappening"] = labels[-1] in ms

    # Rough dollars at stake, so the briefing can lead with what matters most. It's a sorting aid, not a quote.
    approx = {i.get("line"): i.get("approx") for i in profile.get("expectedItems", [])}
    for f in findings:
        months_hit = [labels.index(m) for m in f["cells"]["months"] if m in labels]
        stake = 0.0
        for t in f["cells"]["targets"]:
            if t.get("account"):
                s = accounts.get((t["bucket"], t["account"]), [None] * n)
            elif t.get("repairType"):
                s = [sum(d["amount"] for d in months[k].get("detail", {}).get("repairs", [])
                         if d["type"] == t["repairType"]) for k in range(n)]
            else:
                s = col(t["bucket"])
            vals = [x for x in s if x]
            base = statistics.median(vals) if vals else 0
            if f["pattern"] == "repeat" or f.get("oneTime"):
                stake += sum(s[k] or 0 for k in months_hit)
            elif f["pattern"] == "missing":
                stake += (approx.get(t["bucket"]) or base) if "never" in f["what"] else base * len(months_hit)
            elif t["bucket"] in ("rent", "otherIncome"):
                stake += sum(max(base - (s[k] or 0), 0) for k in months_hit)
            else:
                stake += sum(max((s[k] or 0) - base, 0) for k in months_hit)
        f["atStake"] = round(stake)

    # Every finding separates what the report shows from what might explain it and what would settle it.
    # The older fields stay for the scripts that already read them.
    suspect = {a["account"] for a in result.get("accountSeries", []) if a.get("labelSuspect")} | {
        d["account"] for m in months for d in m.get("detail", {}).get("repairs", []) if d.get("labelSuspect")}
    for f in findings:
        f["observation"] = f["what"]
        f["possibleCause"] = f["causes"]
        f.setdefault("evidenceNeeded", "The statement or invoice behind these months.")
        if f["line"] in suspect:
            # Student-facing text, the dashboard and history carry a neutral name, never the odd label itself.
            # The same label gets the same name every month, so the watch list still matches.
            raw = f["line"]
            neutral = "Unusual line " + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4]
            def swap(val):
                if isinstance(val, str):
                    return val.replace(raw, neutral)
                if isinstance(val, list):
                    return [swap(v) for v in val]
                if isinstance(val, dict):
                    return {k: swap(v) for k, v in val.items()}
                return val
            for key in list(f):
                f[key] = swap(f[key])
            f["labelSuspect"] = True
            f["labelNote"] = ("The report's name for this line looked unusual (it read like an instruction or a link), "
                              "so it's shown under a plain name. Check the line in the report itself.")

    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (order.get(f["severity"], 3), -f["atStake"]))
    for i, f in enumerate(findings, 1):
        f["id"] = f"F{i}"
    return {
        "property": result["property"]["name"],
        "period": result["source"]["period"],
        "periodMonths": n,
        "source": result["source"],
        "readerStatus": result["status"],
        "verified": result["status"] == "Ready",
        "measures": result.get("measures") or {"netIncome": "Net income here is the course measure: NOI less "
                                                            "mortgage interest."},
        # "Complete" is only for an approved, saved review, so a clean run is "Ready", never "Complete".
        "status": ("Needs Review" if findings or blocked else "Ready" if ncf_ok and ni_ok and result["status"] == "Ready"
                   else "Waiting for Data"),
        "blocked": blocked,
        "fiveQuestions": {
            "madeMoney": {"netIncome": sum(net_income) if ni_ok and not blocked else None,
                          "netCashFlow": sum(ncf) if ncf_ok else None,
                          "lastMonthNetIncome": net_income[-1] if ni_ok and not blocked else None,
                          "lastMonthNetCashFlow": ncf[-1] if ncf_ok else None},
            "cashUpOrDown": "Needs the bank balances. Ask for them.",
        },
        "totals": {"income": total_income, "operatingExpenses": sum(opex), "noi": sum(noi),
                   "netIncome": sum(net_income) if ni_ok and not blocked else None,
                   "operatingCashFlow": sum(ocf) if ocf_ok else None,
                   "capex": capex_total, "netCashFlow": sum(ncf) if ncf_ok else None},
        # The reader's own cash flow record (per-month coverage and the reason), passed through unchanged.
        "cashFlow": {**cash, "ocfVerified": ocf_ok, "ncfVerified": ncf_ok, "missing": cash.get("missing") or {},
                     "netIncomeVerified": ni_ok and not blocked,
                     "soFar": None if ncf_ok else cash_so_far(result, cash, ncf, blocked),
                     "reason": blocked or cash.get("reason") or (None if ni_ok else "missing interest")},
        "runId": (result.get("source") or {}).get("runId"),
        # Which profile property these checks used, and an ID over the reader run plus that profile, so a dashboard
        # or history save can refuse a stale pair (same report, changed profile) or the same property twice.
        "profileProperty": profile.get("name"),
        "sharedLoan": profile.get("sharedLoan"),
        # What the report itself shows, even when some months are blank. Never a net income or cash flow input.
        "interestOnReport": round(sum(zero(col("interest"))), 2) if any(col("interest")) else None,
        **({"confirmed": profile["_confirmed"]} if (profile.get("_confirmed") or {}).get("labels") else {}),
        "checksId": checks_id((result.get("source") or {}).get("runId"), profile),
        "findings": findings,
        "goodNews": good,
        "ratios": ratios,
        "threeTests": tests,
        "notes": notes,
        "leaksIncreasedThisMonth": increased,
        "leaksYearOverYear": year_over_year,
        "trendSignals": signals,
    }


def _norm(text):
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _key(text):
    """The fingerprint read_pl.py keeps of a label's full name, so a masked label is matched on every digit."""
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()[:16]


SAME_WORD = {"st": "street", "str": "street", "ave": "avenue", "av": "avenue", "rd": "road", "dr": "drive", "ln": "lane",
             "ct": "court", "crt": "court", "blvd": "boulevard", "pl": "place", "cir": "circle", "ter": "terrace",
             "terr": "terrace", "pkwy": "parkway", "hwy": "highway", "apartment": "unit", "apt": "unit", "ste": "unit",
             "suite": "unit", "anx": "annex", "bldg": "building", "n": "north", "s": "south", "e": "east", "w": "west"}


def _loose(text):
    """Spelled-out form, only for spotting another property: "Maple Ct" and "Maple Court Unit" read the same."""
    return " ".join(w for w in (SAME_WORD.get(t, t) for t in _norm(text).split()) if w != "unit")


CITY_STATE = re.compile(r"(?!(rear|front|upper|lower|north|south|east|west|annex|building|floor|side|[a-z] )\b)([a-z]{2,} ){1,3}"
                        r"(a[lkzr]|c[aot]|d[ec]|fl|ga|hi|i[adln]|k[sy]|la|m[adeinost]|n[cdehjmvy]|o[hkr]|pa|ri|s[cd]|t[nx]|ut|"
                        r"v[at]|w[aivy])( \d{5}( \d{4})?)?")


# Words around a property's name that can't turn it into a different property.
PLAIN_WORDS = {"the", "teaching", "example", "rental", "property"}
FILE_WORDS = PLAIN_WORDS | {"loan", "loans", "capex", "mortgage", "heloc", "principal", "statement", "statements", "and",
                            "file", "sheet", "csv", "xlsx", "copy", "final", "for", "payments", "amortization", "schedule",
                            "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"}


def _contains(text, name):
    return bool(name) and f" {name} " in f" {text} "


NO_TITLE = "(no title)"
ALL_PROPERTIES = "all properties"


def identity_problem(result, profile_path, profile, confirm_title, matched_by_student=False):
    """Settle which property every source file is for, before any findings exist.

    Stops: the report title, its Property/Class/Location line, or the loan file names another property in the
    profile (its name, its entity when the entity isn't shared, or a report name the student confirmed for it).
    Asks once: a title or scope line that names nothing in the profile. The student's yes is passed as
    --confirm-title, and the agent saves that name to the property's reportNames so it isn't asked again.
    """
    prop = result.get("property") or {}
    title = (prop.get("reportTitle") or "").strip()
    named = (prop.get("name") or "").strip()
    scope = [str(x).strip() for x in prop.get("scope") or [] if str(x).strip()]
    extras_props = [str(x).strip() for x in prop.get("extrasProperties") or [] if str(x).strip()]
    extras_file = (prop.get("extrasFile") or "").strip()
    props = []
    if profile_path and profile:
        text = Path(profile_path).read_text(encoding="utf-8")
        props = json.loads(re.search(r"```json\s*(\{.*?\})\s*```", text, re.S).group(1)).get("properties", [])
    chosen = str((profile or {}).get("name") or named).strip()
    # A report run for all properties holds every property's numbers, so it can't be one property's review.
    # With more than one property in the profile, or more than one picked on the report, no
    # confirmation gets past this. A student with one property is asked whether the books hold only that one.
    confirmed = {_norm(x) for x in ([confirm_title] if isinstance(confirm_title, str) else confirm_title or [])}
    if prop.get("scopeSeveral"):
        return (f"Stopped: this report was run for more than one property (\"{prop['scopeSeveral'][0]}\"), so it can't be "
                f"saved as {chosen}'s. Nothing was checked or saved. Ask the student for the P&L filtered to {chosen} only.")
    if prop.get("scopeAll") and len(props) <= 1 and _norm(ALL_PROPERTIES) not in confirmed:
        return (f"Is this one property's report? It was run for all properties. Ask the student once: \"Is {chosen} the "
                f"only property in these books?\" If yes, run again with --confirm-title \"{ALL_PROPERTIES}\". If no, ask for "
                f"the P&L filtered to {chosen} only.")
    if prop.get("scopeAll") and len(props) > 1:
        return (f"Stopped: this report says it was run for all properties, so it can't be saved as {chosen}'s. Nothing "
                "was checked or saved. Ask the student for the P&L for this one property (filtered by Class, "
                f"or a separate P&L for {chosen}).")
    me = next((p for p in props if _norm(p.get("name")) == _norm(chosen)), {})
    mine = {_norm(chosen), _norm(me.get("entity"))} | {_norm(x) for x in me.get("reportNames") or []}
    # A company that owns more than one profile property can't say which one a report is for: a report under its
    # name may hold every property's numbers. It counts only with a Property/Class line for this
    # property, or the student's yes for this run.
    shared_entity = _norm(me.get("entity")) if _norm(me.get("entity")) and any(
        _norm(p.get("entity")) == _norm(me.get("entity")) and _norm(p.get("name")) != _norm(chosen) for p in props) else ""
    mine.discard(shared_entity)
    mine.discard("")
    # A label whose long number was masked is matched on its full name's fingerprint, never on the last four digits:
    # two addresses or accounts can share those. Saved masked ("...2290 LLC"), it counts only
    # when no other property's name ends the same way.
    label_keys = {_norm(k): v for k, v in (prop.get("labelKeys") or {}).items()}

    def tail(text):
        return " ".join(t[-4:] if t.isdigit() and len(t) > 4 else t for t in _norm(text).split())

    def same(n, name):
        if n in label_keys and label_keys[n] != _key(n):  # masked
            if label_keys[n] == _key(name):
                return True
            return n == _norm(name) and not any(tail(n) == tail(x) for p in others for x in theirs(p))
        return bool(n) and n == _norm(name)

    as_printed = {_norm(x): x for x in [title, named, *scope, *extras_props, *(prop.get("headerLines") or [])] if x}
    others = [p for p in props if _norm(p.get("name")) and _norm(p.get("name")) != _norm(chosen)]

    def theirs(p):
        names = {_norm(p.get("name"))} | {_norm(x) for x in p.get("reportNames") or []}
        if _norm(p.get("entity")) and _norm(p.get("entity")) != _norm(me.get("entity")):
            names.add(_norm(p.get("entity")))
        names.discard("")
        return names

    def named_other(n):
        """(other property, exact?) when the label names another profile property. Other properties are checked
        before this one, so "Sample Property Annex" isn't taken as "Sample Property"."""
        for p in others:
            if any(same(n, x) for x in theirs(p)):
                return str(p.get("name")).strip(), True
        # Spelled another way ("Maple Ct" for Maple Court), unless it's exactly this property's own name.
        if not any(same(n, x) for x in mine):
            for p in others:
                if _loose(n) and _loose(n) in {_loose(x) for x in theirs(p)} and _loose(n) != _loose(chosen):
                    return str(p.get("name")).strip(), True
        for p in others:
            pname = _norm(p.get("name"))
            if _contains(n, pname) and not _contains(_norm(chosen), pname):
                return str(p.get("name")).strip(), False
        return None, False

    def is_mine(n):
        # Exactly the property's name, its company, or a name the student saved for it. A name that only starts the
        # same ("Maple Unit B", "Maple 2") could be another property, so it's asked about once.
        if not n or n == shared_entity:
            return False
        other, exact = named_other(n)
        # A name the student saved for this property counts, even when it contains another property's name
        # ("12 Oak Street" saved for Oak, next to a property "12 Oak"), unless it is that property's own name.
        if not exact and any(same(n, x) for x in mine):
            return True
        if other:
            return False
        # The same address spelled another way ("123 Main Street"), or followed by its city, state and ZIP.
        # The comma has to come right after the street: "123 Main St Guest House, Tampa" is another building.
        street, _, city = as_printed.get(n, "").partition(",")
        if _loose(n) == _loose(chosen) and not re.search(r"\b(unit|apt|apartment|suite|ste)\b", n):
            return True
        if _norm(chosen)[:1].isdigit() and _loose(street) == _loose(chosen) and CITY_STATE.fullmatch(_norm(city)) \
                and not re.search(r"\b(unit|apt|apartment|suite|ste|house|cottage|garage|studio|basement|casita|adu|cabin|loft|lot)\b",
                                  _norm(street + " " + city)):
            return True
        words = extra_words(n)
        return words is not None and not words - PLAIN_WORDS

    def extra_words(n):
        """The words left after taking out this property's name and its whole company name, or None when the
        property's name isn't there."""
        if not _contains(n, _norm(chosen)):
            return None
        rest = f" {n} ".replace(f" {_norm(chosen)} ", " ", 1)
        return set((rest.replace(f" {_norm(me.get('entity'))} ", " ", 1) if me.get("entity") else rest).split())

    def owner(label, loose=False):
        """The other profile property this label belongs to, if any. A title that only contains another
        property's name is asked about, not stopped; a scope line, loan column or file name is stopped."""
        other, exact = named_other(_norm(label))
        return other if other and (exact or loose) else None

    sources = ([("the report's title", title, False), ("the report's name", named, False)]
               + [("the report's Property/Class line", x, True) for x in scope]
               + [("the loan/CapEx file's Property column", x, True) for x in extras_props]
               + [("the loan/CapEx file's name", extras_file, True)])
    for where, label, loose in sources:
        other = owner(label, loose)
        if other:
            return (f"Stopped: {where} says \"{label}\", which is {other} in your profile, but this review is for "
                    f"\"{chosen}\". Nothing was checked or saved. Use the files for {chosen}, or run the reader again "
                    f"with --property \"{other}\" if this is really {other}.")
    # Any other header or footer line that names another profile property, unless a Property/Class line already says
    # this one. A line that only contains the name (a mailing address, say) is asked about, not stopped.
    header = [str(x).strip() for x in prop.get("headerLines") or [] if str(x).strip()]
    # A line that is exactly another property's name stops even when a Property/Class line says this one: the
    # report contradicts itself. One that only contains it is asked about only without that line.
    scope_is_mine = any(is_mine(_norm(x)) for x in scope)
    if True:
        # A line that is another property's name stops before one that only contains it is asked about.
        for label in sorted(header, key=lambda x: not named_other(_norm(x))[1]):
            other, exact = named_other(_norm(label))
            if scope_is_mine and not exact:
                continue
            # A line that is exactly another property's name can't be confirmed away.
            if other and (exact or _norm(label) not in confirmed):
                if exact:
                    return (f"Stopped: a line at the top or bottom of the report says \"{label}\", which is {other} in your "
                            f"profile, but this review is for \"{chosen}\". Nothing was checked or saved. Use the files for "
                            f"{chosen}, or run the reader again with --property \"{other}\" if this is really {other}.")
                return (f"Which property is this for? Ask the student once: \"This report also says {label}, which looks like "
                        f"{other}. Is it really for {chosen}?\" If yes, run again with --confirm-title \"{label}\". If no, run "
                        "the reader with the right --property.")
    # A title or scope line that names nothing in the profile: ask once. --profile-property on a report read under
    # its own title is already the student's explicit match.
    scoped_to_me = any(is_mine(_norm(x)) for x in scope) or any(same(_norm(x), chosen) for x in header)
    # A loan file with no Property column, when the profile has more than one property, could be any of them.
    # A file name that names this property answers it.
    def names_me(filename):
        words = extra_words(_norm(re.sub(r"(19|20)\d\d([-_. ]\d{1,2}(?!\d)){0,2}", " ", filename)))
        return words is not None and not words - FILE_WORDS

    own_company = re.sub(r"( (llc|inc|lp|llp|ltd|co|corp|company|trust))+$", "", _norm(me.get("entity")))
    unlabeled_file = (len(props) > 1 and extras_file and not extras_props
                      and not names_me(extras_file)
                      and not (own_company and not shared_entity and _contains(_norm(extras_file), own_company)))
    unknown = [x for x in ([title] if not (scoped_to_me and _norm(title) == shared_entity) else []) + scope + extras_props
               + ([extras_file] if unlabeled_file else [])
               # With two or more properties, a report that names no company or property can't show whose it
               # is: ask.
               # A Baselane export prints no property at all, so it's asked about even with one property.
               + ([NO_TITLE] if (len(props) > 1 or prop.get("unlabeledExport")) and not title and not scope else [])
               if x and not is_mine(_norm(x)) and not (matched_by_student and _norm(named) == _norm(x) and _norm(x) != shared_entity)]
    for label in unknown:
        if _norm(label) in confirmed:
            continue
        hint = next((str(p.get("name")).strip() for p in props if _contains(_norm(label), _norm(p.get("name")))
                     and _norm(p.get("name")) != _norm(chosen)), None)
        if label == NO_TITLE:
            question = f"This report doesn't name a company or property. Is it for {chosen}?"
            keep = (f" Baselane's export never prints the property, so ask this each month and check it was filtered to {chosen}."
                    if prop.get("unlabeledExport") else
                    " To skip this next month, run the report with the company name showing in its header, or "
                    f"filtered by Class for {chosen}.")
        elif label == extras_file and unlabeled_file:
            question = f"The loan and CapEx file {label} doesn't say which property it's for. Is it for {chosen}?"
            keep = (f" To skip this next month, name the file with the property, like \"{chosen} loan.csv\".")
        elif shared_entity and _norm(label) == shared_entity:
            question = (f"This report is for {label}, which owns more than one of your properties. Was it run for "
                        f"{chosen} only?")
            keep = (" Don't add it to reportNames: it's asked each month, unless the report is run filtered by "
                    f"Class so its top lines name {chosen}.")
        else:
            # What else the report's top lines say ("Profit and Loss by Month - Morgan") helps the student answer.
            also = [x for x in header if label == title and not re.search(r"profit|loss|\b(19|20)\d\d\b|basis", x, re.I)][:2]
            question = (f"This report says {label}, which looks like {hint}. Is it really for {chosen}?" if hint else
                        f"This says {label}{' and ' + ' and '.join(also) if also else ''}. Is it for {chosen}?")
            keep = (f" Add \"{label}\" to {chosen}'s reportNames in the Portfolio Profile (with their yes) so it "
                    "isn't asked next month.")
        others = [x for x in unknown if x != label and _norm(x) not in confirmed]
        # One question per turn for a beginner: the rest come after this answer.
        more = (" After their answer, ask about " + ", ".join(f"\"{x}\"" for x in others) + ", one at a time; each yes "
                "is its own --confirm-title.") if others else ""
        return (f"Which property is this for? Ask the student once: \"{question}\" If yes, run again with "
                f"--confirm-title \"{label}\".{keep}{more} If no, run the reader with the right --property.")
    if profile is not None:
        # What the student said yes to, kept with the file, property and period it was said about.
        profile["_confirmed"] = {"labels": sorted({x for x in unknown} | ({ALL_PROPERTIES} if prop.get("scopeAll") else set())),
                                 "sourceId": (result.get("source") or {}).get("id"), "property": chosen,
                                 "period": (result.get("source") or {}).get("period")}
    if unknown and profile is not None:
        profile["_titleNote"] = f"The report says \"{unknown[0]}\". You confirmed it's for {chosen}."
    return None


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows prints cp1252 by default, which breaks accented names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("reader_json")
    ap.add_argument("--profile")
    ap.add_argument("--property")
    ap.add_argument("--profile-property",
                    help="The profile's name for this property, when the student confirmed it's the same one")
    ap.add_argument("--confirm-title", action="append", default=[],
                    help="A title, Property/Class line or loan file name, exactly, that the student said is for this "
                         "property. Once per name")
    ap.add_argument("--out")
    args = ap.parse_args()
    result = json.loads(Path(args.reader_json).read_text(encoding="utf-8"))
    if result.get("status") == "Needs Review":
        sys.exit("The reader flagged problems with this report (status Needs Review). Fix those and run read_pl.py "
                 "again before running the checks.")
    if result.get("status") == "Unverified":
        print("Unverified: the report had no totals to check against, so these numbers aren't proven.")
    report_name = result["property"]["name"]
    if args.property and args.property.strip().lower() != (report_name or "").strip().lower():
        # --property names the report's own property. Matching it to a profile entry under another name is a
        # separate, explicit step, so another property's facts can't be borrowed by a typo.
        sys.exit(f"The report is for \"{report_name}\", not \"{args.property}\". If the profile lists this property "
                 "under another name, run again with --profile-property and the profile's name.")
    profile = load_profile(args.profile, report_name, args.profile_property)
    problem = identity_problem(result, args.profile, profile, args.confirm_title, bool(args.profile_property))
    if problem:
        sys.exit(problem)
    out = run(result, profile)
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8")
    t = out["totals"]
    print(f"{out['property']} | {out['period']} | status: {out['status']}")
    print(f"NOI {money(t['noi'])} | Net income (NOI less interest) {money(t['netIncome'])} | "
          f"Operating CF {money(t['operatingCashFlow'])} "
          f"| Net CF {money(t['netCashFlow'])}")
    five = out["fiveQuestions"]["madeMoney"]
    if five["lastMonthNetIncome"] is not None:
        last_cf = five["lastMonthNetCashFlow"]
        print(f"THIS MONTH ({out['period'][-7:]}): Net income {money(five['lastMonthNetIncome'])} | "
              f"Net CF {money(last_cf) if last_cf is not None else 'needs input'}")
    so_far = out["cashFlow"].get("soFar")
    if so_far:
        print(f"  CASH FLOW {money(so_far['total'])}, with info missing. Not counted: "
              + ("; ".join(so_far["missing"]) or "nothing") + "." + (f" {so_far['basis']}" if so_far["basis"] else ""))
    for f in out["findings"]:
        print(f"  {f['id']} [{f['pattern']}] {f['what']}")
    for g in out["goodNews"]:
        print(f"  GOOD {g['what']} {g['note']}")
    for r in out["ratios"]:
        extra = "".join(f" | {k} {r[k]:.0%}" for k in ("underwrote", "agreement") if k in r)
        print(f"  RATIO {r['line']}: {r['pctOfIncome']:.1%}{extra}{' | FLAG' if r['flag'] else ''}")
    for k, v in out["threeTests"].items():
        if v["year"] is None:
            print(f"  TEST {k}: needs input (missing {', '.join(v.get('needsInput', []))})")
            continue
        print(f"  TEST {k}: {'pass' if v['year'] else 'FAIL'} for the year; months failed: {', '.join(v['monthsFailed']) or 'none'}")
    for s in out["notes"] + out["trendSignals"]:
        print(f"  NOTE {s}")


if __name__ == "__main__":
    main()
