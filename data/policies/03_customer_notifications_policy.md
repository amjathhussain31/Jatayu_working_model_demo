# Internal Policy: Customer Notifications for Recurring Mandates

- **Policy ID:** POL-NOTIF-003
- **Effective Date:** 2022-06-16
- **Owner:** Customer Experience & Digital Channels

## 1. Pre-Debit Notification
1. For every scheduled recurring debit, the bank must send a pre-debit notification to the customer at least **24 hours** prior to the actual debit via SMS and/or registered email/push channel.
2. The pre-debit notification must state the merchant name, transaction amount, scheduled debit date, and provide a direct link/option to pause, modify, or revoke the mandate before execution.

## 2. AFA Prompt & Post-Debit Alerts
1. When a recurring transaction triggers `REQUIRE_AFA` (currently `amount > 15000` INR), the customer must be presented with an interactive AFA challenge (OTP / UPI PIN / biometric) before funds are debited.
2. Upon successful execution or decline of any recurring debit, an immediate post-transaction alert must be dispatched showing the debited amount, category, channel, and mandate reference.
