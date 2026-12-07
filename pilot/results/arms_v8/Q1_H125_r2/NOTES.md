# Notes (history-only arm, Q1_H125_r2)

Harness: outcome agreement 114/125 (0.912), full agreement 113/125 (0.904).

## Rules the desk appears to follow

1. Sender must be a known contact with an entitlement not expired at the sent date. Free-mail domains (gmail, yahoo, outlook, proton) get REQUEST_AUTHORIZATION.
2. A single resolved account needs a level-3 entitlement and a sender domain listed in that account's profile; otherwise REQUEST_AUTHORIZATION. Levels 1-2 never got a figure.
3. Account unpinned (none or several matches), or instrument missing or ambiguous: REQUEST_INFO.
4. Legal hold: ESCALATE, after the authorization check.
5. Date missing, future, weekend or holiday: REQUEST_INFO. Relative dates: "yesterday", "end of last month".
6. Settled = ledger sum across all sub-accounts up to the as-of date. A split multiplies earlier entries only when the as-of date is on or after the split date. Net zero: NOT_HELD.
7. Sender figure more than about 5% from settled: ESCALATE (histories show 4% confirmed, 7-8% escalated).
8. Pending = matched instructions settling after the as-of date; pending_date is the latest.

## Least sure of

- The 5% tolerance (anything between 4% and 7% fits).
- Q1-0255 escalated with no sender figure; no rule found.
- Q1-0249: a 51-unit matched instruction was not reported as pending; I count it.
- Unentitled accounts whose domain matches another entitled account: 4 REQUEST_INFO, 11 refusals. Not separated.
- Weekend-dated or entitled-but-weekend requests: mixed (Q1-0208, Q1-0294, Q1-0299).
- Zero-ledger pairs: NOT_HELD (Q1-0236) versus REQUEST_INFO (Q1-0019).
- "Month-end" alone read as previous month-end. no_email_confirm ignored. Expiry tested at sent date.
