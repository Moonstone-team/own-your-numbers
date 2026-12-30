# Monthly Briefing template

Fill every [bracket]. Keep it short: the student should read it in about two minutes. Kat's voice, no em dashes.

**Check status words.** Each check uses the same words as the dashboard: **Ready** (checked and shown), **Needs input** (say which input, for example "the mortgage principal for February"), or **Didn't tie out** (say which total). Never answer a check with yes or no while it can still be waiting. A withheld number shows "Needs input" and the reason, never a number and never $0.

---

## [Month YYYY] Monthly Briefing

**Status:** [Waiting for Data / Unverified / Needs Review / Ready / Complete]
**Properties covered:** [n of n]
**Period:** [first month to last month] · **Version:** [v1, or v2 for a corrected month]
**Rental type:** [per property: LTR / MTR / STR / mix / unknown]
**Sources:** [file names, basis (cash or accrual), date read]

### Snapshot

| | This month | Last 12 months |
|---|---|---|
| Did you make money? (net income) | [$, marked "not verified" if its totals couldn't be checked, or "Needs input: [reason]"] | [same] |
| Net cash flow (the course measure). With info missing, call this row "Cash flow" | [$. With info missing: "Needs input: [what]"] | [$. With info missing: the `CASH FLOW` number from the checks, then "Missing: [what, which months]. Your real cash flow is probably lower." With no `CASH FLOW` line: "Needs input: [reason]"] |
| Did cash go up or down? | [bank change from a beginning and an ending balance, at the start and end of the same period, and the reserve vs target, or "Needs input: a beginning and an ending bank balance"] | |

**More than one property:** paste the table from `combine_properties.py` here, exactly as it printed.

**The three tests:** for each, give the result in plain words if it's Ready, or the status and what's missing.
- Rent covers operating expenses: [covers it / short in [months] / Needs input: [what] / Didn't tie out: [which total]]
- Still covers the interest: [covers it / short in [months] / Needs input: [what] / Didn't tie out: [which total]]
- Still covers the principal: [covers it / short in [months] / Needs input: [what] / Didn't tie out: [which total]]

### What changed since last month

- [the biggest movements, with numbers]
- [watch-list items that got better, worse, or resolved]

### The one thing to chase first

[The finding, why it matters most (money at stake or risk), who to ask.]

### Findings

For each one: the pattern, what the report shows with the proof, possible causes, the evidence that would confirm it, and the question to ask. A cause stays a possibility until someone confirms it.

1. **[The creep / jump / repeat / missing]: [line, property]**
   [What the report shows: months and amounts.] *Source: [report], [line].*
   Possible causes: [causes]. What would confirm it: [the statement, bill, or answer]. Ask: [question], to [who].

### What's fine

- **The win this month:** [one real win with numbers, or what held steady]
- [good news, for example: "Management dropped from 10% to 8% in May. That one's good news. Only the ratio shows it."]
- [lines in range]

### Ratios

| Line | % of income | You underwrote | Agreement | Benchmark |
|---|---|---|---|---|
| [line] | [%] | [%] | [%] | [range] |

### Watch list

| Item | Property | First seen | Months running | Status |
|---|---|---|---|---|
| [item] | [property] | [month] | [n, its own count] | [open / better / resolved] |

### Data quality

[for each area, Ready, Needs input (and which input), or Didn't tie out (and which total); missing statements, periods that don't line up, unverified assumptions, checks skipped and why]

### Decisions for you

- [a question that needs the student's decision, or a professional's]

### Next review

[Date.] Bring: [the reports and balances to collect].
Next month I'll start with: [the thread to check].

---

*Student education. Based on the numbers you supplied. Not verified and not for lender reliance.*
