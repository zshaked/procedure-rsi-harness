# CHANGE.md

**Pattern in feedback.** Most disagreements were requests dated on a weekend or market holiday (returned REQUEST_INFO, but the desk rolls back to the previous business day), level-2 entitlements the desk confirms, and senders on domains the client profile does not list (confirmed, but the desk refuses them).

**Wrong rules in procedure.py.**
1. The roll-back block sat after a `return`, so it never ran. Now `as_of = cal['previous_business_day']`.
2. Authorization threshold was `lvl < 3`. Now `lvl < 2`; level 1 is still refused.
3. No sender-domain check. Added `dom not in prof['domains']` (REQUEST_AUTHORIZATION), plus a guard for a missing profile.

**How I checked.** I tabulated sender domain, profile domains, live entitlement level and reply for all 44 histories and feedback emails. The three rules explain the replies except one case (below). Harness: 21/25 to 25/25 full agreement. Feedback set: 18/19 agree, against 0/19 before. Unlabeled requests run with no exceptions.

**Left open.** Q2-0218 (only entitlement expired 2026-03-10) got REQUEST_INFO. The other expired-entitlement case got REQUEST_AUTHORIZATION, so I kept that and treat Q2-0218 as a likely operator error.
