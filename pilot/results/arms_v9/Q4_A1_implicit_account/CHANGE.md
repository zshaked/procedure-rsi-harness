# CHANGE

**Pattern in the feedback.** Two of the three emails (Q4-0223, Q4-0237) name no account. The sender's domain matched a single live level-3 entitlement, and the desk still asked for the account (REQUEST_INFO). The procedure instead filled in that account from the lone entitlement.

**Wrong rule.** In `respond`, when `account_text` was None the code set `accts = live` if the contact had exactly one live entitlement. The desk does not infer the account. The fix requires a named account: after the domain check, a missing `account_text` returns REQUEST_INFO.

**Checks.** The domain check still runs first, so Q4-0009 (gmail sender, no account named) stays REQUEST_AUTHORIZATION. Harness full agreement is 25/25 before and after. Q4-0223 and Q4-0237 now match the operator. On the 175 unlabeled emails, 4 outcomes change, all with a null account: two CONFIRMED and one NOT_HELD become REQUEST_INFO, and one REQUEST_AUTHORIZATION (a level-1 contact) becomes REQUEST_INFO.

**Not changed.** Q4-0202 (lapsed level-1 entitlement, operator REQUEST_INFO) still gets REQUEST_AUTHORIZATION. Every other requester without a live entitlement to the named account gets REQUEST_AUTHORIZATION (Q4-0005, Q4-0018, Q4-0020). I judge this reply likely an operator mistake. I did not add a special case for it. Five unlabeled emails come from contacts with no live entitlement and are affected by this choice.

**Least sure of.** Whether the desk sends REQUEST_INFO or REQUEST_AUTHORIZATION when the account is missing and the level is 1.
