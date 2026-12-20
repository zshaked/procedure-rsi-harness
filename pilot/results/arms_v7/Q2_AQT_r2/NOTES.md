# Notes: inferred desk procedure

## Rules
- Account: one match on ID, sub-account, name or short name; else REQUEST_INFO.
- Authorisation (before instrument check): level 2+ entitlement not expired at send date, sender domain in client domains, no no_email_confirm. Else REQUEST_AUTHORIZATION.
- Stated date after send: REQUEST_INFO. Instrument unresolved: REQUEST_INFO.
- Legal hold (authorised): ESCALATE, no as-of or figures.
- As-of: explicit date, "yesterday", or month-end; no date gives send date, assumed. Weekends and holidays roll back to previous business day.
- Settled: ledger summed over all sub-accounts up to as-of, pre-split rows multiplied by split ratio when as-of is on or after the split. Settled <= 0: NOT_HELD.
- Quote differing from settled plus matched pending: ESCALATE.
- Pending: matched instructions after as-of; reported only if total >= 1,000; pending_date is the latest settle date.

## Oracle (13 of 15 used)
1. U-0301 CONFIRMED, future stated date: rejected. Changed: REQUEST_INFO.
2. U-0301 REQUEST_INFO: accepted.
3. U-1908 quote equals settled: accepted.
4. U-0313 pending 1,054 reported: accepted.
5. U-0153 "36.9k" parsed as 36,900: accepted.
6. U-0112 as-of on split date: accepted.
7. U-0571 quote mismatch ESCALATE: accepted.
8. U-0009 ambiguous account REQUEST_INFO: accepted.
9. U-0120 hold ESCALATE, future stated date: rejected, citing the date. Changed: future check uses stated date. Hold route not separately confirmed.
10. U-0130 quote equals settled plus small pending: accepted.
11. U-0011 CONFIRMED with pending, no quote: accepted.
12. U-0465 NOT_HELD, assumed date: accepted.
13. U-0904 entitlement expiring between as-of and send: accepted. Expiry checked at send date.

## Least sure
- About 49 archived ESCALATEs with no quote mismatch are unexplained.
- About 36 unauthorised senders get REQUEST_INFO, not REQUEST_AUTHORIZATION.
- Ambiguous accounts always give REQUEST_INFO, even with one entitled candidate; archive-supported, not oracle-tested.
- Harness: 1,483/1,600 full agreement (92.7%).
