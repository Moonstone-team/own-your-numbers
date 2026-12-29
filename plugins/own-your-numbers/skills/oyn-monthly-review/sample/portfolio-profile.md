# Portfolio Profile: Sample Entity LLC (demo)

This is the student's Portfolio Profile. It's one of their three history files, along with the Monthly History and the Decision & Watch Log. The companion reads it at the start of every session. It changes it only after the student says yes.

This one is a demo, built from the OILI scenario. All facts are made up for teaching.

## About me

- **Name:** Demo Student
- **Track:** Skill
- **Software:** QuickBooks Online
- **Books kept by:** a bookkeeper
- **Close date:** the 15th
- **Review day:** the 18th
- **Goal right now:** hold steady and fix leaks
- **Freedom number (per month):** lean $4,000, mid $6,500, fat $10,000
- **Reserves:** $5,000 (target $5,000)

## Properties

### Sample Property (Sample Entity LLC)

- **Basics:** single family, 1 unit, long-term rental
- **Lease:** rent was $1,123 a month, renewed May 1 at $1,200. Same tenant all year.
- **Management:** 10% of collected rent through April, renegotiated to 8% from May 1
- **Who pays what:**
  - The owner pays water, sewer, and waste removal ($61.50 a bill).
  - The tenant pays electric and gas.
- **Insurance:** one annual premium, paid in February
- **Property taxes:** about $1,250 a year, escrowed. The lender pays the county in the fall.
- **Mortgage:** fixed rate, due the first of every month
- **This year:** HVAC replaced in February for $3,204
- **What I underwrote:**
  - repairs 10%
  - utilities 5%
  - management 10%

## Data (the companion reads this block)

```json
{
  "reserves": {"operating": null, "reserve": 5000, "target": 5000},
  "freedom": {"lean": 4000, "mid": 6500, "fat": 10000},
  "properties": [
    {
      "name": "Sample Property",
      "entity": "Sample Entity LLC",
      "type": "Single",
      "units": 1,
      "strategy": "LTR",
      "expectedRent": 1200,
      "mgmtAgreement": 0.08,
      "escrowed": true,
      "loan": true,
      "underwriting": {"repairs": 0.10, "utilities": 0.05, "mgmt": 0.10},
      "expectedItems": [
        {"item": "Water", "line": "utilities", "freq": "monthly", "payer": "me", "approx": 55, "match": "water"},
        {"item": "Waste removal", "line": "utilities", "freq": "quarterly", "payer": "me", "approx": 61.5, "match": "waste|trash"},
        {"item": "Management", "line": "mgmt", "freq": "monthly", "payer": "me", "match": "management"},
        {"item": "Insurance", "line": "insurance", "freq": "annual", "payer": "me (escrow)", "approx": 984},
        {"item": "Property taxes", "line": "taxes", "freq": "annual", "payer": "me (escrow)", "approx": 1250},
        {"item": "Mortgage interest", "line": "interest", "freq": "monthly", "payer": "me", "match": "mortgage interest"}
      ]
    }
  ]
}
```
