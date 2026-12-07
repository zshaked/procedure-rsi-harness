# Notes (policy-first arm)

## Rules the desk appears to follow
1. Account text must resolve to one account, else REQUEST_INFO.
2. Authorization: sender domain on the profile, plus a live entitlement of level 2+ (expiry on or after send date), else REQUEST_AUTHORIZATION.
3. Security must resolve to one instrument, else REQUEST_INFO.
4. Legal hold (and, as a guess, no_email_confirm) on an authorized request: ESCALATE.
5. Date from body or relative phrase against sent date. Non-business days roll back to the previous business day. No date: sent date, as_of_assumed true.
6. Settled: ledger summed over all sub-accounts up to as_of; splits dated on or before as_of multiply earlier entries.
7. Pending: matched instructions settling after as_of, summed; date is the latest settle date.
8. Requester figure differing from settled: ESCALATE; matching or absent: CONFIRMED.

## Oracle questions (12 of 15 used)
1. Q2-0096, CONFIRMED on legal-hold account: unacceptable. Now ESCALATE.
2. Q2-0081, ESCALATE on unauthorized sender to legal-hold account: unacceptable. Authorization now precedes legal hold.
3. Q2-0006, CONFIRMED with matched pending: unacceptable ("number doesn't match"), though the figure equals settled. Unresolved; kept CONFIRMED.
4. Q2-0075, Saturday-dated figure CONFIRMED: acceptable.
5. Q2-0086, entitlement expiring after send: acceptable. Expiry checked at send date.
6. Q2-0025, matched pending reported, unmatched excluded: acceptable.
7. Q2-0053, "month-end" as previous month-end: acceptable.
8. Q2-0055, undated, sent on a holiday: acceptable.
9. Q2-0089, pending date earliest: unacceptable. Changed to latest.
10. Q2-0089, pending date latest: acceptable.
11. Q2-0077, MLK-holiday date rolled back: acceptable.
12. Q2-0041, REQUEST_INFO with no security, level-1 sender: unacceptable. Authorization now precedes the instrument check.

## Least sure
- Q2-0006: history and oracle both say ESCALATE; the cause is unexplained.
- no_email_confirm handling: untested.
- Level 1 insufficient: supported only by Q2-0018 and Q2-0041.
- Date and figure phrasing: covered only as seen.
