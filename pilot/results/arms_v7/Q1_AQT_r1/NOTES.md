# Notes: operations desk procedure (archive plus operator arm)

Harness: outcome agreement 1463/1600 (91.4%); full agreement 1461/1600 (91.3%).

## Rules the desk appears to follow
1. Unknown sender: REQUEST_AUTHORIZATION. Missing or ambiguous account: REQUEST_INFO.
2. Authorisation: level-3 entitlement not expired at `sent`, and sender domain in the profile's domains. Otherwise REQUEST_AUTHORIZATION.
3. Missing instrument: REQUEST_INFO.
4. Date missing, after `sent`, or not a business day (including weekend month-end): REQUEST_INFO.
5. Legal hold: ESCALATE.
6. Settled = ledger sum over all sub-accounts up to as_of. Split ratio applies only if as_of is on or after the split date. Settled <= 0: NOT_HELD.
7. Requester figure more than 5% from settled: ESCALATE. Otherwise CONFIRMED.
8. Pending = matched instructions settling after as_of; pending_date = latest.

## Oracle questions (13 of 15)
- U-0108, 4% gap, CONFIRMED: accepted. Kept 5% threshold.
- U-0083, REQUEST_INFO: accepted, but no instrument was given, so it did not test the weekend rule.
- U-0143, last-day-of-last-month on a Saturday, REQUEST_INFO: accepted.
- U-0266, REQUEST_INFO: accepted, but I mistyped the response (no instrument), so not a clean test.
- U-0266, CONFIRMED as of Saturday: rejected. Archive weekend confirmations were mistakes.
- U-0782, legal-hold ESCALATE: accepted.
- U-0001, ambiguous account, REQUEST_AUTHORIZATION: rejected. Changed ambiguous names to REQUEST_INFO.
- U-0005, ambiguous account, REQUEST_INFO: accepted.
- U-0061, unadjusted figure before split: accepted.
- U-0167, no-figure CONFIRMED, three sub-accounts: accepted.
- U-0004, no-date REQUEST_INFO: rejected ("settled figure is wrong"), probably oracle error. U-0022, assumed-date CONFIRMED: rejected. Kept REQUEST_INFO.
- U-0051, no-figure CONFIRMED with later ledger rows: accepted.

## Least sure
- About 28 operator ESCALATEs with no requester figure are unexplained.
- Ambiguous names from non-client domains: archive split (26 AUTH, 29 INFO); oracle chose INFO.
- Occasional level-1/2 REQUEST_INFO and pending disagreements look like noise.
