# CHANGE

**Pattern.** Most of the 11 feedback disagreements come from ordering and thresholds. Three were REQUEST_INFO on weekend as-of dates the procedure had rolled back. Two were REQUEST_AUTHORIZATION where entitlements had expired and the account name was ambiguous. Two reported pending settlements beyond 30 days, with the later pending date. Two were ESCALATE with unmatched or cancelled instructions before the as-of date. One was REQUEST_INFO with no account named and several entitlements.

**Wrong rules in procedure.py:**
1. Non-business as-of dates rolled back to the prior business day. They now give REQUEST_INFO.
2. Authorization came after account resolution. Now: any unexpired entitlement, then a current level-3 entitlement on the resolved account, then the instrument.
3. The no-account fallback counted only level-3 entitlements. It now counts all unexpired ones.
4. Pending window was 30 days. Now 60 days from the request, with the latest pending date.
5. No break check. Unmatched or cancelled instructions due on or before the as-of date now give ESCALATE.

**Checks.** Histories: 24/25 outcome and full agreement, unchanged. Feedback: outcome agreement 2/11 to 10/11 (Q3-0204 unexplained). Unlabeled: 41 outcomes changed, mostly the weekend rule.
