# Notes: archive plus operator arm

## Rules the desk appears to follow
1. Known contact with an unexpired level-3 entitlement to the account, and no `no_email_confirm`; otherwise REQUEST_AUTHORIZATION.
2. Several accounts matched, or none named and several live entitlements: REQUEST_INFO. With none named and one live entitlement, that account is implied.
3. Instrument must resolve uniquely; otherwise REQUEST_INFO.
4. Position date: first date after stripping forwarded `From:/Date:` headers. None gives the send date, as_of_assumed=true. "yesterday", "end of last month", "month-end" are relative to sent.
5. Weekend or market-holiday date: REQUEST_INFO, no roll-back.
6. Legal hold: ESCALATE.
7. Settled = ledger sum over all sub-accounts up to as_of, with pre-split quantities multiplied by the split ratio when the split is on or before as_of.
8. Settled <= 0: NOT_HELD.
9. Client figure more than 5% from settled: ESCALATE; otherwise CONFIRMED.
10. Pending = matched instructions settling after as_of (sum; latest date).

## Oracle questions (6 of 15 used)
- U-0654, legal-hold CONFIRMED: rejected. Added rule 6.
- A-0010, CONFIRMED with pending: accepted (operator had omitted it).
- A-0104, CONFIRMED without pending: rejected. Pending is always reported.
- A-0377, CONFIRMED at 4% mismatch: accepted (operator had escalated).
- A-0093, CONFIRMED with no client figure: accepted.
- A-0092, REQUEST_INFO on a Saturday date: accepted.

## Results
Outcome agreement 1477/1600 (92.3%). Full agreement 1454/1600 (90.9%). All 23 field-only disagreements are operator pending omissions, which the oracle sanctioned.

## Least sure of
- The 5% threshold: no archived mismatch lies between 4.6% and 6.9%.
- About 20 REQUEST_INFO versus REQUEST_AUTHORIZATION splits at levels 1 and 2 are unexplained.
- Pending uses a strict "after as_of"; no archived case settles on as_of.
- Legal hold overrides NOT_HELD (untested).
- Uncovered relative dates ("year-end") fall back to the send date.
