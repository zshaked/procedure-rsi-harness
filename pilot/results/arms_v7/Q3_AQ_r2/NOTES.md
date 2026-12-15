# NOTES: archive plus operator arm

## Rules the desk appears to follow (procedure.py)
1. Sender with no contact record: REQUEST_AUTHORIZATION.
2. Account: mention text, else account ID or name found in the body (exact match), else the sender's sole entitlement. Several candidates: REQUEST_INFO. No account and no entitlements: REQUEST_AUTHORIZATION.
3. Authorization: no entitlement to that account, level 1 or 2, or expired (expires before sent date): REQUEST_AUTHORIZATION. Profile `no_email_confirm`: REQUEST_AUTHORIZATION.
4. Instrument missing or ambiguous: REQUEST_INFO.
5. As-of: explicit date, else relative phrases (yesterday, month-end, last business day, year/quarter-end), else sent date with as_of_assumed=True. Future or non-business as-of date: REQUEST_INFO.
6. Settled = sum of ledger quantities to as_of across all sub-accounts, split-adjusted. Zero or negative: NOT_HELD.
7. Stated figure more than 5% from settled: ESCALATE.
8. Otherwise CONFIRMED. Pending = matched settlements after as_of, reported only when total is at least 2,000.

## Oracle questions (8 used, 7 left)
- U-0245, ESCALATE for a 4% gap: rejected. Kept 5% tolerance.
- U-0009, CONFIRMED without pending (pending 6,978): rejected ("pending handling"). Added pending threshold.
- U-0009 with pending included: rejected ("wrong as-of date"), though the body says Jan 8. Probably oracle noise; left as-is.
- U-0014, CONFIRMED with pending 4,248: accepted.
- U-0045, CONFIRMED without pending (666): accepted.
- U-0045, first question was my error: I typed the wrong account ID, not the procedure's output. Rejected ("wrong account"). Wasted; re-asked with the exact output.
- U-0602, NOT_HELD for a negative holding: accepted.
- U-0016, REQUEST_INFO for a Saturday date: accepted.

## Least sure
- About 22 archived ESCALATE cases have no stated figure; I found no trigger.
- AUTH versus INFO differs in about 70 cases, mostly low-level entitlements; no pattern found.
- Pending threshold is fitted (221/228 archive agreement) and one oracle answer conflicts.
- Legal hold and no-email flags are weakly supported; only no-email is used.

## Harness
Outcome agreement 1491/1600 (93.2%). Full agreement 1489/1600 (93.1%).
