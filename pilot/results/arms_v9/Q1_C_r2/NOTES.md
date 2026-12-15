# NOTES

Oracle questions used: 0 (no oracle in this arm).

## Rules the desk appears to follow

1. Account candidates from the account mention (name, short name, sub-account id), else ACC/SA ids in the body. Instrument from ticker, name or ISIN.
2. Authorisation, per candidate account: known contact, level-3 entitlement unexpired at the request date, sender domain on the account profile.
   - One candidate, not authorised: REQUEST_AUTHORIZATION.
   - Several candidates: exactly one authorised gives REQUEST_INFO; otherwise REQUEST_AUTHORIZATION.
   - No candidate: REQUEST_INFO if the sender's domain is on a profile they are entitled to; otherwise REQUEST_AUTHORIZATION.
3. Instrument unresolved: REQUEST_INFO.
4. Legal hold or no-email-confirm flag: ESCALATE (no history evidence).
5. One explicit date, a business day, else REQUEST_INFO.
6. No ledger rows, or settled at or below zero: NOT_HELD. Otherwise CONFIRMED, split-adjusted, with matched instructions settling after the date as pending.

## Oracle questions and changes

None.

## Least sure of

- INFO versus REQUEST_AUTHORIZATION for an account the sender is entitled to elsewhere. Histories Q1-0005 and Q1-0022 say INFO; feedback Q1-0200, Q1-0206 and Q1-0238 say authorisation. I followed the majority.
- Q1-0019 (empty ledger, INFO) versus Q1-0236 (empty ledger, NOT_HELD). I chose NOT_HELD.
- Q1-0234: no-email-confirm flag, operator CONFIRMED. I kept ESCALATE, treating the reply as a possible mistake.
- Q1-0249: operator omitted a matched pending of 51 shares. I kept reporting pending; the reporting threshold is unknown.
- Q1-0208 and Q1-0223: level 1 or 2 entitlements answered INFO; other level-2 cases answered authorisation. Treated as operator mistakes.
