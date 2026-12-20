# Notes: policy-first arm

## Rules the desk appears to follow
1. Account: unique match of account_text (id, sub-account, name, short name), else REQUEST_INFO.
2. Authorisation first: known sender, sender domain in profile domains, unexpired level-3 entitlement (vs sent date). Else REQUEST_AUTHORIZATION.
3. Instrument: unique match, else REQUEST_INFO. Missing or non-business-day date: REQUEST_INFO.
4. legal_hold or no_email_confirm: ESCALATE.
5. Settled: all sub-accounts, ledger up to as_of; split ratio applied to earlier entries only if the split precedes as_of.
6. Zero settled and no matched pending: NOT_HELD.
7. Client-quoted figure more than 5% from settled: ESCALATE.
8. Otherwise CONFIRMED. Pending = matched instructions settling after as_of; pending_date = latest. Unmatched and cancelled excluded.

## Oracle questions (12 of 15 used)
- Q1-0019 NOT_HELD: accepted (history REQUEST_INFO was an operator error).
- Q1-0050 weekend date, REQUEST_INFO: accepted.
- Q1-0121 post-split figure doubled: accepted.
- Q1-0137 CONFIRMED with 15% gap: rejected, so figure check added.
- Q1-0120 CONFIRMED with 7% gap: rejected, so tolerance below 7%.
- Q1-0134 ESCALATE for zero holdings: rejected ("doesn't hold"), so NOT_HELD goes first.
- Q1-0022 REQUEST_AUTHORIZATION: accepted (history REQUEST_INFO was an operator error).
- Q1-0111 ESCALATE on a Saturday date: rejected for the date, so date check precedes ESCALATE.
- Q1-0005 REQUEST_AUTHORIZATION: accepted (history REQUEST_INFO was an operator error).
- Q1-0153 CONFIRMED, 4.0% gap, pending row: rejected, conflicting with accepted Q1-0000 (4.0%).
- Q1-0000 CONFIRMED at 4.0%: accepted.
- Q1-0099 CONFIRMED at 2.0%: accepted.

## Least sure
- Tolerance: between 4% and 7%, set at 5%. Q1-0153 conflicts with Q1-0000 at the same gap.
- no_email_confirm mapped to ESCALATE: no testable case.
- Legal hold to ESCALATE: no authorised, business-dated unlabeled case to test.
- As-of inclusivity: unresolved, since Q1-0137 was rejected for the figure.
- "month-end" alone: unparsed.
- as_of_assumed: always False.

