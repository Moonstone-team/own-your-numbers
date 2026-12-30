#!/usr/bin/env python3
"""Put several reviewed properties in one table, with the totals added here instead of by hand.

Usage:
  python combine_properties.py A-findings.json B-findings.json [...] [--loans-ok "A" "B"] [--loan-file-ok "A" "B"] [--out all-properties.csv]

Input is the findings JSON written by review_checks.py, one per property, all for the same months. A total prints
only when every property has that number; otherwise it says "Needs input" and which property is missing it.

It also looks for one loan counted on two properties: the profile says they share a loan, or one property's interest
is the same as the other's, or double it. Then the interest, net income and cash flow totals wait for the student.
--loans-ok "A" "B" is their answer that these are separate loans, or that the interest on all of them together matches
the lender's statement. Name every property on the loan.
Principal and CapEx are checked apart from the interest: one loan file used for two properties counts its payments twice
even when the interest is divided right. --loan-file-ok "A" "B" is their answer that both properties really paid them.
One report can't be two properties' numbers, so the same file under two names stops. Two reports that show the same
amounts on every line stop too, until the student says they're two properties: --same-numbers-ok "A" "B".
--out saves the same table as a CSV for the student to keep. That file is the record: a table retyped in chat can slip.
"""
import argparse
import csv
import json
import sys
from decimal import Decimal
from pathlib import Path

COLUMNS = [("income", "Income"), ("operatingExpenses", "Operating expenses"), ("noi", "NOI"),
           ("interest", "Interest on the report"),
           ("netIncome", "Net income"), ("netCashFlow", "Net cash flow")]
LOAN_COLUMNS = {"interest", "netIncome", "netCashFlow"}


def cents(v):
    return None if v is None else Decimal(str(v)).quantize(Decimal("0.01"))


def money(v):
    if v is None:
        return "Needs input"
    return f"(${abs(v):,.2f})" if v < 0 else f"${v:,.2f}"


def key(name):
    return " ".join(str(name or "").lower().split())


def partners(shared):
    """The other properties a profile says are on this loan, as typed."""
    if isinstance(shared, dict):
        shared = shared.get("with")
    if isinstance(shared, str):
        shared = [shared]
    return [str(x).strip() for x in shared if str(x).strip()] if isinstance(shared, list) else []


def same_report(a, b):
    """"file" when two properties were read from one report (or one sheet of it), "numbers" when two reports show the
    same amounts on every line of every month they share, else "". `a` and `b` are the "source" of each review."""
    one, two = a.get("fileId") or a.get("id"), b.get("fileId") or b.get("id")
    if one and one == two:
        return "file"
    x, y = a.get("figures") or {}, b.get("figures") or {}
    both = set(x) & set(y)
    return "numbers" if both and all(x[m] == y[m] for m in both) else ""


def same_report_problem(items, okay=()):
    """What's wrong when two of these [(names, source)] came from one report, or "". `okay` holds the names the student
    said are two properties that really do have the same numbers."""
    okay = [{key(n) for n in names} for names in okay or ()]
    for i, (names_a, a) in enumerate(items):
        for names_b, b in items[i + 1:]:
            how = same_report(a, b)
            if how == "file":
                return (f"{names_a[0]} and {names_b[0]} were read from the same report. Each property needs its own, or the "
                        "same money is counted twice.")
            if how and not any(s & {key(n) for n in names_a} and s & {key(n) for n in names_b} for s in okay):
                return (f"{names_a[0]} and {names_b[0]} show the same amounts on every line. Ask: \"Is this one report "
                        "downloaded twice, or do both properties really have the same numbers?\" If it's one report, ask for the "
                        f"other property's own. If they really match, run again with --same-numbers-ok \"{names_a[0]}\" "
                        f"\"{names_b[0]}\".")
    return ""


def same_payments(a, b):
    """What two properties may both be counting: "file" when they were reviewed with one loan file, "CapEx" when any month
    has the same CapEx amount on both, and "principal" or "interest" when a loan line matches in two months, or in half
    of the months both paid one: a loan can become shared partway through the year. One month is enough when the whole
    payment, principal and interest, is the same on both. On the report or in a loan file, it's the same."""
    out = ["file"] if a["loanFile"] and a["loanFile"] == b["loanFile"] else []
    x, y = (p["source"].get("paymentFigures") or {} for p in (a, b))
    for kind, name in (("capex", "CapEx"), ("principal", "principal"), ("interest", "interest")):
        pairs = [(set(x[m].get(kind) or ()), set(y[m].get(kind) or ())) for m in set(x) & set(y)]
        pairs = [(one, two) for one, two in pairs if one and two]
        same = sum(1 for one, two in pairs if one & two)
        if same and (kind == "capex" or same > 1 or 2 * same >= len(pairs)):
            out.append(name)
    if any(all(set(x[m].get(kind) or ()) & set(y[m].get(kind) or ()) for kind in ("principal", "interest")) for m in set(x) & set(y)):
        out += [name for name in ("principal", "interest") if name not in out]  # the same whole payment, even once
    return out


