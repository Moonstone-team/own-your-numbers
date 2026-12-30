# Portfolio Profile

One of your three history files. The companion reads it at the start of every session, and changes it only after you say yes. Keep it with the other two files in one folder called **Own Your Numbers History** (on your computer or in Google Drive), or in your Claude Code folder.

## About me

- **Track:** [setup / reset / skill]
- **Software:** [ ]
- **Reading a P&L:** [new to it / somewhat / very comfortable]
- **Books kept by:** [me / bookkeeper / property manager]
- **Close date:** [day of month]
- **Review day:** [ ]
- **Goal right now:** [ ]
- **Freedom number (per month):** lean [ ], mid [ ], fat [ ]
- **Reserves:** operating [ ], reserve [ ], target [ ]
- **Thresholds I changed from the defaults:** [none]

## Properties

### [Nickname] ([entity])

- **Basics:** [type], [units] units, [LTR/STR/MTR]
- **Escrowed:** [yes/no]
- **Loan:** [yes/no]
- **Does the loan cover another property too?** [no / yes, with [property], divided [how]]
- **Management:** [ ]% (or self-managed)
- **Who pays what:** I pay [water, trash ...]
- **What I underwrote:** repairs [ ]%, utilities [ ]%, management [ ]%, vacancy [ ]%

## Data (the companion reads this block; keep it in sync with the notes above)

```json
{
  "reserves": {"operating": null, "reserve": null, "target": null},
  "freedom": {"lean": null, "mid": null, "fat": null},
  "properties": [
    {
      "name": "",
      "entity": "",
      "type": "",
      "units": 1,
      "strategy": "unknown",
      "expectedRent": null,
      "mgmtAgreement": null,
      "escrowed": null,
      "loan": null,
      "sharedLoan": null,
      "underwriting": {},
      "expectedItems": []
    }
  ]
}
```
