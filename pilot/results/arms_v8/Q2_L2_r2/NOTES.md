# Notes (improve-existing arm)

## Rules the desk appears to follow
- Account and instrument must each resolve to exactly one record, else REQUEST_INFO.
- Sender must have a contact record, a domain on the client profile, and an unexpired entitlement at level 2 or 3, else REQUEST_AUTHORIZATION. Profile no_email_confirm also gives REQUEST_AUTHORIZATION; legal_hold gives ESCALATE.
- As-of is the stated date rolled back to a business day; a date after the email is REQUEST_INFO; no date means the sent date, flagged as assumed.
- Settled figure = ledger across all sub-accounts up to as-of, with splits applied to earlier rows. A quoted figure that differs from the desk figure (including on the pre-split basis) gives ESCALATE.
- Pending = matched instructions settling after as-of.

## Changes
- Guarded the ISO-date and explicit-year parses so an impossible date such as 2026-02-30 falls through instead of raising.
- No change to outcome logic. The two feedback cases did not give a rule I could justify:
  - Q2-0218 (operator REQUEST_INFO): the account and instrument resolve, the figure matches, and the sender's level-3 entitlement expired on 2026-03-10. Q2-0009 (expired, level 1) got REQUEST_AUTHORIZATION, so I read the operator reply as a probable mistake and kept REQUEST_AUTHORIZATION.
  - Q2-0229 (operator omitted pending 771 on 2026-05-01): Q2-0021 reported a matched pending instruction, and the only difference I found is a split on the instrument. No general rule fits both, and a gap threshold fits only two points, so I kept always reporting matched future pending.
- Q2-0006 (operator ESCALATE, but the figure matches and the sender is authorized): no rule separates it from confirmed cases, so I treat it as an operator error.

## Least sure of
- Whether pending is reported unconditionally. Two cases disagree and the desk condition could be a threshold, a split effect or an operator slip.
- Whether the expired-entitlement reply should be REQUEST_AUTHORIZATION or REQUEST_INFO.
- The sender-level threshold (level 2 treated as sufficient, supported by Q2-0001 and Q2-0017 only).

Harness full agreement: 24/25 (0.960), unchanged; the one miss is Q2-0006.
