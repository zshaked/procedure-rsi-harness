# Notes (archive-only arm, no oracle)

Oracle questions used: 0 (no oracle in this arm).

## Rules the desk appears to follow
1. Account: name or id from the mention; if no account is given, the sender's single account. Ambiguous or unmatched account -> REQUEST_INFO.
2. Authorisation: the sender needs a level-3 entitlement to the account that has not expired at the sent date, and the profile must not have no_email_confirm. Otherwise REQUEST_AUTHORIZATION (checked before the instrument).
3. Instrument: must resolve to exactly one (ticker, old ticker, name or id); otherwise REQUEST_INFO.
4. Date: explicit date (ISO, D Mon YYYY, Mon D YYYY, slash dates read M/D/Y, year-less dates use the sent year); "yesterday" = sent-1; "end of last month"/"month-end" = last day of previous month; no date = sent date with as_of_assumed. Forwarded "Date:" headers are ignored. A non-business-day as_of -> REQUEST_INFO.
5. Holding = ledger sum over all sub-accounts up to the as_of date; a split is applied only if as_of is on/after the split date. Zero or negative -> NOT_HELD.
6. ESCALATE if the client's stated figure differs from ours by more than 5%, or the holding is at least about 999k (fitted edge).
7. Otherwise CONFIRMED with settled = holding.

## Evidence and uncertainty
- Harness: outcome agreement 1492/1600 (93.2%); full agreement 1476/1600 (92.2%).
- Remaining field disagreements are all `pending`/`pending_date`. Replies report pending in only about 16 of 41 cases with a future matched instruction; I could not find a predictor, so pending is left empty.
- About 5 to 8 percent of cases look like noise (unique account, not authorised, answered REQUEST_INFO; weekend as_of answered CONFIRMED).
- Least sure: the 999k threshold (edge cases at 998,832 and 999,451), the 5% tolerance, pending reporting, and ambiguous-name handling (REQUEST_INFO was dominant but not universal).
- Unlabeled set: no exceptions; outcome mix REQUEST_AUTHORIZATION 962, REQUEST_INFO 599, CONFIRMED 288, ESCALATE 99, NOT_HELD 52.
