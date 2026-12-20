# CHANGE

**Pattern in feedback.** Three weekend as-of dates (Q3-0201, Q3-0218, Q3-0222) got REQUEST_INFO from the operator, but the procedure rolled the date back and decided. Q3-0219 reported a pending settlement 60 days out that the 30-day window dropped. Q3-0206, Q3-0207 and Q3-0231 turned on account resolution.

**Wrong rules in procedure.py.**
1. `_roll` moved non-business dates to the previous business day. Now they return REQUEST_INFO (history Q3-0017 and Q3-0019 agree).
2. Pending window was `sent + 30` days. Now 90 days from the as-of date: Q3-0219 (75 days) is included, Q3-0018 and Q3-0020 (107 and 129) are excluded.
3. `pending_date` was the earliest settlement. Now the latest (Q3-0213).
4. An ambiguous name returned REQUEST_INFO before the authorisation check. Now a sender with no live entitlement to a candidate gets REQUEST_AUTHORIZATION. An unnamed account with several live entitlements gets REQUEST_INFO, not a guessed account.
5. The `no_email_confirm` gate now runs before the date check.

**How checked.** Harness and feedback re-run after each change; unlabeled set runs cleanly.

**Result.** Harness 24/25, unchanged (Q3-0022 still differs). Feedback outcome 2/11 before, 8/11 after.

**Not fixed.** Q3-0202, Q3-0204 and Q3-0237 are ESCALATE replies on clean figures and flags. No rule found; likely operator errors.
