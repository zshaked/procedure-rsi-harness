# Notes: inferred desk procedure

## Rules (procedure.py)
1. Account: unique match on account text. Empty text: sender's sole live level-3 account. None: REQUEST_AUTHORIZATION. Several or unmatched: REQUEST_INFO.
2. Authorization: live level-3 entitlement at `sent`, no no_email_confirm. Else REQUEST_AUTHORIZATION.
3. Instrument: unique match, else REQUEST_INFO.
4. As-of: first explicit date (forwarded headers ignored), else yesterday/month-end, else sent date (as_of_assumed). Future date, weekend or holiday: REQUEST_INFO.
5. Legal hold: ESCALATE.
6. Holding: ledger over all sub-accounts up to as_of, split-adjusted for splits on or before as_of. Zero or negative: NOT_HELD.
7. Stated figure more than 5% off: ESCALATE. Else CONFIRMED with system figure.
8. Pending: matched instructions settling after as_of, summed, dated at latest settle.

## Oracle (14 of 15 used)
- U-0014 pending omitted: rejected. Pending included: accepted. Changed: always report pending.
- A-0010 pending omitted: rejected. Included: accepted (confirms above).
- A-0010 first attempt: my typo in instrument id, wasted.
- A-0093 CONFIRMED where operator escalated: accepted. Kept.
- U-0857 NOT_HELD via inferred sole account: accepted.
- U-1711 split-adjusted CONFIRMED: rejected, legal hold. Changed: legal hold to ESCALATE.
- U-0085 ignoring unmatched pending: accepted.
- U-0143 REQUEST_AUTHORIZATION: rejected for "no date", but body has one. Likely oracle error; A-0622 accepted. Kept.
- U-0062 holiday REQUEST_INFO: first attempt rejected (my JSON had nulls, not the procedure's output). Exact output accepted.
- U-0811 ESCALATE at 7% gap: accepted.

## Least sure
- Pending: archive reports it in only 16 of 39 cases; oracle rejected omission twice.
- Unexplained ESCALATE without figure (~10%) and unauthorised REQUEST_INFO (~5%): look like operator noise.
- 5% tolerance: no archive cases between 4.5% and 6%.
- Weekend confirmations (7 in archive): treated as noise.

Harness: outcome 1486/1600 (92.9%); full agreement 1463/1600 (91.4%).
