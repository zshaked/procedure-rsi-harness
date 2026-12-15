# Notes: history-only arm (no oracle)

Oracle questions used: 0 (no oracle in this arm).
Harness: full agreement 24/25 = 0.960 (outcome agreement 24/25).

## Rules the desk appears to follow (checked in this order)
1. Unknown sender: REQUEST_AUTHORIZATION.
2. Account named by mention (name, ACC id or sub-account id). Ambiguous name: REQUEST_INFO. No account named anywhere: REQUEST_AUTHORIZATION (one history case, Q3-0024).
3. Authorization: sender has a level-3 entitlement to that account, unexpired at the sent date. Otherwise REQUEST_AUTHORIZATION. Levels 1 and 2 never got a figure.
4. Instrument unresolved: REQUEST_INFO.
5. Legal hold: ESCALATE (inferred, no clean example).
6. No-email-confirm flag: REQUEST_AUTHORIZATION (inferred, no clean example).
7. Date: first date in the body, ignoring forwarded headers. No date: sent date, as_of_assumed true. Non-business day: previous business day. Date after sent: REQUEST_INFO (inferred).
8. Settled = ledger summed over all sub-accounts up to as_of, split-adjusted only when the split date is on or before as_of. The convenience view get_position_summary (primary sub-account, day before) does not match the desk.
9. Client-quoted figure differs from settled: ESCALATE (one history case, Q3-0012).
10. Settled zero: NOT_HELD. Otherwise CONFIRMED. Pending: matched instructions settling after as_of and within 30 days of the sent date, earliest date reported.

## Least sure of
- Q3-0022 (operator said REQUEST_INFO; the rules say AUTHORIZATION). Treated as an operator mistake.
- Q3-0024 (no account named, operator said AUTHORIZATION). One example only; 7 unlabeled cases depend on it.
- Pending window: Q3-0008 (7 days after sent) pending, Q3-0018 (81 days) not. Any cutoff between 7 and 80 days fits; 30 chosen.
- Weekend and holiday handling: 71 unlabeled dates fall on non-business days. Ledger has weekend entries; I used previous business day for both the figure and as_of. Unverified.
- Figure mismatch as ESCALATE: 23 unlabeled mismatches. Only one history case supports it.
- Legal hold and no-email-confirm outcomes, and future-dated requests, have no clean history support.
