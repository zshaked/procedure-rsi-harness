# Notes: inferred desk procedure (history-only arm)

Oracle questions used: 0.

## Rules believed
1. Account and instrument: exact match via `search_accounts` / `search_instruments` (sub-account ids, short names, old tickers, ISINs). Zero or multiple hits gives REQUEST_INFO. No date gives REQUEST_INFO.
2. Sender with no entitlement to the requested account: REQUEST_INFO (Q1-0005, Q1-0022).
3. Entitled sender failing level (<3), expiry (before sent date) or domain (not in profile domains): REQUEST_AUTHORIZATION.
4. Legal hold or no-email-confirm flag: ESCALATE. Untested in histories.
5. Date: explicit or relative to `sent`. Weekend or non-business day gives REQUEST_INFO (Q1-0013, 0017, 0021).
6. Settled = ledger rows across all sub-accounts dated on or before as_of, split-adjusted only for splits on or before as_of (Q1-0006 confirms). `get_position_summary` is not used.
7. Pending = matched instructions settling after as_of, pending_date = latest settle date. Not split-adjusted (Q1-0006 confirms).
8. No ledger row for the pair gives REQUEST_INFO. Rows with net zero at as_of give NOT_HELD.

## Least sure
- Rule 2 against Q1-0008, the one harness miss. Two operators said INFO and one said AUTH for unentitled senders. I chose INFO. If AUTH is right, about 19 unlabeled cases flip.
- Rule 8: no history shows NOT_HELD. Q1-0019 (entitled, business day, no ledger) was INFO, so "no ledger" is read as cannot-locate.
- Rule 4 and the order of ESCALATE versus date checks are guesses.
- Business days use `get_calendar`, which lists 2026 holidays only, so Dec 25 2025 counts as a business day.
- "month-end" is the last day of the sent month; "end of last month" is the last day of the prior month.

## Harness
Full agreement 24/25 (outcome 24/25). Only miss: Q1-0008.
