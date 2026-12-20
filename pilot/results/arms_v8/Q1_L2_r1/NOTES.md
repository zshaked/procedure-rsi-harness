# Notes: revised procedure.py (arm: improve existing)

## Rules the desk appears to follow
- Sender gate first: an unexpired level-3 entitlement, with the sender's domain in the client's domains. For a resolved account the gate checks that account. Otherwise REQUEST_AUTHORIZATION.
- Unresolved account, named: the gate passes only if the sender has a level-3 entitlement on some account with a matching domain. Then REQUEST_INFO.
- Unresolved account, not named: the sender only needs to be a known contact on a client domain. Then REQUEST_INFO.
- Legal hold or no-email-confirm on the account: ESCALATE, after the gate.
- Then instrument, as-of date (must be a business day), and position. Zero or absent position gives NOT_HELD. Otherwise CONFIRMED, with split-adjusted settled quantity and pending = matched instructions settling after as-of.

## Changes and why
1. The gate now runs when the account is unresolved, not only after resolution. This fixes five feedback cases (Q1-0207, 0211, 0218, 0229, 0248), where operators replied REQUEST_AUTHORIZATION.
2. No ledger rows for the pair now means NOT_HELD, not REQUEST_INFO. This follows feedback Q1-0236. Every account has exactly nine ledger keys, so an absent pair looks like a designed "not held" case.
3. The unnamed-account branch was split from the named one to keep Q1-0010 and Q1-0011 consistent.

## Least sure
- Q1-0019 (INFO) and Q1-0236 (NOT_HELD) have the same pattern. I chose NOT_HELD, so Q1-0019 now disagrees. This is the main cost to histories agreement (23/25 down to 22/25).
- no_email_confirm still escalates, though feedback Q1-0234 was confirmed by an operator.
- Pending is still reported, but feedback Q1-0249 (51 units, 8 days after as-of) was reported without pending. I have no rule that explains this.
- Four operator INFO replies (Q1-0005, Q1-0022, Q1-0208, Q1-0223) skip the gate. I treated them as operator errors.
- The level-3 threshold rests on about 15 gate cases.

## Harness
Full agreement 22/25 = 0.880. Feedback outcome agreement 7/10.
