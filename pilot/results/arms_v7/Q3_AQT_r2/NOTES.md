# NOTES

## Rules the desk appears to follow
- Account: a mention must match exactly one account. Ambiguous or unknown names give REQUEST_INFO. With no mention, the sender's single live level-3 account is used.
- Authorization: a live level-3 entitlement to the account is required, and no_email_confirm must be false. Otherwise REQUEST_AUTHORIZATION.
- REQUEST_INFO: instrument unmatched, date after the sent date, or a non-business-day date.
- Dates: "yesterday", "end of last month" and "month-end" resolve from the sent date. No date means the sent date with as_of_assumed true.
- Quantity: ledger rows dated on or before as_of, summed across sub-accounts, with splits applied only if they fall between the row and as_of.
- Legal hold gives ESCALATE. Zero or negative holding gives NOT_HELD. Holding of 1,000,000 or more, or a sender figure more than 5% off ours, gives ESCALATE. Otherwise CONFIRMED.

## Oracle questions (10 of 15 used)
1. U-0009, pending 6,978 reported: acceptable.
2. U-0009, same reply with pending omitted: not acceptable.
3. U-0014, pending omitted: acceptable.
4. U-0045, pending omitted: acceptable. Pending reporting is switched off, following the archive majority and questions 3 and 4.
5. U-0070, split after as_of: acceptable.
6. U-0002, ambiguous account: REQUEST_INFO acceptable.
7. U-0674, legal hold: ESCALATE acceptable.
8. U-0058, three live accounts, no mention: REQUEST_INFO acceptable.
9. U-0162, "yesterday" on a Sunday: REQUEST_INFO acceptable.
10. U-0024, ambiguous name, no entitlement: REQUEST_INFO acceptable.

## Least sure
- Pending reporting: no visible trigger; question 2 conflicts with 3 and 4.
- About 10 archive escalations have no visible cause.
- The 5% tolerance cut-off is unverified.
- Roughly 5% of level-1/2 senders get REQUEST_INFO instead of authorization.
- Never-held positions: NOT_HELD in 22 cases, REQUEST_INFO in 6.
- The k and mm suffixes and the expiry boundary are untested.
