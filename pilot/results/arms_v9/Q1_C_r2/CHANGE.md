# CHANGE

**Pattern.** Most feedback disagreements are REQUEST_AUTHORIZATION replies where v1 answered REQUEST_INFO. The account is identifiable, but the sender lacks a valid level-3 entitlement to it, or the mention is ambiguous and the sender is entitled to no candidate. Also, an empty ledger is answered NOT_HELD.

**Wrong v1 rules.** (1) "Sender entitled elsewhere -> REQUEST_INFO". (2) "No ledger rows -> REQUEST_INFO". (3) Unresolved or ambiguous account -> REQUEST_INFO regardless of the sender.

**Checks.** Tabulated candidates, entitlements, domains, business-day and ledger facts for all 40 labelled rows (scratch/table.py, amb.py, facts.py). Scored v1 and v2 with scratch/fb_eval.py.

**Changes.** Authorisation is checked per candidate account. No valid candidate gives REQUEST_AUTHORIZATION. Ambiguous with one valid candidate gives REQUEST_INFO. No candidate gives REQUEST_INFO only when the sender's domain matches a profile they are entitled to. Empty ledger gives NOT_HELD.

**Scores.** Histories: v1 24/25, v2 22/25. Feedback: v1 0/15, v2 11/15.

**Unresolved.** Histories Q1-0005, Q1-0022, Q1-0019 now disagree. Feedback Q1-0208, Q1-0223, Q1-0234, Q1-0249 still disagree.
