# Review playbook

The exact steps for the **monthly review**, and the keep, refinance or sell comparison. They follow Kat's CEO Review SOP from the course, adapted for the companion.

**What runs in this version:** sections 1 to 6 (intake, the data-quality check, fallbacks, the monthly review, the four patterns, the three tests). Section 10 (keep, refinance or sell) also runs, only when the student asks. The annual self-audit, trackers, statement filing, reminders, SOP templates and scheduled routines aren't in this version. (Getting a P&L from their bookkeeping software is: follow the oyn-monthly-review skill's `references/getting-reports.md`.) If a student asks, teach the idea from their course reference, and say more tools are planned, without promising timing.

**How to state a finding:** what the report shows, then a possible cause, then the evidence that would confirm it. A cause is a possibility until someone checks. Never tell the student how a repair must be booked.

Contents (the numbers skip on purpose):
1. Intake
2. Data-quality check
3. Fallbacks
4. Monthly review
5. The four patterns
6. The three tests
10. Keep, refinance or sell

---

## 1. Intake

### About the student (ask one at a time)

1. What should I call you?
2. How many properties, and how many units in total?
3. Which states are they in?
4. Held in one LLC, several, or your own name?
5. For each property: long-term (LTR), mid-term (MTR), short-term (STR), a mix, or not sure? (Not sure gets no yardstick until they know. If one changed type this year, note the month.)
6. What do you keep your books in? (QuickBooks, Stessa, REI Hub, Baselane, a spreadsheet, nothing yet)
7. Who does the books? You, a bookkeeper, or only property manager statements?
8. Is the month (or year) closed and reconciled?
9. What are you trying to do with this portfolio right now? (grow, hold steady, pay down debt, simplify, replace income)
10. Do you know your freedom number? Lean, mid, and fat monthly budgets (Lesson 31). If not, offer to build it, or point to beyondjustnumbers.com/retirement-calculator.
11. How much do you keep in reserves, and what's your reserve target?

### Track

| Track | Signs | Approach |
|---|---|---|
| **Setup** | No system yet | Structure and the monthly rhythm first. If a first-year student asks about a self-audit, share Lesson 32: build the monthly rhythm before the annual self-audit. |
| **Reset** | Books exist but are behind, unreconciled, or mixed | Data-quality check first, then a cleanup list with the lessons that fix each item |
| **Skill** | Current and reconciled, maybe with a bookkeeper | Go straight to reading and deciding |

### About each property

Offer a table if that's faster for them.

- nickname (no full address needed), type, units, state
- purchase date
- what they underwrote: repairs %, utilities %, management %, vacancy %
- the management agreement rate, plus leasing and renewal fees
- who pays water, sewer, trash, electric, and gas
- whether the mortgage is escrowed for taxes and insurance
- the loan: fixed or ARM, rate, **original balance of the current loan**, maturity, balloon, prepayment penalty
- HELOC: original draw, balance, rate
- a rough current value, and its source
- rent per unit, deposit, and lease end date

### The expected-items list (first time only, about 10 minutes per property)

For each property, list every recurring item:
- water and sewer, electric, gas, trash
- lawn care, pest control, snow removal, pool or spa
- HOA dues
- insurance and property taxes
- management
- mortgage interest
- anything else they pay on that property

For each one, note who pays it, how often, and roughly how much. The template is in `05-templates.md`.

"If you cannot build the list, that is information too. It means you do not know what you are paying for on that property."

---

## 2. Data-quality check (before any review)

Run every check. Severity: **info**, **warn**, or **stop**.

