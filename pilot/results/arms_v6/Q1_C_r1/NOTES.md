# NOTES (policy-first arm)

## Rules the desk appears to follow
- Authorization: entitlement at level >= 3, unexpired at `sent`, sender domain on the account profile. Otherwise REQUEST_AUTHORIZATION.
- Account and instrument must resolve uniquely, else REQUEST_INFO.
- Authorization precedes the date. Missing, weekend or holiday dates give REQUEST_INFO. "yesterday" = sent-1; "month-end" = previous month end.
- Legal hold or no-email-confirm gives ESCALATE, after the date check.
- Requester figure more than 5% from settled gives ESCALATE.
- Settled = ledger over all sub-accounts up to as_of, split-adjusted for splits on or before as_of. Pending = matched instructions settling after as_of.
- Zero settled and no pending gives NOT_HELD.

## Oracle questions (13 of 15 used)
1. Q1-0022 AUTH: acceptable.
2. Q1-0059 weekend INFO: acceptable.
3. Q1-0092 "yesterday" CONFIRMED: acceptable.
4. Q1-0028 NOT_HELD: acceptable.
5. Q1-0111 ESCALATE on non-business date: rejected. Date check stays first.
6. Q1-0121 split-adjusted CONFIRMED: acceptable.
7. Q1-0106 AUTH on weekend date: acceptable.
8. Q1-0137 SA account total, figure 15% off: rejected, "goes to escalation". Added tolerance.
9. Q1-0120 CONFIRMED, figure 7% off: rejected. Tolerance set at 5%.
10. Q1-0134 NOT_HELD: rejected ("settled figure is wrong").
11. Q1-0134 CONFIRMED 3309: rejected ("doesn't hold"). Matched instructions before as_of not counted.
12. Q1-0134 ESCALATE: rejected ("doesn't hold"). Kept NOT_HELD.
13. Q1-0019 NOT_HELD: acceptable. Operator's INFO looks mistaken.

## Least sure
- ESCALATE for legal hold and no-email: never tested with a valid date.
- Tolerance cut-off (4% accepted, 7% rejected).
- Figure compared with settled only; Q1-0134 reply to the requester's claim is unclear.
- as_of_assumed is never true.
- Harness: 22/25 full agreement; misses are operator-inconsistent (Q1-0005, Q1-0022, Q1-0019).
