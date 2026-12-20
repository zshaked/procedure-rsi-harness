# NOTES (history-only arm, no oracle)

Harness: 24/25 full agreement. The miss is Q3-0022 (operator REQUEST_INFO, mine REQUEST_AUTHORIZATION).

## Rules believed
1. Date: first date in body (forwarded headers stripped). "yesterday", "end of last month", "month-end" resolve against `sent`. No date means `sent`, as_of_assumed True.
2. Date after `sent` gives REQUEST_INFO.
3. Non-business date (per `get_calendar`) rolls back to previous business day; as_of is that day.
4. Account: exact match via `search_accounts`; zero or several hits give REQUEST_INFO. No account text: use an ACC id in body, else sender's sole current entitlement.
5. Sender needs a level-3 entitlement to the account, unexpired at `sent`; else REQUEST_AUTHORIZATION (checked before instrument).
6. Instrument: one hit required (ISIN in body as fallback); else REQUEST_INFO.
7. no_email_confirm gives REQUEST_AUTHORIZATION; legal_hold gives ESCALATE.
8. Settled = ledger sum over all sub-accounts, date <= as_of, pre-split quantities multiplied by ratio when split <= as_of. Negative gives ESCALATE; zero gives NOT_HELD.
9. Client-stated quantity differing from settled gives ESCALATE.
10. Pending: matched instructions settling in (as_of, sent+30 days]; reported on CONFIRMED only.

## Oracle questions
None (no oracle in this arm).

## Least sure of
- Weekend roll-back (rule 3) versus REQUEST_INFO. Rests on the as_of wording and the calendar tool; Q3-0022 is the only history against it. Affects about 70 of 175 unlabeled requests.
- Pending window: 30 days is a guess; histories allow 7 to 80.
- Legal hold as ESCALATE: no history case.
- Missing account from sole entitlement: Q3-0024 only.
- Future-dated requests as REQUEST_INFO: no history evidence.
- Split direction: untested by any figure.