def facts(d):
    """What the loan questions need from one property's findings."""
    names = [d["property"]] + ([d["profileProperty"]] if d.get("profileProperty") else [])
    return {"name": d["property"], "all": names, "names": {key(n) for n in names} - {""}, "source": d.get("source") or {},
            "loanFile": (d.get("source") or {}).get("extrasId"), "shared": d.get("sharedLoan"), "row": {}}


def settled(props, loans_ok, flag="--loans-ok"):
    """Positions of the properties each --loans-ok (or --loan-file-ok) answer names."""
    answered = []
    for names in loans_ok or ():
        spots = set()
        for name in names:
            j = next((k for k, p in enumerate(props) if key(name) in p["names"]), None)
            if j is None:
                sys.exit(f"{flag}: \"{name}\" isn't one of these properties: " + ", ".join(p["name"] for p in props) + ".")
            spots.add(j)
        answered.append(spots)
    return answered


def load(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if "totals" not in d or "checksId" not in d:
        sys.exit(f"{path} isn't a findings file from review_checks.py. Run the checks first and use that file.")
    name = d["property"]
    if d.get("readerStatus") not in ("Ready", "Waiting for Data"):
        sys.exit(f"{name}: the report's totals weren't proven (status {d.get('readerStatus')}), so it can't go in a "
                 "combined table yet.")
    if "sharedLoan" not in d:
        sys.exit(f"{name}: these findings are from an older version of the checks. Run review_checks.py again.")
    t = d["totals"]
    row = {k: cents(t.get(k)) for k, _ in COLUMNS}
    # The interest the report shows, even with some months blank (the total waits then). With none at all, it's $0 only when net income is known.
    row["interest"] = cents(d.get("interestOnReport"))
    if row["interest"] is None and row["netIncome"] is not None:
        row["interest"] = row["noi"] - row["netIncome"]
    ocf = cents(t.get("operatingCashFlow"))
    row["principal"] = row["netIncome"] - ocf if None not in (row["netIncome"], ocf) else None
    return {**facts(d), "period": d["period"], "basis": (d.get("source") or {}).get("basis"), "row": row}


def loan_questions(props, answered, files_ok=()):
    """What to ask before the loan lines can be added up. `answered` holds the sets of property positions the student
    already settled with --loans-ok, and `files_ok` the ones settled with --loan-file-ok."""
    asks, group = [], {i: {i} for i in range(len(props))}
    for i, p in enumerate(props):
        named = partners(p["shared"])
        for other in named:
            j = next((k for k, q in enumerate(props) if key(other) in q["names"]), None)
            if j is None:
                if not any(i in s for s in answered):
                    asks.append(f"{p['name']}'s loan also covers \"{other}\", which isn't in this table. Is that one of "
                                "these under another name, or a property that was left out?")
            elif j != i and group[i] is not group[j]:
                group[i] |= group[j]
                for k in group[i]:
                    group[k] = group[i]
    for i, p in enumerate(props):
        if p["shared"] and not partners(p["shared"]) and len(group[i]) == 1:
            asks.append(f"{p['name']}'s loan covers another property too. Which one?")
    # One loan, however many properties it covers, is one question with one sum.
    for members in {id(g): sorted(g) for g in group.values() if len(g) > 1}.values():
        if any(set(members) <= s for s in answered):
            continue
        names = [props[k]["name"] for k in members]
        found = [props[k]["row"]["interest"] for k in members]
        listed = ", ".join(names[:-1]) + " and " + names[-1]
        if None in found:
            asks.append(f"{listed} are on one loan, and at least one report shows no interest. What interest does the "
                        "lender's statement or Form 1098 show for that loan?")
        else:
            paid = [props[k]["row"].get("principal") for k in members]
            both = None not in paid and any(paid)
            asks.append(f"{listed} are on one loan. Their reports show {money(sum(found))} of interest together "
                        f"({' + '.join(money(v) for v in found)})"
                        + (f" and {money(sum(paid))} of principal together ({' + '.join(money(v) for v in paid)}). Do both match"
                           if both else ". Does that match") + " the lender's statement or Form 1098 for that loan?")
    for i, a in enumerate(props):
        for j in range(i + 1, len(props)):
            b = props[j]
            # Never settled by the interest: that can be divided right while the file's payments are counted twice.
            same = same_payments(a, b)
            asked = group[i] is group[j]  # the shared loan's question already adds up the principal
            paid = [x for x in same if x in ("file", "CapEx") or (x == "principal" and not asked)]
            if paid and not any({i, j} <= s for s in files_ok):
                what = "were reviewed with the same loan and CapEx file, so its payments are" if "file" in paid else \
                    f"show the same {' and '.join(paid)} amount in the same month, so it may be"
                asks.append(f"{a['name']} and {b['name']} {what} counted twice. Which property is it for? If it's one loan on both, "
                            "give each property its own file with only its share. Only if each one really paid those amounts, run again "
                            f"with --loan-file-ok \"{a['name']}\" \"{b['name']}\".")
                continue
            if group[i] is group[j] or a["shared"] is False or b["shared"] is False or any({i, j} <= s for s in answered):
                continue
            x, y = a["row"]["interest"], b["row"]["interest"]
            small, big = sorted((x or 0, y or 0))
            if small <= 0:
                if "interest" not in same:
                    continue
                how = f"{a['name']} and {b['name']} both show a loan with the same interest"
            elif big - small <= 1:
                how = f"{a['name']} and {b['name']} show the same interest ({money(big)})"
            elif abs(big - 2 * small) <= 1:
                hi, lo = (a, b) if x > y else (b, a)
                how = f"{hi['name']}'s interest ({money(big)}) is double {lo['name']}'s ({money(small)})"
            elif "interest" in same:
                how = f"{a['name']} and {b['name']} both show a loan with the same interest"
            else:
                continue
            asks.append(f"{how}. Is it one loan on both properties, or two separate loans?")
    return asks


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows prints cp1252 by default, which breaks accented names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("findings", nargs="+")
    ap.add_argument("--loans-ok", nargs="+", action="append", default=[], metavar="NAME",
                    help="The student said these properties have separate loans, or that their interest together matches "
                         "the lender's statement. Name every property on the loan")
    ap.add_argument("--loan-file-ok", nargs="+", action="append", default=[], metavar="NAME",
                    help="The student said each of these properties really paid the amounts in the loan file they share")
    ap.add_argument("--same-numbers-ok", nargs="+", action="append", default=[], metavar="NAME",
                    help="The student said these are two properties whose reports really do show the same numbers")
    ap.add_argument("--out", help="Also save the table as a CSV file")
    args = ap.parse_args()
    props = [load(p) for p in args.findings]
    if len(props) < 2:
        sys.exit("Give two or more findings files, one for each property.")
    for i, a in enumerate(props):
        for b in props[i + 1:]:
            if a["names"] & b["names"]:
                sys.exit(f"{a['name']} is in here twice. Give each property once.")
            if a["period"] != b["period"]:
                sys.exit(f"The months don't match: {a['name']} is {a['period']}, and {b['name']} is {b['period']}. "
                         "Review the same months for each property first.")
    twice = same_report_problem([(p["all"], p["source"]) for p in props], args.same_numbers_ok)
    if twice:
        sys.exit(twice)
    answered = settled(props, args.loans_ok)
    questions = loan_questions(props, answered, settled(props, args.loan_file_ok, "--loan-file-ok"))

    print(f"{len(props)} properties | {props[0]['period']}")
    print("| Property | " + " | ".join(label for _, label in COLUMNS) + " |")
    print("|---|" + "---|" * len(COLUMNS))
    for p in props:
        print(f"| {p['name']} | " + " | ".join(money(p["row"][k]) for k, _ in COLUMNS) + " |")
    total, waiting = {}, []
    for k, label in COLUMNS:
        # Some months of interest can be blank while others show, so its total waits for a complete net income too.
        gaps = [p["name"] for p in props if p["row"][k] is None or (k == "interest" and p["row"]["netIncome"] is None)]
        held = bool(questions) and k in LOAN_COLUMNS
        total[k] = None if gaps or held else sum(p["row"][k] for p in props)
        if gaps:
            waiting.append(f"{label}: waiting on {', '.join(gaps)}")
    print("| **Total** | " + " | ".join(money(total[k]) for k, _ in COLUMNS) + " |")
    if args.out:
        # A name that starts like a formula would run in a spreadsheet, so it's saved as plain text.
        safe = lambda n: "'" + n if n[:1] in "=+-@" else n  # noqa: E731
        cell = lambda v: "Needs input" if v is None else str(v)  # noqa: E731
        with open(args.out, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow([f"{props[0]['period']}"] + [label for _, label in COLUMNS])
            for p in props:
                w.writerow([safe(p["name"])] + [cell(p["row"][k]) for k, _ in COLUMNS])
            w.writerow(["Total"] + [cell(total[k]) for k, _ in COLUMNS])
            w.writerow([])
            for line in waiting + questions:
                w.writerow([safe(line)])
            w.writerow(["Student education. Based on the numbers you supplied. Not verified and not for lender reliance."])
        print(f"Saved {args.out}")
    for w in waiting:
        print(f"NEEDS INPUT {w}.")
    for q in questions:
        print(f"ASK {q}")
    if questions:
        print("NOTE The interest, net income and cash flow totals wait for that answer, so one loan isn't counted twice.")
    if len({p["basis"] for p in props}) > 1:
        print("NOTE These reports aren't all on the same basis (Cash or Accrual), so compare them with care.")


if __name__ == "__main__":
    main()
