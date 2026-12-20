# CHANGE

Pattern: most feedback disagreements were REQUEST_INFO where operators sent REQUEST_AUTHORIZATION. Senders with unregistered domains, no level-3 access, or unresolved account names fell through to INFO, because the old procedure resolved the account before checking authorisation. Other misses: one ESCALATE caused by no_email_confirm, one NOT_HELD answered as INFO, and one 51-share pending figure that operators did not report.

Wrong rules in the old procedure: domain not checked before resolution; unresolved accounts returned INFO without an entitlement check; no_email_confirm treated as a hold; empty ledger returned INFO; pending reported at any size.

Checks: I tabulated contact, entitlement level and expiry, domain match, resolution, business-day status and ledger state for every history and feedback email, tested each candidate rule against those rows, and ran the unlabeled set (no exceptions).

Changes in procedure.py: domain gate first; unresolved-account branch gated on level 3; only legal_hold escalates; no ledger records gives NOT_HELD; pending reported only at 1,000 shares or more.

Result: histories 22/25 (was 23/25); feedback outcome agreement 8/10 (was 1/10). The three history disagreements are listed in NOTES.md.
