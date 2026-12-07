# Desk procedure (history-only arm)

Rules the desk appears to follow, in order:

1. **Identify.** Account from `mentions.account_text` (id, sub-account, name or short name); instrument from `mentions.instrument_text` (ISIN, ticker, former ticker, name). Missing or ambiguous gives REQUEST_INFO, even when the sender is entitled to one candidate.
2. **Authorize.** Known contact with an unexpired level 2 or 3 entitlement to the account, from a client profile domain. Otherwise REQUEST_AUTHORIZATION. Level 1 is view-only.
3. **Date.** "Yesterday" is the day before sent; "end of last month" and "month-end" mean the last day of the prior month; no date means the sent date (assumed). Non-business days roll back to the previous business day. Forwarded headers are stripped before parsing.
4. **Position.** Sum ledger quantities dated on or before as_of across all sub-accounts, applying each later split ratio to earlier entries. Do not use `get_position_summary`, which reads the prior day.
5. **ESCALATE** on an unmatched pending instruction settling after as_of (4 of 4 cases), a legal hold, or a negative position.
6. **NOT_HELD** if the position is zero.
7. **ESCALATE** if the client's figure differs from ours; a pre-split-basis figure counts as agreeing.
8. **CONFIRMED** otherwise, reporting matched pending instructions (sum, latest date).

Least sure of:
- Q2-0218, Q2-0284, Q2-0291: REQUEST_INFO on unauthorized requests. I treated them as operator errors.
- Q2-0006 and Q2-0298: ESCALATE with no visible cause.
- Q2-0229: a small matched pending (771) was not reported. I report all matched pending, so this is a miss.
- Multiple pending rows: sum and latest date, untested.
- no_email_confirm: no authorized request on such an account appears, so it is unused.
- Expiry is checked against the sent date, not as_of.
- Weekend sent dates for "no date" requests are untested.
