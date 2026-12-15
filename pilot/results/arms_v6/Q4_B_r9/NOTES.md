# Notes (archive plus reviewer arm; 0 oracle questions)

Harness: outcome agreement 1509/1600 (94.3%); full agreement 1503/1600 (93.9%).

## Rules the desk appears to follow
1. Sender must be a known contact on a client domain; public mailboxes get REQUEST_AUTHORIZATION.
2. Account from mention (ACC id, SA sub-account, exact or short name). Ambiguous or missing gives REQUEST_INFO.
3. Valid level 2+ entitlement (not expired at sent date) plus profile domain match; otherwise REQUEST_AUTHORIZATION.
4. Instrument by ticker, old ticker, name or ISIN; missing gives REQUEST_INFO.
5. Date from body (forwarded headers stripped), or yesterday / end of last month / today. Non-business day rolls back. Undated or future date gives REQUEST_INFO.
6. Legal hold gives ESCALATE.
7. Figure: ledger summed across all sub-accounts to the as-of date; splits apply only if as-of is on or after the split. Zero gives NOT_HELD.
8. Pending: matched instructions settling after as-of; pending_date is the latest.
9. Client figure more than 10% away from settled plus pending gives ESCALATE; otherwise CONFIRMED.

## Oracle questions
None.

## Least sure of
- The 10% tolerance (10% to 12% fit equally; 5% and 20% do worse).
- About 8% of matched pendings are unreported and about 3% of outcomes look like operator noise.
- Undated requests: 5 archived replies assumed the sent date, 30+ similar ones gave INFO. I follow INFO.
- Ambiguous account names: no body-based disambiguation in the archive, so INFO.
- Legal hold with a future date: untested; INFO is checked first.
- no_email_confirm shows no effect in the archive; ignored.
