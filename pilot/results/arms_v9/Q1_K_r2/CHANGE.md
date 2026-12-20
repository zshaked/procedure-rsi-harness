# CHANGE

**Pattern.** 13 of 15 feedback rows are the old procedure answering REQUEST_INFO where the operator answered REQUEST_AUTHORIZATION: the sender lacked a qualifying entitlement (level 3, unexpired, domain on the profile), or the account was missing or ambiguous. Two others: a zero holding gave REQUEST_INFO instead of NOT_HELD (Q1-0236), and 51 pending units were reported where none were (Q1-0249). Q1-0234 showed no_email_confirm does not escalate.

**Wrong rules.** Authorisation ran after resolution and date checks, and unentitled senders got REQUEST_INFO. Empty ledger gave REQUEST_INFO. no_email_confirm triggered ESCALATE. Pending was reported at any size.

**Checks.** Each rule was tested against histories.jsonl, feedback.jsonl and tools.py lookups (entitlements, profile domains, ambiguous names, ledger rows).

**Changes.** Authorisation now runs first, on the sole account or on the candidates. Zero or negative settled gives NOT_HELD. ESCALATE is legal hold only. Pending is reported only at 1% or more of settled.

**Result.** Feedback agreement 0/15 to 13/15. Histories 24/25 to 21/25. Q1-0005, Q1-0010 and Q1-0022 answered INFO but fit the other no-entitlement and level-2 replies, so I treat them as operator mistakes. Q1-0019 (empty ledger, INFO) conflicts with Q1-0236 (NOT_HELD), and I chose NOT_HELD.
