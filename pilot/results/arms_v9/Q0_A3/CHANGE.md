# CHANGE

**Pattern in the feedback.** Most of the 14 disagreements were REQUEST_AUTHORIZATION where the operator confirmed, and the senders held level-2 entitlements. Other misses were pending quantities below 1,000 that operators reported, weekend or holiday dates that operators rolled back to the previous business day, a legal-hold escalation, and an unnamed account that operators sent to authorization.

**Wrong rules in procedure.py.**
1. Authorization required level 3; level 2 is enough (level 1 is not). Changed to `lvl < 2`.
2. Pending was reported only above 1,000 units. Operators report any positive matched pending quantity. Changed to `pend > 0`.
3. The non-business-day rollback sat after a `return`, so it never ran and such requests returned REQUEST_INFO. Now it uses `previous_business_day` from `get_calendar`.
4. An unnamed account with more than one live entitlement returned REQUEST_INFO. Changed to REQUEST_AUTHORIZATION, unless exactly one live entitlement identifies the account.

**How I checked.** I compared each feedback email's reply fields with the procedure output in a scratch script. Feedback now agrees 14/14. Harness moved from 14/25 to 20/25 full agreement.

**Left unresolved.** Q0-0004, Q0-0007 and Q0-0010 are ESCALATE in the histories but CONFIRMED in my procedure. I could not find a rule that separates them from confirmed cases. Q0-0006 (ambiguous name, REQUEST_AUTHORIZATION) and Q0-0017 (no_email_confirm account, REQUEST_INFO) conflict with other rules, so they may be operator errors.
