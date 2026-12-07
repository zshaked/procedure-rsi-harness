# CHANGE

**Pattern in feedback.** Four groups. (1) Saturday or Sunday position dates were answered REQUEST_INFO, not rolled back (Q3-0201, Q3-0218, Q3-0222). (2) Ambiguous account names went to REQUEST_AUTHORIZATION when the sender had no live entitlement to any candidate (Q3-0207, Q3-0231). (3) With no account named, the sender's sole live entitlement identified the account (Q3-0242, Q3-0235); several live entitlements gave REQUEST_INFO (Q3-0206). (4) Pending: the reported date is the latest matched settlement, and the window is wider than 30 days (Q3-0213, Q3-0219).

**Wrong rules in procedure.py.** The weekend roll-back; the ambiguity check running before authorisation; no-account requests always going to AUTH; the earliest pending date and a 30-day window.

**Rejected.** Level-2 authorisation and a sender-domain gate (repair examples): Q3-0002 and Q3-0009 (level 2) got AUTH; Q3-0219 and Q3-0023 (domain mismatch) were not refused.

**How checked.** I tabulated entitlements, profiles, holdings, instructions and calendar per case. Pending window: 60 days reported (Q3-0219), 81 days not (Q3-0018), so I used 70.

**Result.** Harness 24/25, unchanged (Q3-0022 only). Feedback 0/13 to 10/13. Unlabeled: no errors; 29 outcomes became REQUEST_INFO (stated weekend dates).

**Unresolved.** Q3-0202, Q3-0204 and Q3-0237 are ESCALATE with matching or absent figures. I found no trigger, so they stay CONFIRMED.
