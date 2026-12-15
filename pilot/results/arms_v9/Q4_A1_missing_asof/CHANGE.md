# CHANGE

**Pattern in the feedback.** Three of the four feedback emails (Q4-0203, Q4-0207, Q4-0248) have no position date in the body. The old procedure assumed the sent date and confirmed. The operators answered REQUEST_INFO and filled in the account and instrument. Two history rows (Q4-0014, Q4-0016) show the same pattern, so five of six disagreements are this one case. The fourth feedback email (Q4-0202) comes from a sender whose only entitlement lapsed on 2026-01-14. The operator answered REQUEST_INFO with no fields filled.

**Wrong rules in procedure.py.**
1. The `as_of is None` branch set `as_of = sent` with `as_of_assumed = True`. No history row shows an assumed date, so the desk asks for one instead.
2. A known sender with no live entitlement returned REQUEST_AUTHORIZATION. The one data point for this path is Q4-0202, which got REQUEST_INFO. Unknown senders keep REQUEST_AUTHORIZATION, since there is no evidence for them.

**How I checked.** I ran harness.py on all 25 histories and checked the four feedback rows against their operator fields. I also read the 175 unlabeled emails and counted the new outcomes. Lapsed-only senders appear 5 times there.

**Changes.**
- A missing or unreadable date now returns REQUEST_INFO, with account and instrument filled when resolved.
- Lapsed-only senders return REQUEST_INFO with empty fields.
- Date parsing is case-insensitive, accepts "today", "on ...", ordinal suffixes, and "end of previous month".
- Quantity parsing is case-insensitive.

**Result.** Harness outcome and full agreement are both 25/25. The four feedback rows now match on outcome and fields.

**Least sure of.** The lapsed-sender rule rests on one row, and Q4-0202 may be an operator error. Accounts with no_email_confirm set (4 unlabeled emails) are still not handled, because no history shows what the desk does for them.
