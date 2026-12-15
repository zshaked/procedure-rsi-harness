# Notes (archive-only arm, no oracle)

Harness: outcome 1506/1600 (94.1%), full agreement 1504/1600 (94.0%). Oracle questions used: 0.

## Rules the desk appears to follow (procedure.py)
1. Account: unique match via search_accounts (id, sub-account, name, short name; else name prefix). Ambiguous or unmatched name gives no account. Falls back to ACC-/SA- ids in the body.
2. Instrument: unique match via search_instruments; falls back to an ISIN in the body.
3. Authorization, checked first: sender has a level-3 entitlement to the account, unexpired at the sent date, and sender domain is in the client profile. Otherwise REQUEST_AUTHORIZATION. If the account is unresolved, REQUEST_INFO when the sender domain belongs to some client, else REQUEST_AUTHORIZATION.
4. REQUEST_INFO if the instrument is missing, the date is missing, the date is in the future, or the date is not a business day.
5. legal_hold gives ESCALATE.
6. Settled = ledger sum over all sub-accounts up to as_of, multiplied by any split ratio dated after the entry and on or before as_of. Zero or below gives NOT_HELD.
7. ESCALATE if the client's stated figure differs from settled by more than 5%, or settled is at least 1,000,000.
8. Otherwise CONFIRMED. Pending = matched instructions settling after as_of; pending_date is the latest such date.
9. Dates: explicit formats, "yesterday", "month-end"/"last day of last month" (from sent), and "today" (untested). Forwarded header lines are stripped first.

## Least sure of
- The 5% tolerance (CONFIRMED gaps reach 4.2%, ESCALATE gaps start at 7%).
- The 1,000,000 limit: two CONFIRMED cases sit above it (1.23m, 1.50m).
- About 5% of unauthorized requests get REQUEST_INFO with no visible pattern, and about 5% of ESCALATE cases with no figure are unexplained. I treat both as operator noise.
- Three no-date replies were CONFIRMED on the email date; 43 similar ones were REQUEST_INFO. I follow the majority.
- A few weekend as-of dates were CONFIRMED (about 5 of roughly 145).
- no_email_confirm had no visible effect and is ignored.
