# CHANGE: revisions to procedure.py after feedback review

**Pattern in the feedback.** Most disagreements (about 9 of 13) fell into five groups: (1) a stated or relative date on a weekend or market holiday, where the operator asked for clarification rather than using the prior business day; (2) requests naming no account, where the operator resolved the account from the requester's own entitlements; (3) ambiguous account names, where the operator asked for clarification only if the requester held a valid entitlement to one of the candidates, and otherwise refused; (4) pending settlements that the operator reported beyond the old 30-day window, with the latest settle date; (5) an unmatched settlement dated on or before the as-of date, which the operator escalated.

**Wrong rules in the old procedure.** Non-business dates were shifted to the previous business day. No-account requests were refused. Every ambiguous name returned REQUEST_INFO. The pending window was 30 days and the earliest date was reported. Unmatched settlements were ignored.

**How I checked.** I queried the tools for each feedback case (contacts, entitlements, candidate accounts, calendar, ledger, instructions). I checked each candidate rule against all histories and feedback rows. The 60-day pending window is the smallest value consistent with the data: 60 days is reported (Q3-0219), 81 days is not (Q3-0018).

**Changed.** Non-business stated or relative dates give REQUEST_INFO (assumed dates still roll back). No-account requests use the requester's unexpired entitlements. Ambiguous names give REQUEST_INFO only with a valid entitlement to a candidate, else REQUEST_AUTHORIZATION. Pending uses a 60-day window and the latest settle date. Unmatched settlements on or before the as-of date give ESCALATE.

**Result.** Harness full agreement stays 24/25. Feedback outcome agreement rose from 2/13 to 11/13. Still unexplained: feedback Q3-0202 and Q3-0204 (operators ESCALATE, we CONFIRM), and history Q3-0022 (probably an operator error).
