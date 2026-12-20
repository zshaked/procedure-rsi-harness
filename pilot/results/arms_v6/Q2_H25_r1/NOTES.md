# NOTES (history-only arm, no oracle)

## Rules the desk appears to follow
1. Account and instrument: each mention must resolve to exactly one record (search_accounts / search_instruments). Zero or several hits give REQUEST_INFO. Falcon, Granite Partners, Redstone Investment Fund and EP are ambiguous.
2. Authorization: the sender must be a known contact with an unexpired entitlement on the account at level >= 2 (expiry checked against sent date), and the sender's email domain must be in the client profile domains. Otherwise REQUEST_AUTHORIZATION. Level-1 entitlements and a gmail-style domain (proton.me) both fail.
3. Legal hold or no-email-confirm on the profile gives ESCALATE (inferred, not observed in histories).
4. As-of date: first explicit date in the body, ignoring forwarded headers. Weekend or non-business dates roll back to the previous business day. No date gives the sent date with as_of_assumed=True.
5. Settled = ledger lines dated on or before as_of, summed across all sub-accounts. A split dated on or before as_of multiplies lines dated before it. get_position_summary is not the desk figure (it uses one sub-account and excludes as_of).
6. Pending = matched instructions settling after as_of (sum; earliest settle date).
7. Client figure present and different from settled gives ESCALATE. Settled 0 with no contrary figure gives NOT_HELD. Otherwise CONFIRMED.

## Oracle questions
None. This arm has no operator.

## Changes made
Written from the histories alone. Added month-end and last-day-of-last-month phrasing, which the unlabeled emails use heavily.

## Least sure of
- Q2-0006 is the one harness miss (ESCALATE in history, CONFIRMED by my rules). Figure matches the ledger, so I treat it as an operator mistake.
- Level threshold of 2 rests on one case (Q2-0018).
- Legal hold and no-email-confirm both mapped to ESCALATE; no history example.
- Pending with several matched instructions: sum and earliest date are guesses.
- NOT_HELD is never observed in histories; the zero-settled rule is inferred.
- Sent date as the default as_of comes from one case (Q2-0012).
