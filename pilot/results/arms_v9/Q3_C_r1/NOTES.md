# NOTES: rules the desk appears to follow (revised procedure, no oracle used)

1. Contact must exist. Authorization needs an unexpired level-3 entitlement to the account.
2. Account: a named account (name, short name, ID or sub-account ID) must resolve. Several matches: INFO if the requester holds an unexpired entitlement to one of them, else AUTH. No account named: the requester's unexpired entitlements decide (one account used, several INFO, none AUTH).
3. Instrument missing: INFO. Legal hold: ESCALATE. No-email-confirm: AUTH.
4. Position date: a stated or relative date (including "end of last month", "yesterday") that falls on a non-business day gives INFO. No date: the request date, or the previous business day if that is not a business day.
5. ESCALATE if a client-quoted figure differs from the settled position, or an unmatched settlement is dated on or before the as-of date.
6. Settled 0 gives NOT_HELD. Otherwise CONFIRMED with settled quantity.
7. Pending: matched instructions settling after the as-of date and within 60 days of the request; quantity summed, date is the latest settle date.

Least sure of:
- The 60-day pending window. The data only bounds it to 60 to 80 days; a calendar rule (two months, or quarter-end) also fits.
- Named account that matches nothing: currently AUTH; could be INFO.
- Non-business date with no date stated (request sent on a weekend) rolls back to the previous business day; untested.
- Unexplained ESCALATE in feedback Q3-0202 (figure matches, no breaks) and Q3-0204 (request names a sub-account); possibly operator error. I did not adopt a "sub-account named means ESCALATE" rule because 21 unlabeled requests name sub-accounts.
- History Q3-0022 (INFO by operator) conflicts with the not-entitled AUTH rule used for Q3-0010 and Q3-0014. Treated as an operator error.
- Harness full agreement 24/25; feedback outcome agreement 11/13.
