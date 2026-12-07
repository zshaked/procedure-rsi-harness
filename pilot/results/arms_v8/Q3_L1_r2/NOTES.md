# Notes

## Rules the desk appears to follow
- Account: one match needed. Several matches: REQUEST_AUTHORIZATION if no current entitlement to any candidate, else REQUEST_INFO. No account named: use the body ID or sole entitlement.
- Authorisation: current level-3 entitlement to the account, checked before the date. No-email-confirm gives REQUEST_AUTHORIZATION.
- As-of date: weekend, holiday or future gives REQUEST_INFO.
- Figures: settled = ledger to as_of, splits applied. Pending = matched instructions settling after as_of, within 90 days.
- ESCALATE: negative balance, legal hold, client figure differing from settled, or unmatched/cancelled instruction due by as_of.

## Changes and why
- Weekend or holiday as-of dates give REQUEST_INFO, not a roll-back. Six labelled cases fit; no CONFIRMED case has one.
- Authorisation now precedes the date check (fits two weekend REQUEST_AUTHORIZATION cases).
- Ambiguous names give authorisation only when the sender has no current standing on any candidate (Q3-0207, Q3-0231).
- Account inferred from entitlements only when the sender has exactly one on file (Q3-0206 vs Q3-0024).
- Pending window: 30 days after sent became 90 days after as_of, which drops the two later instructions the desk omitted. pending_date is now the latest date (Q3-0213).
- Unmatched or cancelled instructions due by as_of now escalate (Q3-0202, Q3-0237).

## Harness
Full agreement 24/25 (0.960). Feedback: 10 of 11 agree.

## Least sure of
- Q3-0022 (history): sender lacks entitlement to the account and the date is a Saturday; operator said REQUEST_INFO. I treat it as an operator error. Date-first would fix it but break Q3-0010 and Q3-0014.
- Q3-0204 (feedback): escalated sub-account reference with no visible break; unexplained.
- Weekend date with no date named: same REQUEST_INFO, untested.
- The 90-day horizon fits a range of about 75 to 106 days.
- Single examples drive pending_date and the book-break rule.
