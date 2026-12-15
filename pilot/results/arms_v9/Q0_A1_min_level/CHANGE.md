# CHANGE

**Pattern in feedback.** Most of the ten feedback emails were CONFIRMED or NOT_HELD replies that the old procedure turned into REQUEST_AUTHORIZATION. Each of those contacts held a level-2 entitlement on the account. The old gate required level 3.

**Wrong rules in procedure.py.**
1. The authorization gate was `lvl < 3`. The desk acts on level 2, and level 1 is still insufficient (Q0-0023 in histories).
2. With no account named, the procedure returned REQUEST_INFO whenever the sender had more than one live entitlement. Q0-0229 shows that when none of those accounts holds the named security, the desk asks for authorization.
3. `no_email_confirm` returned REQUEST_AUTHORIZATION. Q0-0017 (histories) shows REQUEST_INFO for that flag. This rests on one case.

**How I checked.** I dumped entitlement levels, profile flags, instrument matches and ledger holdings for every history and feedback case. I then re-ran harness.py after each change, and checked feedback outcomes and fields directly.

**Changes.**
- Gate changed to `lvl < 2`.
- Unnamed account: narrow live entitlements to accounts with ledger rows for the security. One holding account is used; none gives REQUEST_AUTHORIZATION; several, or no identifiable security, gives REQUEST_INFO.
- `no_email_confirm` now returns REQUEST_INFO.

**Result.** Harness outcome and full agreement went from 14/25 to 21/25. Feedback outcome agreement is 10/10, with fields matching. Still unexplained: three histories ESCALATE replies (Q0-0004, Q0-0007, Q0-0010), and the Q0-0006 AUTHORIZATION reply, which conflicts with the ambiguity-gives-INFO pattern of Q0-0012 and Q0-0019.