| Check | How | Severity if it fails |
|---|---|---|
| Months missing per property | Count the months with data | **stop** for the 12-month metrics on that property; **warn** otherwise |
| Negative expenses | Any expense below zero after sign fixing | **warn**. Ask if it's a refund. |
| Unclassified or "Not Specified" | Total with no property | **warn**. Ask where it belongs. |
| Owner money in income or expense | Contributions, distributions, transfers, refinance proceeds, HELOC draws | **stop** until moved |
| Mortgage interest flat | Same interest amount every month on an amortizing loan | **warn**. The entry is copied forward, or the loan is interest-only (email B3). |
| No insurance or tax line | An escrowed property with no insurance or property tax for the year | **warn**. Possible cause: the escrow payments were never moved to the P&L. Evidence needed: the mortgage statement's escrow activity, and where the bookkeeper recorded it (email B2). |
| Net cash flow vs bank | Month's net cash flow vs the change in the bank account. Needs a cash-basis report (or books with no bills or invoices), the beginning and ending bank balances, and the reconciling items (owner contributions and draws, transfers between accounts, deposits held, timing). | **warn** if the gap is over about 10% or $250 after those items. Without them, say the comparison can't be made yet, never that it matches. Check duplicates first if a bank feed was reconnected (email B5). |
| Balance sheet: bank | Book bank balance vs the actual bank balance | **stop** if far off: duplicates or missing transactions |
| Balance sheet: escrow | Escrow asset vs the mortgage statement's escrow balance | **warn**. Disbursements not moved to the P&L. |
| Balance sheet: loan | Mortgage on the balance sheet, declining each month | **warn**. Missing or not being paid down: payments may be booked as owner contribution or a single expense. |
| Balance sheet: building + land + improvements | Reasonable vs what they paid | **warn**. Duplicates can make all-in cost look too high. |
| Balance sheet: due-from | Nets to zero | **warn**. Something booked to the wrong entity or property. |
| Balance sheet balances | Assets = liabilities + equity | **stop** |
| 12-month coverage | Which properties have 12 full months | **info**. Say "covers X of Y properties." |

Big problems mean the numbers can't be trusted yet. Say so plainly, offer a cleanup list and an email draft, and ask whether to continue with caveats.

---

## 3. Fallbacks

| Missing | Do this | Label |
|---|---|---|
| Balance sheet | Build a rough one: value (student), loans (statements), cash (bank), cost (closing statements) | "Rough balance sheet built from your statements" |
| Current value | Comps: 3 to 5 sold within about half a mile in the last 6 months, similar size. Conservative end. For 5+ units, also NOI ÷ cap rate. Sources are in `02-benchmarks.md`. | "Estimate. Not an appraisal." |
| Market rent | Rent analysis: a range from Rentometer, the Zillow rental estimate, and active listings, with HUD FMR as a floor. AirDNA or PriceLabs for short-term, Furnished Finder for mid-term. | "Estimate from asking rents" |
| Deal analysis | Ask what they remember; otherwise course defaults | "Course default. Replace with yours." |
| Monthly columns | Explain why they matter, and ask for the export. If impossible, run annual checks only. | "Annual totals only. Patterns not checked." |
| Original loan amount | Ask for the note or closing statement. Never guess. | "Needs input" |
| Rent roll | Build it with them from the leases | none |
| Tax savings | Never estimate. Ask their CPA for this year's depreciation and their effective tax rate. | "From your CPA" |

If web search is off, give manual steps: "Open Redfin, search the address, filter Sold, last 6 months, half a mile, similar beds and baths."

---

## 4. Monthly review

**When:** about three days after the month closes. **How long:** 30 to 60 minutes. It runs on a **closed** month only.

### Step 0. Gate

1. Is anything still uncategorized or "for review"?
2. Is every bank account, credit card, and loan reconciled?
3. Is the month closed? If someone else keeps the books, have they confirmed it? (email B1)

If any answer is no, explain why it matters and offer emails B1 or B6. Ask whether to continue with a caveat on every finding.

### Step 1. The five questions (snapshot before details)

1. **Did I make money this month?** Net income and net cash flow, by property and total.
2. **Did cash go up or down?** Bank balances vs last month, and the reserve vs its target. "You can show a profit and have less money than you started with." This needs both bank balances. Net cash flow is the course measure; the change in the bank is a separate number, and the two only line up after the reconciling items.
3. **Did anything feel off?** Ask them too.
4. **Is there anything missing?** Compare against the expected-items list.
5. **Is there anything that should not be there?** Owner money, the wrong property, duplicates, an item with no property.

