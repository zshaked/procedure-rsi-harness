# Notes: archive plus reviewer arm (no oracle used)

Harness: outcome 1467/1600, full agreement 1466/1600 (91.6%). Oracle questions: 0.

## Rules the desk appears to follow (from the archive)
1. Account: the mention must resolve to exactly one account (exact name, id or sub-account id, else unique prefix). Ambiguous or missing account gives REQUEST_INFO, even if the sender's domain points to one.
2. Authorization, checked before the instrument: no contact, no entitlement with level >= 2 that is unexpired at the sent date, or sender domain not in the account's profile gives REQUEST_AUTHORIZATION. Level 1 is never enough.
3. Instrument: must resolve to exactly one instrument, else REQUEST_INFO.
4. Date: explicit date (first one, forwarded headers stripped); "yesterday" = sent - 1; month-end / end of last month = last day of the previous month; none = sent. Non-business days roll back to the previous business day. A date after the sent date gives REQUEST_INFO.
5. Legal hold gives ESCALATE.
6. Figure: ledger summed over all sub-accounts up to as_of; split ratio applied to earlier transactions when the split is on or before as_of. Total <= 0 gives NOT_HELD.
7. A figure quoted by the client that matches neither the adjusted nor the raw total (with or without pending) gives ESCALATE.
8. Pending: matched instructions settling after as_of, summed; reported (with the latest settle date) only when the sum is at least 1,000.

## Least sure of
- About 50 archive ESCALATEs on confirm-path rows have no visible trigger; left as CONFIRMED.
- About 46 REQUEST_INFO/REQUEST_AUTHORIZATION disagreements look like noise; no feature separated them.
- The 1,000 pending threshold is fitted (observed no at 879, yes at 1,350).
- Multi-date emails (first explicit date used) and "today" are untested.
