# CHANGE

**Pattern in feedback.** Most of the 15 disagreements are operator REQUEST_AUTHORIZATION where the procedure said REQUEST_INFO. Nearly all involve a sender with a live entitlement to a sibling account, not the named one, or an ambiguous account name. Two others: an empty ledger replied NOT_HELD, and a no_email_confirm account was confirmed.

**Wrong rules in procedure.py.**
1. "Entitlements exist, none to this account" returned REQUEST_INFO before the authorisation gate. Now REQUEST_AUTHORIZATION.
2. Account ambiguity was checked before authorisation. The gate now runs first over candidate accounts.
3. No ledger rows returned REQUEST_INFO. Now NOT_HELD (settled 0).
4. no_email_confirm escalated. The flag is now ignored.

**How I checked.** Harness: 24/25 falls to 22/25. Feedback: 0/15 rises to 12/15. Unlabeled: 41 RI to REQUEST_AUTHORIZATION, 3 RI to NOT_HELD, 1 ESCALATE to RI.

**Unresolved.** Q1-0005 and Q1-0022 (no entitlement to the named account, REQUEST_INFO) conflict with six AUTH replies. Q1-0019 (empty ledger, REQUEST_INFO) conflicts with Q1-0236. Feedback Q1-0208 and Q1-0223 (level below 3, REQUEST_INFO) look like operator errors. Q1-0249's 51-unit pending was not reported; I found no rule explaining that, so the procedure still reports any matched pending.
