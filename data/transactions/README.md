# Synthetic Transaction Dataset (`SYNTHETIC`)

> **IMPORTANT:** All transaction records in `synthetic.csv` are **100% SYNTHETIC** and generated algorithmically for PoC backtesting and boundary validation. No real customer, merchant, or production banking data is present in this directory.

## File
- `synthetic.csv` — 50,000 synthetic payment transactions generated deterministically with fixed seed `42`.

## Schema
| Column | Description | Allowed Values / Format |
| --- | --- | --- |
| `txn_id` | Synthetic transaction identifier | `SYNTH-000001` .. `SYNTH-050000` |
| `timestamp` | UTC timestamp (90-day synthetic window) | ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`) |
| `txn_type` | Mandate execution type | `recurring`, `one_time` |
| `amount` | Transaction amount in INR | Numeric (`> 0`) |
| `category` | Merchant category | `mutual_fund`, `insurance_premium`, `credit_card_bill`, `utility`, `subscription`, `other` |
| `channel` | Payment instrument/channel | `card`, `upi`, `ppi` |

## Deliberate Boundary Edge Cases
To test RBI e-mandate AFA threshold transitions (e.g., INR 15,000 general limit and INR 1,00,000 category limit), the dataset explicitly includes `recurring` transactions at exact boundary amounts **`15000`**, **`15001`**, **`100000`**, and **`100001`** in **every** category and channel.

## Regenerating
From the repository root:
```bash
python backend/app/backtest/generate_data.py
```
