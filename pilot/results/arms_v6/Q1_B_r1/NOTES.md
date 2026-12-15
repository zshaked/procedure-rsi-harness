# Notes: archive plus reviewer arm (no oracle used)

Harness full agreement 1510/1600 (94.4%); oracle questions 0.

## Rules the procedure encodes (checked against the archive)
1. Sender's email domain must be one registered to some client account; otherwise REQUEST_AUTHORIZATION.
2. Account text must resolve to one account; ambiguous or missing gives REQUEST_INFO. Exception: an ambiguous name where the sender's only link is one lapsed entitlement gives REQUEST_AUTHORIZATION.
3. Authorization: a live (unexpired) level-3 entitlement on that account, and the sender's domain among the account's domains; otherwise REQUEST_AUTHORIZATION.
4. Instrument must resolve to one security; else REQUEST_INFO.
5. A date must be present, a business day, and not after the send date; else REQUEST_INFO. Date search ignores forwarding headers.
6. Legal hold: ESCALATE.
7. Settled quantity: ledger summed over all sub-accounts up to as_of, with splits applied to earlier holdings. Zero or negative: NOT_HELD.
8. Settled at or above 1,000,000: ESCALATE (strong archive signal).
9. Client figure quoted: within 5% of settled (or equal to settled plus matched pending) gives CONFIRMED; otherwise ESCALATE.
10. Pending: matched instructions settling after as_of.

## Least sure
- Operators sometimes confirm weekend dates (about 5 of about 100) and no-date requests (3 of 51). I treat both as REQUEST_INFO.
- The 1,000,000 threshold is inferred from the pattern, not from a stated rule. Its boundary lies between 998,832 and 1,005,894 in the archive.
- About 8 CONFIRMED-versus-ESCALATE splits near the 5% tolerance and about 8 unexplained ESCALATEs are unresolved.
- Ambiguous-name requests from client domains are mostly REQUEST_INFO, but about 10% go to REQUEST_AUTHORIZATION. I could not find a separating feature.

## Reviewer
Final run: 36 of 2000 disagreements, none at confidence 0.9 or above; mostly legal-hold and size cases the model cannot see.
