# NOTES

## Rules the desk appears to follow
1. Account: one match (ID, sub-account, name, short name; exact before prefix), else REQUEST_INFO.
2. Authorisation: REQUEST_AUTHORIZATION unless the sender is a known contact on a client domain, no_email_confirm is false, and a level >= 2 entitlement has not expired by the sent date.
3. Instrument: one match (ticker, former ticker, name, ISIN), else REQUEST_INFO.
4. As-of: first explicit date, or yesterday / end of last month, else the sent date (assumed). Non-business days roll back. A date after the sent date gives REQUEST_INFO.
5. Legal hold gives ESCALATE.
6. Settled: all sub-accounts up to as_of, pre-split rows scaled by the split ratio. Settled <= 0 gives NOT_HELD.
7. A quoted figure must equal settled plus matched pending after as_of, or its pre-split equivalent; otherwise ESCALATE.
8. Pending reported at 1,000 units or more; pending_date is the latest settle date.

## Oracle questions (11 of 15 used; all acceptable, so no change)
- U-0120 future date, REQUEST_INFO.
- U-0313 pending 1,054 reported (threshold 1,000).
- U-1324 figure = settled + 72 pending, pending not reported.
- U-0153 "36.9k" = 36,900.
- U-0457 "as of yesterday", no figure, CONFIRMED.
- A-0127 history ESCALATE without figure; CONFIRMED accepted, so history treated as operator error.
- A-0064 history REQUEST_INFO without entitlement; AUTH accepted, so history treated as operator error.
- U-1735 NOT_HELD despite a quoted figure.
- U-1803 "yesterday" sent on a holiday.
- U-0996 pre-split figure after a 3:1 split.
- U-0904 entitlement expired one day before the email.

## Least sure
- About 8% of residual operator decisions look random (ESCALATE without figure, REQUEST_INFO instead of AUTH).
- Expiry exactly on the sent date is untested.
- Future-dated requests: 6 REQUEST_INFO vs 2 AUTH in history.
- Eight CONFIRMED replies quote a figure that differs from the desk figure.
