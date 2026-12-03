# Internal Policy: Additional Factor of Authentication (AFA) Thresholds

- **Policy ID:** POL-AFA-002
- **Effective Date:** 2022-06-16
- **Owner:** Payments Risk & Regulatory Compliance

## 1. Current Active Rule (`EMANDATE-AFA-001` v2)
Pursuant to RBI circular `RBI/2022-23/73` dated June 16, 2022:
- All recurring e-mandate transactions (`txn_type == "recurring"`) with `amount > 15000` (INR) require Additional Factor of Authentication (`REQUIRE_AFA`).
- Recurring transactions with `amount <= 15000` (INR) may be processed without AFA (`NO_AFA`), provided an authenticated mandate is on file.
- Under the current rule version (`v2`), **no category-specific threshold exceptions** are configured.

## 2. Governance & Rule Changes
1. Changes to AFA thresholds triggered by new regulatory circulars must be drafted, validated deterministically against boundary cases, and backtested on synthetic transaction sets.
2. No rule may enter `APPROVED` status without explicit human sign-off by Compliance and Risk.