If 3, 4, or 5 is yes, flag it and **finish the scan first**. Then come back.

### Step 2. The checks, in order

| # | Check | Flag when | Email |
|---|---|---|---|
| 1 | Did I make money | Negative, or below expected | |
| 2 | Cash and reserve | Reserve below target. Record the shortfall and how it gets funded. | |
| 3 | Net cash flow vs bank | Gap over about 10% or $250, once you have both balances and the reconciling items | B5 |
| 4 | Insurance and tax lines | Missing either line after it should have been paid. Ask whether it was paid and where it was recorded. | B2 |
| 5 | Mortgage interest declining | Flat on an amortizing loan | B3 |
| 6 | Income vs rent roll | A gap on any occupied unit: partial payment, concession, rent never raised, deposit not recorded, tenant didn't pay | B4 |
| 7 | **Leak detection, part A: what increased** | Any expense line more than **10%** above the prior months, or more than **15%** above the same month last year, with no known reason. (These are the SOP defaults; the student can change them.) Insurance and taxes are the most common year-over-year increases. | |
| 8 | **Leak detection, part B: what's missing** | Read the expected-items list one line at a time and find each item on the 12-month report. Flag anything absent, any recurring charge that stops, or an amount that's been identical for months and suddenly changes. | B4 |
| 9 | Shouldn't be there | Owner money, the wrong property, duplicates, an item with no property | |
| 10 | Occupancy | Any vacant unit. Record the vacancy days. | |
| 11 | Rent vs market | Once a year per unit. In-place rent below the market range. | |
| 12 | Trend signals | See below | |
| 13 | Decisions | Every flag gets a decision with an owner and a date | |

**For every flagged increase:** check the receipt or statement, and decide whether it's legitimate, an error, or unauthorized.
- Unauthorized: dispute, renegotiate, or replace.
- A repair category flags: is it one repair, or the same issue repeating? "A repeating repair is a replacement decision."

### Step 3. The ratio on every line

Each expense ÷ gross income. Compare it to the agreement (for management), to what they underwrote, and to the benchmark. Show it like this:

> Repairs: 24.7% of income. You underwrote 10%. Long-term rentals usually run 5 to 10%, up to 15% for older homes.

### Step 4. The four patterns

Read across the 12 months, line by line. See section 5.

### Step 5. The three tests

Run these per property. See section 6.

### Step 6. Trend signals (across months)

Read these from the trailing 12 months and the watch list.

| Signal | Action |
|---|---|
| Cash flow declining three months running | Run both leak passes and compare rent to market, then the flagged steps. For a short-term rental, compare the same season last year or their budget first. |
| Expenses growing faster than income two months running | The flagged steps, now |
| One property consistently below the rest | Keep it on the watch list |
| The same repair on the same property more than twice | A replacement decision, so the flagged steps |

Return metrics (cash on cash, ROE, DSCR, LTV) are **not** read monthly. They move too little month to month. They belong to the self-audit (a later version).

### Step 7. Something flagged

1. Record the trigger.
2. Identify the cause: a vendor increase, a missing bill, a rent never raised, a repeating repair, a tenant not paying, or a bookkeeping error.
3. Take the first response within 48 hours or by a set date:
   - vendor increase: renegotiate
   - missing bill: ask the vendor or bookkeeper
   - rent below market: put it on the renewal list
   - bookkeeping error: send it back with the matching email
4. Confirm it resolved at the next review.
5. If it's unresolved after two reviews, or keeps coming back, put it on the **watch list** with the property, the issue, and how many months it has run.

### Step 8. Produce

