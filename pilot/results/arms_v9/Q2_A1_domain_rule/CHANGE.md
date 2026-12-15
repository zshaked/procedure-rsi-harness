# CHANGE: sender-domain check at the authorization gate

**Pattern in feedback.** Eight of nine feedback emails had operators reply REQUEST_AUTHORIZATION where the procedure confirmed or escalated. In each, the sender's domain is not among the domains the client profile registers for the account (`profiles[account]["domains"]`). Examples: yahoo, proton and gmail senders, and look-alikes such as brightwaterfunds.com against brightwateram.com. The contact's entitlement was live, so the check passed. The domain was computed (`dom`) but never used.

**Wrong rule.** The authorization gate checked only entitlement level and the `no_email_confirm` flag, not that the sender belongs to the client.

**Check.** Histories: 25/25 full agreement (was 24/25); the fixed history is Q2-0014, a proton.me sender previously answered NOT_HELD. Feedback: 8 of 9 match. Unlabeled: 17 requests change, all to REQUEST_AUTHORIZATION, each with an unregistered sender domain.

**Change.** In `procedure.py`, after the `no_email_confirm` check, a sender domain (case-insensitive) absent from the profile's domains now returns REQUEST_AUTHORIZATION. It sits before the missing-instrument REQUEST_INFO, a judgement with no direct history evidence.

**Residual.** Q2-0218 (operator REQUEST_INFO, procedure REQUEST_AUTHORIZATION) has an expired level-3 entitlement, conflicting with the expired level-1 case Q2-0009. I treat it as a likely operator error and did not special-case it.
