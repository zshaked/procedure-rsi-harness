# NOTES (history-only arm, no oracle)

## Rules believed
1. Account: resolve via search_accounts (sub-accounts map to parent). Missing or ambiguous name -> REQUEST_INFO.
2. Authorisation -> REQUEST_AUTHORIZATION unless the sender has an unexpired (at sent date) level-3 entitlement to that account AND the sender's domain is in the client's domains. Levels 1-2 and domain mismatch fail (supported by Q1-0001, 0002, 0004, 0009, 0012, 0014, 0018, 0020, 0023).
3. Legal hold or no_email_confirm (after authorisation) -> ESCALATE. Untested in histories except that legal hold plus unauthorised gave AUTHORIZATION.
4. Instrument: ticker, old ticker, name or ISIN; missing or ambiguous -> REQUEST_INFO.
5. As-of date: explicit dates (ISO, US m/d/y, named months) first, stripping forwarded headers; then yesterday, end/last day of last month, month-end. A non-business day (tools.get_calendar) -> REQUEST_INFO.
6. No ledger rows for the pair -> REQUEST_INFO. Quantity at as-of (inclusive) <= 0 -> NOT_HELD.
7. CONFIRMED: settled = sum of ledger rows up to as-of across sub-accounts, multiplied by split ratios for rows dated before a split that falls on or before as-of. Pending = matched instructions settling after as-of (unmatched and cancelled excluded), with the latest settle date.

## Oracle questions
None (history-only arm).

## Least sure of
- Weekend or holiday as-of -> REQUEST_INFO (Q1-0013, 0017, 0021 support it). The alternative is the previous business day with as_of_assumed.
- Split handling is inferred from one case (Q1-0006), where the split fell after as-of.
- No-ledger -> REQUEST_INFO rests on one clean case (Q1-0019). NOT_HELD could be intended instead.
- ESCALATE for legal hold and no_email_confirm is a guess; no history shows it.
- Q1-0005 and Q1-0022 (REQUEST_INFO, but sender not entitled to the account) are not explained; I treat them as operator slips.
- Relative dates are resolved, not treated as ambiguous; the only evidence against this is Q1-0005.
- Christmas 2025 and New Year are not in the holiday list, so the calendar treats them as business days.
- Entitlement expiry is checked against the sent date.

Harness: 23/25 full agreement (outcome and fields).
