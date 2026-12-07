# Notes: archive + operator arm

## Rules the desk appears to follow
1. Account and instrument mentions must each resolve to one record. Otherwise REQUEST_INFO.
2. Authorisation, checked first: level-3 entitlement to the account, unexpired at sent date, sender domain in client domains. Otherwise REQUEST_AUTHORIZATION.
3. Date: first date in body (forwarded headers stripped). Relative terms: yesterday, month-end, end of last month, previous business day. No date, future date, or non-business day: REQUEST_INFO.
4. Legal hold: ESCALATE.
5. Figure: settled ledger sum to as_of across sub-accounts, split-adjusted. Zero or negative: NOT_HELD.
6. Settled at or above 1,000,000: ESCALATE. Client figure more than 5% off ours: ESCALATE; within 5%: CONFIRMED on our figure.
7. Pending: matched instructions settling after as_of.

## Oracle questions (7 of 15 used)
- U-0782 ESCALATE (legal hold): acceptable.
- U-0004 REQUEST_INFO (no date): acceptable.
- U-0002 REQUEST_AUTHORIZATION (level 2): acceptable.
- U-0001 REQUEST_INFO (ambiguous account): acceptable.
- U-0095 ESCALATE (2% client mismatch): not acceptable, "fine to confirm with the settled position". Changed exact match to 5% tolerance; archive agrees (2-4% mostly confirmed, 7%+ mostly escalated).
- U-0005 REQUEST_INFO (ambiguous account): acceptable.
- U-0079 REQUEST_INFO (month-end on Saturday): acceptable.

## Least sure
- 5% tolerance: no archive deviations between 4% and 7%.
- 1,000,000 threshold: gap between 998,832 (confirmed) and 1,005,894 (escalated).
- Probable operator mistakes: about 16 confirmations on 7%+ mismatches; a few escalations with matching figures.
- Unauthorised senders on ambiguous accounts: AUTH and INFO split evenly.
- No-date requests: 48 INFO against 3 CONFIRMED.
- Zero holdings: NOT_HELD is the majority, not unanimous.
- Five matched pending instructions the operators did not report.

Harness: outcome 1482/1600, full agreement 1480/1600 (0.925).
