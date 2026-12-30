---
name: oyn-dashboard
description: Build the Own Your Numbers dashboard, a simplified, analytics-only version of RE Ledger, as one self-contained HTML file that opens right inside Claude. It shows the monthly table with the four patterns highlighted, net cash flow by month, ratios, the three tests, findings, data quality, and how it's calculated. Use after a monthly review ("now let me load this up so you can see it"), or when the student asks to see their dashboard or the demo.
---

# Dashboard

"Now let me load this up so you can see it."

If this is your first reply in the chat, load the **oyn-agent** skill first and start with its opening message.

**All the math lives in the template.** You only drop the reviewed data in, so the numbers can't drift between runs. Never hand-write the dashboard, and never change the template's formulas.

## Build it

1. **Have the review outputs ready** for each property: `NAME-read.json` from the reader and `NAME-findings.json` from the checks. They come from the oyn-monthly-review skill.
2. **Run:**

   ```
   python scripts/build_dashboard.py --pair NAME-read.json NAME-findings.json [--pair ...] \
     --profile portfolio-profile.md [--log decision-watch-log.md] [--first F5] \
     --next-review "Nov 18. Bring the October P&L by month and both bank balances." --out dashboard.html
   ```

   `--log` is the Decision & Watch Log as saved (the Markdown file). In a monthly review the dashboard comes after the save, not before: once the briefing is approved and the three files are saved, build it with `--log decision-watch-log.md --status Complete`. If the student asks to see it sooner, build it without `--log` and `--status`, say the watch list and decisions appear after the save, and build it again then.
   `--first` is the finding the briefing says to chase first, by its `id` in `NAME-findings.json`. After an approved briefing, always pass it, so the dashboard and the briefing say the same thing. If the briefing's first step covers two findings, pass the one it names first. With more than one property, name it: `--first "Sample Property:F5"`, once per property. Without it, the dashboard shows the finding with the highest risk.
   **More than one property:** it uses the same rules as the combined table. If it prints an `ASK` line, the totals with the loan in them say "Needs input" until the student answers. Give it the same `--loans-ok "A" "B"` (or `--loan-file-ok "A" "B"`, or `--same-numbers-ok "A" "B"`) you used for the combined table, and only for an answer they gave.
3. **Show it.** Open `dashboard.html` as an artifact, or give the student the file to open in their browser.
4. **Walk them through it,** in this order:
   1. At a Glance: the big numbers, the charts, and where the money went.
   2. Monthly Review: the highlighted cells are the four patterns. Click, tap or tab to a highlighted cell to see the finding; the Findings tab has the same detail.
   3. The one thing to chase first.
   4. Overview: the totals, the three tests, reserves, and the freedom number.
   5. Data Quality: how many totals were checked and tied out (if none could be checked, say so), and how their categories were read.
5. **Give them the file to keep.** It goes to their computer's **Downloads** folder; ask them to move it into their **Own Your Numbers History** folder with the three history files (for the sample review, the **Own Your Numbers Practice** folder instead). If Google Drive is connected, save it there only after a yes that names the folder and the file.
6. **If they want to share it** (a spouse, a partner), remind them it's for their own education: "Student education. Based on the numbers you supplied. Not verified and not for lender reliance."

## The demo

When they ask for **the demo** ("Show me the demo"): open `sample/sample-dashboard.html`. "Run the sample review" is different: that's the monthly review skill's one-property run, and its dashboard is built from that run. It's built from the course's made-up Sample Property and the 123 Maple Street example (two properties, seven findings in all). Say it's a demo with made-up numbers.

**Opening the demo proves nothing ran.** It's a prebuilt file. To show the scripts actually work in their setup, run the made-up sample instead: the reader on the monthly review skill's `sample/sample-entity-net-cash-flow-2025.csv` with `--property "Sample Property"` (that exact name, so it matches the profile) and `--no-payment 2025-02` (the sample's missed February payment), the checks with `sample/portfolio-profile.md`, then build with the same profile. That run is one property with six findings and net cash flow of ($979). Its status is **Needs Review** because of those six findings: that's the right result, not a setup problem. If you can't find the sample files, ask the student to upload the two sample files from the kit's `sample` folder. Tell the student which one they're looking at.

## What's on it

| Tab | What it shows |
|---|---|
| **At a Glance** (opens first) | Four big cards (income, operating expenses, NOI, net cash flow, with last month under each), an income vs. expenses bar chart by month, a donut chart of where the money went (each expense category with its % of income), a net cash flow chart (green in, red out), the monthly cash flow table for the last 12 months, and the one thing to chase first. No return metrics here; this is the monthly view. |
| **Monthly Review** | Every line by month, with totals, % of income, and a trend line. Creep, jump, repeat, and missing are highlighted on the exact cells. Net cash flow by month. The ratio table: actual vs what they underwrote vs the agreement vs the benchmark. |
| **Overview** | Portfolio totals (gross income, operating expenses, NOI, net income, operating and net cash flow), freedom number progress, reserves vs target, and the three tests for each property |
| **Findings & Next Steps** | The one thing to chase first, the finding cards (proof, likely causes, who to ask, source), what's fine, trend signals, decisions, the watch list, and the next review |
| **Data Quality** | The source file, period, and basis; how many totals tied out; notes; and how each account was read |
| **How it's calculated** | Every formula in plain words |

## Rules

- **The colors.** Signature red #D00138 only for the title band at the top. Everything else is ivory #FAF6F1, ink #1C1A1A and warm neutrals (#6B625E, #A89A86, #E4DAD1), with green #4A9E6F and red #C75050 kept for good and bad numbers. No navy, no pink. Colors are hard-coded hex values. Don't restyle it.
- **Blanks stay blank.** They're never zero. Anything that can't be calculated says "Needs input."
- **No outside scripts, fonts, or libraries.** It works offline.
- **Cash flow with info missing shows a number and a note.** It's called "Cash flow", never "Net cash flow", and the note says what isn't counted. The operating cash flow, the principal test and the freedom number still say "Needs input," never zero. When an amount is in doubt (a total didn't tie out, or the interest may be the whole payment), there's no cash flow number at all.
- **Private.** The student's numbers stay in their file and their account. Don't publish or share it unless they ask.
- **Unverified means unverified.** If the report had no totals to check against, the dashboard says "Unverified" and "Not verified: no report totals to check against." Say so plainly and ask for the export with totals.
- **The build refuses a mismatched pair** (a reader file and a checks file from different reports) and any number that isn't real (NaN, infinity). Re-run the review instead of forcing it.
- **The portfolio overview adds only the calendar months every property has,** and lists each property's coverage when they differ.
- **Net cash flow is the course measure, not the change in the bank.** Comparing to the bank needs both balances and the reconciling items.
- **Every tab carries the stamp** "Student education. Based on the numbers you supplied. Not verified and not for lender reliance." It makes no outside requests and uses system fonts.
- **This dashboard comes free with the course.** Call it "your dashboard", never "basic". An advanced dashboard comes later (the CERTS scorecard, a keep/refi/sell view, and the self-audit). A keep/refi/sell comparison in the chat is available now when the student asks; the visual tab isn't. Don't promise it or its timing.
