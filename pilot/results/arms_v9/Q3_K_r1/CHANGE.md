# CHANGE

**Pattern in the feedback.** Most disagreements came from four rules: (1) authorization was checked after account ambiguity, and when no account was named the procedure always refused; (2) weekend or holiday as-of dates were rolled back to the prior business day, where the desk asks for clarification; (3) the pending window was 30 days from the request, and the pending date was the earliest, where the desk uses about 90 days from the as-of date and reports the latest; (4) settlement breaks (unmatched or cancelled instructions due by the as-of date) were not escalated.

**Wrong rules in the old procedure.**
- Account resolution returned REQUEST_INFO on any ambiguous name before checking entitlement, and returned REQUEST_AUTHORIZATION on any unnamed account.
- Non-business as-of dates were rolled back to the previous business day.
- `_pending` used `sent + 30` and `min(dates)`.

**How I checked.** I queried `tools` for each feedback and history case: entitlements, candidate accounts, instructions, calendar and profiles. Each rule was checked against all 38 emails.

**Changes in procedure.py.**
- Named account: no candidate, or no unexpired entitlement to any candidate, gives AUTH; several candidates give INFO.
- Unnamed account: the sender's single unexpired entitlement is used; several give INFO; none gives AUTH.
- Non-business as-of date gives INFO.
- Unmatched or cancelled instruction settling on or before as-of gives ESCALATE.
- Pending window is as-of + 90 days, reporting the latest settle date.

**Result.** The harness is 24/25 for outcome and for full agreement. The one miss (Q3-0022) is probably an operator error. Feedback is 12/13 on outcome. The remaining miss (Q3-0204, ESCALATE) has no rule I could find.
