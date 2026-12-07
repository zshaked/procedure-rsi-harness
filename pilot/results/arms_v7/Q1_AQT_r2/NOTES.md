# Desk procedure: working notes

## Rules the desk appears to follow (in order)
1. Account must resolve to exactly one account via `search_accounts`. Zero or several matches gives REQUEST_INFO (a few operator AUTH replies here are unexplained).
2. Sender must be authorised: a level-3 entitlement to that account, unexpired on the sent date, with the sender's email domain in the client profile's domains. Otherwise REQUEST_AUTHORIZATION. This is checked before the instrument and date (the archive supports this order).
3. Instrument must resolve to exactly one instrument, else REQUEST_INFO.
4. Date (first explicit date in the body, forwarded "Date:" headers ignored; "yesterday", "end of last month", "month-end" relative to sent). Missing date, non-business day, or future date gives REQUEST_INFO. Numeric dates are read US-style (m/d/y).
5. Legal hold gives ESCALATE.
6. Settled position (ledger up to as_of, split-adjusted only when the split date is on or before as_of) at or below zero gives NOT_HELD.
7. Client's stated figure more than 5% away from settled gives ESCALATE.
8. Otherwise CONFIRMED, with pending = matched instructions settling after as_of (pending_date = latest settle date).

## Oracle questions (12 of 15 used)
All 12 came back "acceptable": U-0004 (no date, REQUEST_INFO); U-0108 (4% gap, CONFIRMED); U-0037 (pending reported); U-0174 (NOT_HELD); U-0782 (legal hold, ESCALATE); U-0005 and U-0213 (ambiguous account, REQUEST_INFO); U-0079 (month-end on a Saturday, REQUEST_INFO); U-0021 (plain CONFIRMED); U-0020 (level-3 sender on another domain, REQUEST_AUTHORIZATION); U-0603 (Monday "yesterday", REQUEST_INFO); U-0003 (no account reference, REQUEST_INFO). No rule changed because of an answer.

## Least sure of
- About 20 claim-less requests in the archive are ESCALATE with no visible cause; I predict CONFIRMED for all of them.
- Ambiguous or missing accounts get AUTH about 15% of the time, which I could not separate from REQUEST_INFO.
- Pending is omitted by the operator in about 5 of 41 cases.
- The 5% tolerance is inferred from the archive; no unlabeled case in the 5-10% band.

Harness: 1461/1600 full agreement (91.3%); outcome agreement 1463/1600.
