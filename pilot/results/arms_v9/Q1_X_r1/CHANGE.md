# CHANGE

**Pattern in feedback.** Most of the 10 disagreements are authorisation outcomes. Operators sent REQUEST_AUTHORIZATION where the old procedure asked for the account, and the reverse. The sender's entitlement was on a different account, lapsed, or was level 2, or no account was named. Three further cases were a single operator reply each: a NOT_HELD with an empty ledger, a confirmation despite `no_email_confirm`, and an unreported 51-unit pending settlement.

**Wrong rules in procedure.py.**
1. With no account named, the procedure always returned REQUEST_INFO without checking the sender.
2. Account ambiguity was tested before authorisation, so ambiguous names never reached the sender check.
3. `no_email_confirm` escalated. Q1-0234 was confirmed.
4. An empty ledger returned REQUEST_INFO; Q1-0236 was NOT_HELD.

**How I checked.** I dumped entitlements, domains, flags, ledgers and instructions for every history and feedback case, and tested each rule against all 35 rows.

**Changes.** Sender authorisation now runs first, as described in the procedure's docstring. Authorisation requires a live level-3 entitlement with a registered domain, and `no_email_confirm` no longer escalates. An empty ledger now gives NOT_HELD.

**Result.** Feedback full agreement went from 0/10 to 7/10. Histories went from 23/25 to 24/25. The new history disagreement is Q1-0019, an empty ledger answered with REQUEST_INFO; I judge it an operator mistake. Q1-0005 and Q1-0022 now agree.

**Unresolved.** Q1-0208 and Q1-0223 are REQUEST_INFO at level 1 and 2; the histories show level 1 and 2 giving AUTHORIZATION. Q1-0249 is a single 51-unit pending not reported; I kept "report any matched pending". Unlabeled: no errors; 36 of 175 outcomes changed.
