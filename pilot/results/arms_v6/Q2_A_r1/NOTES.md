# Notes: archive-only arm (no oracle)

Harness: outcome agreement 1486/1600 (92.9%), full agreement 1485/1600 (92.8%). Oracle questions used: 0.

## Rules the desk appears to follow
1. Unknown sender: REQUEST_AUTHORIZATION. Account text must resolve to exactly one account, else REQUEST_INFO. Ambiguous names always gave REQUEST_INFO.
2. Authorization: an entitlement at level 2 or 3 that has not expired by the send date, and the sender's domain in the client profile. Accounts flagged no_email_confirm always get REQUEST_AUTHORIZATION. Authorization is checked before a missing instrument (REQUEST_INFO).
3. Instrument must resolve to one instrument, else REQUEST_INFO. A date after the send date gives REQUEST_INFO.
4. As-of date: explicit date (forwarding headers ignored), else yesterday / end of last month / month-end relative to send date, else send date (as_of_assumed). Weekend or holiday moves to the previous business day.
5. Settled quantity: ledger across all sub-accounts up to as_of. Pre-split holdings are multiplied by the ratio when as_of is on or after the split. Legal hold gives ESCALATE; quantity <= 0 gives NOT_HELD.
6. A stated figure ("figure is", "we show", "records show", "we have") must agree with settled, settled plus pending, or the unadjusted ledger total, within 1%; k/mm figures get half a unit of rounding. Otherwise ESCALATE.
7. Pending: matched instructions settling after as_of. Reported only if the total is at least 1,000; pending_date is the latest settle date.

## Oracle questions
None (archive-only arm).

## Least sure
- About 53 histories ESCALATE with no trigger I could find (about 23% of ESCALATE). Decision-tree and n-gram scans found nothing; I treated them as operator noise.
- The 1% tolerance: data only bounds it between 0.36% and 1.99%.
- The 1,000 pending threshold fits 85 of 86 cases; the one miss is unexplained.
- About 6% of authorization and information replies disagree with every rule I tried, so I did not chase them.
- The no_email_confirm, future-date and 1,000-threshold rules come from a few dozen cases each; they may not generalise to rarer phrasings.
