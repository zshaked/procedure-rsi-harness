# Notes: revised procedure (feedback arm)

## Rules the desk appears to follow
- Requester must have an unexpired level-3 entitlement to the account, else REQUEST_AUTHORIZATION.
- Ambiguous account name: REQUEST_INFO if the requester has a live entitlement to a candidate, otherwise REQUEST_AUTHORIZATION.
- No account named: no live entitlement gives AUTH, one gives that account, several give INFO.
- A stated date that is not a business day gives REQUEST_INFO. An assumed date (none given) still rolls back to the previous business day.
- An unmatched settlement instruction settling on or before the as-of date gives ESCALATE.
- Client-quoted figure differing from the settled position gives ESCALATE.
- Pending = matched instructions settling after as-of, reported at the latest settle date.

## Changes and why
- Non-business stated dates now give INFO (feedback 0201, 0218, 0222; also consistent with histories 0019, 0017).
- Ambiguous names are checked against entitlements before giving INFO (0207, 0231 give AUTH).
- No-account requests use the requester's single live entitlement (0242, 0235, 0024), and INFO when there are several (0206).
- Pending window widened from 30 to 60 days from the request, and pending_date is the latest date (0213, 0219; histories 0018 and 0020 stay excluded).
- Added the unmatched-break ESCALATE (0237).

## Results
- Histories: 24/25 outcome and full agreement, unchanged. Remaining miss is Q3-0022 (operator INFO, procedure AUTH, requester not entitled). It conflicts with Q3-0014, which is AUTH on a similar weekend relative date, so I judged it an operator error.
- Feedback: 11/13. Q3-0202 and Q3-0204 are ESCALATE with figures that match and no unmatched items. I found no general rule for them and treated them as operator errors.

## Least sure of
- The 60-day pending window (boundary case 0219 is exactly 60 days; the data also fit a window measured from the as-of date).
- Whether assumed dates on weekends should roll back or give INFO.
- Level-2 entitlements (ambiguous name: INFO; single-account: AUTH).
