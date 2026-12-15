# Notes: desk procedure (history-only arm)

Harness result: outcome agreement 120/125 = 0.960; full agreement 120/125 = 0.960.

## Rules the desk appears to follow

1. Account and instrument must each resolve to exactly one record (search_accounts, search_instruments). Missing or ambiguous gives REQUEST_INFO. This check runs before authorization.
2. Authorization: the sender is a known contact with a non-expired entitlement of level 2 or 3 on the account, and the sender's domain is on the client profile. Otherwise REQUEST_AUTHORIZATION. Level 1 never confirms.
3. Legal hold (or no_email_confirm) on an authorized request gives ESCALATE.
4. Position date: explicit date, or yesterday / end of last month. A non-business day moves to the previous business day. No date gives the sent date with as_of_assumed true.
5. Settled quantity is the ledger summed over all sub-accounts up to as_of. Not the primary-sub-account position summary. A split dated on or before as_of multiplies earlier rows.
6. Settled of zero gives NOT_HELD, even when the client quotes a figure.
7. A client-quoted figure must equal settled (or settled divided by a split ratio). A mismatch gives ESCALATE.
8. Otherwise CONFIRMED. Pending is matched instructions settling after as_of, reported only when at least 1% of settled. pending_date is the latest settle date.

## Least sure

- Pending materiality: the only evidence is one unreported matched item (771 against 161,072). The 1% cut-off is a guess.
- Expired entitlements: histories split (two REQUEST_INFO, two REQUEST_AUTHORIZATION). I chose REQUEST_AUTHORIZATION.
- Q2-0006 and Q2-0298 are ESCALATE with no mismatch or legal hold. Probably operator errors; no feature separated them.
- Q2-0291 is REQUEST_INFO for an unauthorized sender on a legal-hold account. Unexplained.
- no_email_confirm never appears with an authorized sender in the histories. ESCALATE is a guess.
- Unmatched instructions are excluded from pending; untested.
- "month-end" is read as the end of the previous month.
- The domain check is an exact match against the profile domains.
