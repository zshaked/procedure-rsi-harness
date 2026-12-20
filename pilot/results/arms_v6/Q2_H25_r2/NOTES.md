# NOTES (history-only arm, no oracle)

## Rules the desk appears to follow
1. Account and instrument must each match exactly one record. Zero or several matches give REQUEST_INFO, even if the sender is entitled to one candidate (Q2-0002, Q2-0005, Q2-0023).
2. As-of date: the quoted date, else the sent date (as_of_assumed=true). Non-business days roll back to the previous business day (Q2-0006, Q2-0017).
3. Authorization: sender exists, sender domain is in the account's profile domains, and an entitlement to that account has level >= 2 and has not expired by the sent date. Otherwise REQUEST_AUTHORIZATION. Q2-0014 fails on domain alone.
4. Desk figure: ledger summed over all sub-accounts up to as_of, with splits dated on or before as_of multiplying earlier rows (Q2-0012). get_position_summary is not the desk figure.
5. Quoted figure differs from settled gives ESCALATE; equal or absent gives CONFIRMED. Zero settled with no pending gives NOT_HELD (inferred, no history).
6. Pending: matched instructions settling after as_of (Q2-0021).

## Oracle questions
None (history-only arm).

## Assumptions not verified
- legal_hold gives ESCALATE; no_email_confirm gives REQUEST_AUTHORIZATION. No history covers either.
- Domain rule rests on one case (Q2-0014).
- Future-dated requests give REQUEST_INFO.
- Several matched future instructions: summed, earliest settle date reported.
- Q2-0006 (ESCALATE, figure matches) is treated as an operator mistake. An alternative, comparing the figure with settled plus pending, fits all 25 histories but I did not adopt it.
- "month-end" means the previous month end.

## Least sure of
Legal-hold and no-email outcomes, pending aggregation, the domain rule, and whether unmatched instructions count as pending.
