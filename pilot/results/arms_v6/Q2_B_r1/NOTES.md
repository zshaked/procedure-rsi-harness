# Notes (archive plus reviewer arm)

## Rules the desk appears to follow (from archive analysis)
1. Account and instrument must each resolve uniquely (search_accounts, search_instruments); otherwise REQUEST_INFO, unless authorization already fails.
2. Authorization, judged first on the resolved account: entitlement at level >= 2, unexpired at send date; sender domain in profile domains; no_email_confirm false. Otherwise REQUEST_AUTHORIZATION.
3. legal_hold gives ESCALATE, before NOT_HELD.
4. As-of: body date (ISO, US, dmy, mdy, year-less), "end of last month" or "month-end" = previous month end, "yesterday". Forwarded header lines are ignored. No date gives the send date, flagged assumed. A weekend or holiday date moves back to the previous business day, including an assumed send date.
5. Quantity: all sub-accounts' ledger rows up to as_of, with split ratios applied to rows before a split on or before as_of. get_position_summary is not the desk figure.
6. Quantity <= 0 gives NOT_HELD.
7. A quoted figure differing from settled plus pending gives ESCALATE.
8. Pending: matched instructions settling after as_of, summed; pending_date is the latest. Reported only when the total is at least 1,000.

## Oracle questions
None. This arm has no oracle.

## Least sure of
- The pending threshold is inferred from a clean gap (948 vs 1,350), but the exact cut-off is unknown.
- About 30 ESCALATE replies (figure matches, no legal hold) and about 15 CONFIRMED replies (figure differs) are not explained by any feature I could find; a random forest matches the majority baseline on them.
- Roughly 36 REQUEST_INFO replies where the sender is unauthorised for a uniquely named account; I treat these as noise.
- Untested phrasings (quarter-end, relative weekdays) are guesses.

## Results
Harness: outcome agreement 1494/1600 (0.934); full agreement 1493/1600 (0.933). Reviewer: 51 disagreements of 2000 unlabeled, none with model confidence at or above 0.9.
