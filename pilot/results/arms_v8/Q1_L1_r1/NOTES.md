# NOTES: revised procedure.py (improve-existing arm)

## Rules the desk appears to follow
- Authorisation comes first: sender needs an unexpired level-3 entitlement to the account and a sender domain among the client's domains. Failing that gives REQUEST_AUTHORIZATION even for weekend dates or missing instruments.
- Account text that does not resolve to one account: refuse if the sender is unknown, if no candidate is authorised, or (when nothing matches) if the sender's domain belongs to no client. Otherwise REQUEST_INFO.
- Legal hold gives ESCALATE. No-email-confirm does not.
- Unresolved instrument, missing or non-business as-of date gives REQUEST_INFO.
- Settled quantity is split-adjusted and summed across sub-accounts. Pending is matched instructions settling after the as-of date.

## Changes and why
- Ambiguous or unmatched accounts now run the authorisation check. This fixes Q1-0207, Q1-0211, Q1-0218, Q1-0229 and Q1-0248, where the operator refused.
- no-email-confirm no longer escalates, from Q1-0234 (operator confirmed).

## Left unchanged
- Q1-0236 (no ledger gives NOT_HELD) conflicts with histories Q1-0019 (no ledger gives REQUEST_INFO). I kept REQUEST_INFO to keep the histories agreeing. This is close to a coin flip.
- Q1-0249: the operator did not report 51 matched units settling 8 days after the as-of date. I found no cutoff in the histories, so pending is still reported.
- Q1-0208 and Q1-0223 (operator REQUEST_INFO): the sender is not authorised on the named account, and the reply omits the account. In every REQUEST_INFO reply that names an account, the sender is level-3 authorised. I treated these two as operator mistakes.
- Histories Q1-0005 and Q1-0022 have the same signature and still disagree. I did not special-case them.

## Least sure of
- The zero-candidate domain rule, and enumerating clients via search_accounts("").
- Empty-ledger handling and the pending cutoff.
- Whether no-contact senders on unresolved accounts should always be refused.
