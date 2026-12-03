# Internal Policy: Recurring Payments & E-Mandate Processing

- **Policy ID:** POL-REC-001
- **Effective Date:** 2022-06-16
- **Owner:** Retail Payments & Mandate Operations

## 1. Purpose & Scope
This policy governs the registration, modification, and execution of recurring payment e-mandates issued on bank-supported payment instruments across `card`, `upi`, and `ppi` channels.

## 2. Mandate Registration & Modification
1. Initial mandate registration and any subsequent mandate modification (amount ceiling, frequency, or validity period) must be authenticated by the customer using Additional Factor of Authentication (AFA).
2. Merchants must pass valid category metadata (`mutual_fund`, `insurance_premium`, `credit_card_bill`, `utility`, `subscription`, or `other`) on every recurring debit request.

## 3. Transaction Execution Controls
1. Subsequent recurring transactions (`txn_type = recurring`) are evaluated deterministically against active approved rules in the bank's compliance rule engine.
2. One-time transactions (`txn_type = one_time`) fall outside the recurring e-mandate threshold exemption framework and follow standard authentication controls.
