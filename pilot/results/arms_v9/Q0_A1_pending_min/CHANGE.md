# CHANGE

**Pattern in the feedback.** Five of the six feedback emails are CONFIRMED replies where the desk also reports pending settlements of 423 to 894 units. The procedure reported pending only above 1,000. Every feedback pending figure is the sum of matched instructions settling after the as-of date, and the pending date is the latest of them. Q0-0018 in histories shows the same sum rule at 61,344. No history has a matched future instruction that the operator left out.

**Wrong rule 1 (pending threshold).** `if pend > 1000:` was the wrong test. Changed to `if pend > 0:`.

**Wrong rule 2 (no account named).** The procedure returned REQUEST_INFO whenever the sender had more than one authorised account. Feedback Q0-0229 has no account named, and the operator replied REQUEST_AUTHORIZATION. None of the sender's three authorised accounts holds VLU. Changed to: candidates are the sender's unexpired level-2+ entitlements; if several, keep those holding the named security; none holding it means REQUEST_AUTHORIZATION; one means use it; several means REQUEST_INFO. The single-candidate path is unchanged.

**Checks.** The harness is unchanged at 20/25 outcome and full agreement, so no history regressed. All six feedback cases now match on outcome and fields. The revised procedure runs on all 175 unlabeled requests without errors.

**Not changed.** The five history disagreements remain: three ESCALATE replies (Q0-0004, Q0-0007, Q0-0010) whose trigger I could not find, Q0-0006 (ambiguous name, operator AUTH), and Q0-0017 (no_email_confirm, operator REQUEST_INFO). The no-account rule rests on one case.
