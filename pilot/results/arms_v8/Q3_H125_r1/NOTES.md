# Notes: rules inferred from history (History-only arm)

Harness: outcome 112/125, full agreement 112/125 (0.896).

## Rules the desk appears to follow
1. Unknown sender: REQUEST_AUTHORIZATION.
2. Account: a named account must match exactly one account (name, short name, ACC or SA id). No match: REQUEST_INFO. Several matches: REQUEST_INFO if the sender is linked to one of them, otherwise REQUEST_AUTHORIZATION. No account named: the sender's single live entitlement; none live: REQUEST_AUTHORIZATION; several: REQUEST_INFO.
3. Authorization: a live (not expired at the email date) level-3 entitlement to that account. Otherwise REQUEST_AUTHORIZATION. Levels 1 and 2 never got a confirmation.
4. Instrument not named or not resolvable: REQUEST_INFO.
5. Date: explicit date, "yesterday", "end of last month" and "month-end" (previous month end), or the email date with as_of_assumed. A non-business day or a future date gives REQUEST_INFO. No level-3 history reply was confirmed on a non-business day.
6. no_email_confirm accounts: REQUEST_AUTHORIZATION.
7. Position: ledger summed over all sub-accounts up to the as-of date. Splits on or before that date multiply earlier entries. Zero gives NOT_HELD.
8. Pending: matched instructions settling after the as-of date, reported as their sum with the latest settle date.
9. A quoted figure that differs from the settled figure gives ESCALATE.
10. Legal hold gives ESCALATE (inferred, no history case).

## Least sure
- Pending threshold (1,000 units) is a guess. Reported pendings were 26,684 and up; unreported were 802 and below.
- Legal-hold outcome is untested.
- Four ESCALATE replies with no quoted mismatch (0202, 0204, 0237, 0252) are unexplained. Case 0271 was confirmed despite a quoted mismatch.
- Six level-2 or ambiguous cases answered REQUEST_INFO where I predict REQUEST_AUTHORIZATION (0022, 0259, 0268, 0279, 0288, 0294). No separator found; possibly operator noise.
- Expiry is tested against the email date, not the as-of date.
- get_position_summary is a trap: primary sub-account only, one day earlier. Not used.
