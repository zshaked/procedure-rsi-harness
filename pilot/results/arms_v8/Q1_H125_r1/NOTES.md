# NOTES (history-only arm)

Harness: outcome 113/125 (0.904), full agreement 112/125 (0.896).

## Rules the desk appears to follow (in order)
1. Sender not in contacts: REQUEST_AUTHORIZATION.
2. Account text resolves to one account: needs a live level-3 entitlement (expiry on/after sent date) and the sender's domain among the account's registered domains; otherwise REQUEST_AUTHORIZATION.
3. Account ambiguous or missing: REQUEST_AUTHORIZATION unless the sender has live level-2+ access on a domain-matched account, then REQUEST_INFO.
4. Instrument must resolve to exactly one security, else REQUEST_INFO.
5. Legal hold: ESCALATE (checked before the date).
6. Position date must be stated, not "month-end", a business day and not in the future, else REQUEST_INFO.
7. Settled = sum over all custody sub-accounts up to the date; entries before a split are multiplied when the split is on or before the date. Zero: NOT_HELD.
8. Client-quoted figure more than 5% from settled: ESCALATE.
9. Pending = matched instructions settling after the date; pending_date = latest settle date.

## Least sure of
- Ambiguous-account threshold (level 2 vs 3) and Q1-0229, Q1-0270 exceptions.
- Unique, unauthorized accounts answered REQUEST_INFO in five histories (Q1-0005, Q1-0022, Q1-0262, Q1-0290, Q1-0299); I kept AUTH as the majority.
- Zero holdings with no ledger: NOT_HELD (Q1-0236) vs REQUEST_INFO (Q1-0019). Possibly an operator slip.
- Q1-0255 ESCALATE with no client figure is unexplained; a large-position rule (above about 1m units) fits but is untested.
- Q1-0249 omits a matched 51-unit pending instruction; possibly a minimum size.
- 5% tolerance is inferred from two escalations and several confirmations.
- "month-end" with no month, and "today", are treated as missing dates; untested.
