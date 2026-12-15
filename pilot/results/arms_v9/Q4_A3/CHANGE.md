# CHANGE

**Pattern in feedback.** Most of the 15 disagreements fall into three groups. (1) Authorised-looking requests that the operator refused: gmail, yahoo and outlook senders, and senders whose domain is not on the account profile (Q4-0200, Q4-0214, Q4-0231). (2) Operators confirmed at level 2 where the procedure refused (Q4-0208, Q4-0216, Q4-0217, Q4-0224, Q4-0229, Q4-0232). (3) Weekend or holiday dates that operators rolled back to the previous business day, where the procedure returned REQUEST_INFO (Q4-0235, Q4-0246).

**Wrong rules in procedure.py.**
- The sender's domain was computed (`dom`) but never checked against the account's profile domains.
- Authorisation required level 3 (`lvl < 3`). Level 2 entitlements are confirmed in the histories (e.g. Q4-0013, Q4-0015). Level 1 is refused (Q4-0011).
- The business-day roll-back sat after an unconditional `return`, so it never ran.
- The account-ambiguity check ran before authorisation.

**Checks.** I checked each rule against the histories and the tool data for every email: sender domain against profile domains, live entitlement levels, and the calendar for each date.

**Changes.** The sender domain must match the requested account's profile; a sender matching no candidate account gets REQUEST_AUTHORIZATION, while more than one candidate gives REQUEST_INFO. Level 2 or above is sufficient. Non-business days roll back. I also widened the date and quantity parsers.

**Result.** Histories: 25/25 outcome and full agreement (was 13/25). Feedback: 14/15 outcome agreement. The remaining one, Q4-0202, has only an expired entitlement, which the procedure refuses; I judge the operator's REQUEST_INFO a likely mistake and did not special-case it. Not verified: the profile's no_email_confirm flag (ignored, since Q4-0217 was confirmed despite it) and the NOT_HELD branch, which no history exercises.
