# CHANGE

**Pattern in feedback.** Most disagreements are rule-ordering or threshold errors, not missing cases:
- Unresolvable or ambiguous account with a sender who has no current level-2+ entitlement gets REQUEST_AUTHORIZATION, not REQUEST_INFO (Q3-0207, Q3-0231).
- A stated weekend or holiday date gets REQUEST_INFO (Q3-0201, Q3-0218, Q3-0222).
- No account named, and the sender holds several entitlements, gets REQUEST_INFO rather than an inferred account (Q3-0206).
- Pending settlements: 60-day window from the request, not 30 days; pending date is the latest settle date (Q3-0219, Q3-0213).
- An unmatched settlement already due by the as-of date is a break and gets ESCALATE (Q3-0237).

**Wrong rules in procedure.py.** Authorization ran after account resolution; weekend dates were rolled back instead of queried; account was inferred from any level-3 entitlement; pending window was 30 days and pending date was the earliest.

**Checks.** Harness on histories went from 24/25 to 25/25 full agreement (the miss, Q3-0022, is fixed by the weekend rule). Feedback outcome agreement went from 2/11 to 9/11. The procedure runs on all 175 unlabeled requests without errors.

**Changed.** Added the entitlement gate before account resolution; weekend/holiday stated dates return REQUEST_INFO; account inference requires exactly one current entitlement; pending window 60 days; pending date is the latest settle date; unmatched past-due instruction returns ESCALATE.

**Not changed.** Q3-0202 and Q3-0204 are ESCALATE with matching figures, no unmatched items and no flag. I found no rule for them and treat them as likely operator errors.

**Uncertain.** The level-2 gate threshold (level meanings are undocumented); 60 days vs two calendar months (both fit); latest-date rule rests on one case; holiday handling is untested in the histories.