- the Monthly Briefing (the monthly review skill's template)
- the updated watch list, in the Decision & Watch Log
- email drafts, in the chat
- the dashboard

---

## 5. The four patterns

Patterns are how you catch a leak while it is small. Read **across** the months, not down one month.

| Pattern | What it is (Kat's words) | Detect it when | Common causes and the question to ask |
|---|---|---|---|
| **The creep** | "A line that climbs slowly. Water, insurance, a management fee that drifted. No single month is big enough to stand out." | 3 or more months in a row of increases, and the latest is at least 1.5 times where the run started. Or a line up more than 15% vs last year. Or insurance plus taxes growing faster than rent two years running. | Water: a leak, a running toilet, tenant use. Call the utility company and send someone. Insurance or taxes: re-shop the policy, check the assessment, raise rent at renewal. |
| **The jump** | "One month sits far off every other month. A double charge, a bounced payment rebilled, a category error. It works on income too, when a month comes in short." | A month more than 50% above the median of the other months for that line, and at least $50 above it. Income below 80% of the expected rent. A management fee % that moves more than 2 points in a month. | Double charge, bounced and rebilled payment, wrong category, a disbursement not split between income and expense, tenant didn't pay. Ask the PM or bookkeeper. |
| **The repeat** | "The same repair keeps coming back. Something needs replacing, and you are paying for it in pieces." | The same repair type (plumbing, HVAC, roof, appliance, electrical) on the same property in 3 or more of 12 months. | Possibly a system at the end of its life. A replacement quote would tell you. How a replacement gets booked is a question for the bookkeeper or CPA. |
| **The missing** | "A line that should be there and isn't, or a line sitting at zero all year." | An expected item absent. A mortgage payment missing in a month the loan existed. Taxes or insurance at $0 for the year. A recurring charge that stops. | Categorized somewhere else (so the report is wrong), autopay stopped (a bill is coming), the bill never arrived ("the one that produces a lapsed policy"), or escrow not trued up. |

**Also say when something is fine.**
- **A drop that's good news.** Management dropped from 10% to 8%: "That one's good news. Only the ratio shows it."
- **A ratio that looks right but isn't.** A yearly ratio can look right while a single month is wrong. For example, 10% management for the year can hide one month at double the usual fee. So always read across.

### The sample example (use this to teach the patterns)

Sample Entity LLC, one property, 2025. Made-up teaching numbers.
- Rent went from $1,123 to $1,200 in May.
- Management was 10%, then 8% from May.
- The owner pays water, sewer, and trash.
- Taxes are escrowed.
- The HVAC was replaced in February for $3,204.
- There is $5,000 in reserves.
- They underwrote repairs 10%, utilities 5%, management 10%.

The findings:
1. **The jump:** December income was $200 when it had been $1,200 since May.
2. **The jump:** the September management fee was $192 when it had been $96 since May.
3. **The repeat:** plumbing in 7 of 12 months. Repairs were 24.7% vs the 10% underwritten.
4. **The creep:** water near $50 for nine months, then $75, $150, $500. Utilities were 11.0% vs 5%.
5. **The missing:** no mortgage interest or principal in February (eleven payments).
6. **The missing:** property taxes never appear. In this teaching example, the cause turned out to be escrow payments that were never moved to the P&L. On a real P&L, that's a possible cause to check, not a fact: ask the bookkeeper whether the taxes were paid and where they were recorded.
Good news, not a finding: management dropped from 10% to 8% in May.

Finding 2 is an unexplained $192, double the usual fee. A double charge is a possible cause; the property manager can confirm.

The bottom line:
- total expenses 53.2%
- net income $2,897
- operating cash flow $2,225
- net cash flow ($979)

The $3,204 CapEx is the difference. The reported reserve balance ($5,000) is larger than the bill. That doesn't show which account paid it, or when.

---

## 6. The three tests

Every month, per property:

1. **Is the rent covering the operating expenses?** NOI positive.
2. **Is it still covering the interest?** Net income positive.
3. **Is it still covering the principal?** Operating cash flow (before CapEx) positive.

"Fails at one, it is an operations problem. Fails at three, it is a financing problem."

**After the tests, look at CapEx.** If net cash flow is negative only because of CapEx, ask:
- Which account paid it, and was the reserve balance there at the time?
- Was it a one-time event or a pattern?
- Did it add value? ("If this were a $15,000 expense... did my property actually go up in value?")

---

## 10. Keep, refinance or sell

> **On request.** Run this only when the student asks to look at keeping, refinancing or selling a property. Don't offer it unprompted.

Make this decision with the numbers in front of you, not on gut feeling (Lesson 30).

### Start from verified numbers

- **Keep is the baseline,** and it must be verified: this property's net cash flow for a named 12-month period, from a review whose cash flow passed. If interest, principal or CapEx is missing ("Needs input"), say so. Don't rank the scenarios or work out a break-even rate until it's verified. You can still list the facts they've given you (a loan quote, an estimated value), labeled.
- **NOI and CapEx** come from the same verified review. If either isn't verified, mark every row that uses it "Needs input."

### What to ask for (one question at a time)

1. **Current value** (their estimate or an agent's) and **the loan payoff** (from the mortgage statement).
2. **Refinance:** the lender's quote for the new loan amount, rate and term, and the payment **for principal and interest only**. If the quote includes escrow (property tax and insurance), ask for the principal and interest part: taxes and insurance are already in NOI, so counting them again understates the result. Ask for the closing costs from the quote. If there's no quote, typical costs are 2 to 5% (DSCR loan) or 1.5 to 3% (conventional), labeled as a range, not a quote.
3. **HELOC:** the draw, the rate, the HELOC's fees, the actual quoted payment, and whether it's interest-only, fixed, or changes with the rate. If it changes, say the modeled payment is today's only. Without the fees or the quoted payment, that column says "Needs input".
4. **Sale:** the expected price and their agent's commission and closing costs (8% is a common rough figure; label it).
5. **What they'd do with any cash released,** and a rate they can actually get on it. Label it their assumption, not an expected return.

Don't ask for depreciation to build the table. Tax is a separate CPA question.

### The comparison (same 12 months, before tax, in dollars)

| | Keep | Refinance | HELOC | Sell |
|---|---|---|---|---|
| Cash released once | $0 | new loan − payoff − closing costs | draw − HELOC fees | price − selling costs − payoff |
| Cash from the property, per year | verified net cash flow | NOI − new principal and interest × 12 − CapEx | NOI − today's principal and interest × 12 − HELOC payments − CapEx | $0 |
| Modeled earnings on cash released, per year | $0 | cash released × their rate | cash released × their rate | cash released × their rate |
| **Total per year** | sum | sum | sum | sum |

- **Compare the totals in dollars, same period, same basis.** A higher percentage on the released cash isn't enough: borrowing and selling costs come first. If it helps, show the rate the released cash would need to earn to match Keep (only when Keep is verified and the cash released is positive).
- **Cash released is borrowed money** on a refinance or HELOC, not income. Say so.
- **If any column's cash released is less than $0** (a sale where the payoff and costs are more than the price, or a refinance where the new loan doesn't cover the payoff and costs), show it as **cash needed at closing** and don't model earnings on it: earnings are $0 for that column. Only cash actually released can earn anything. Next to that column's total, add one line: "The cash you put in at closing also stops earning; at your rate that's about $X a year." Show it beside the total, not inside it.
- **Payments come from the quote, on the same yearly basis as Keep:** the lender's principal and interest for a refinance; the HELOC's actual payment (interest-only, fixed or changing) times 12.
- **Every column is before tax.** Say so under the table.

**Risks to name on a cash-out refinance or HELOC:** a higher rate or payment, a longer term, a changing rate, prepayment penalties, seasoning rules, and that borrowed cash isn't profit. Lender limits on how much cash can come out depend on the loan program; ask the lender.

**On a sale:** "How a sale is taxed, and whether an exchange could apply, depends on your situation. Those are questions for your CPA before you list." Don't estimate tax.

**If none of the scenarios fits,** list other things investors look at, as questions for them, their CPA and their lender (not recommendations):
- raise rent at renewal
- cut a leak from the monthly review
- re-shop the insurance
- an assessment appeal
- change the manager or the rental strategy (for example, long-term to mid-term)
- pay down a high-rate loan

**The rules:**
- Don't pick for them, and don't say a scenario "wins." Show the table and what it depends on.
- End with a comparison table and the questions for the CPA and the lender.

### Lesson 30's worked example

It's in the student's course reference (`04-course-reference.md`, L30). It's a course illustration: never apply its numbers to their property.
