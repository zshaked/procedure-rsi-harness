# Notes: revised procedure.py

## Rules the desk appears to follow
- Instrument must resolve uniquely; otherwise REQUEST_INFO.
- Authorisation comes before any detail is given. Any failure (no entitlement at all, level below 3, expired entitlement, sender domain not on the profile) gives REQUEST_AUTHORIZATION. This holds even when the date is missing or falls on a non-business day.
- A name shared by several accounts: REQUEST_AUTHORIZATION if the sender is authorised for none of them, otherwise REQUEST_INFO (which one?).
- Legal hold gives ESCALATE, after authorisation.
- Date: one explicit business day, else REQUEST_INFO.
- Settled quantity above zero gives CONFIRMED with pending matched instructions. Otherwise NOT_HELD, including when the security is absent from the account's ledger.

## What changed and why
- Removed the "no entitlement to this account gives REQUEST_INFO" branch. Feedback shows the desk gives REQUEST_AUTHORIZATION in five such cases, and it matches history Q1-0008.
- Ambiguous account names (BP, Bluegate/Oakridge) gave REQUEST_INFO; feedback says AUTHORIZATION, so the rule above decides.
- Missing ledger record now gives NOT_HELD (feedback Q1-0236).
- Dropped the no_email_confirm ESCALATE (feedback Q1-0234 was CONFIRMED).

## Least sure of
- Q1-0005 and Q1-0022 (histories) gave REQUEST_INFO for an unentitled sender. I treated them as operator mistakes because six comparable replies say AUTHORIZATION.
- Q1-0019 (history) gave REQUEST_INFO for a missing ledger record, against Q1-0236. I chose NOT_HELD. Q1-0019's reply text asks for details it already had, so it may be the mistake.
- Q1-0010 (no account named, ISIN only) gave REQUEST_INFO. I return AUTHORIZATION for any request naming no account, which fits the feedback cases but not this one.
- Q1-0208 and Q1-0223 (feedback) gave REQUEST_INFO for a sender with level 1 or 2. They may be operator errors; I kept the level-3 rule.
- Legal-hold ESCALATE has no direct evidence in the replies.
- Harness full agreement is 21/25 (0.84). Feedback agreement is 13/15.
