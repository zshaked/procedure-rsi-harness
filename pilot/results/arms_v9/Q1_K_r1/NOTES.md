# NOTES (Q1_K_r1, improve arm)

## Rules the desk appears to follow
- Sender domain must belong to a client account and the sender must be a known contact, else REQUEST_AUTHORIZATION. Checked before account resolution.
- Named account resolving uniquely: sender needs unexpired level-3 entitlement on it and a matching client domain, else REQUEST_AUTHORIZATION.
- Named account unresolved (ambiguous or unknown): REQUEST_AUTHORIZATION unless sender holds level 3 on a domain-matched account; then REQUEST_INFO.
- No account named: REQUEST_INFO once the domain gate passes.
- Legal hold escalates; no_email_confirm does not.
- Missing instrument, missing or non-business as-of: REQUEST_INFO.
- No ledger records, or zero quantity at as-of: NOT_HELD.
- Otherwise CONFIRMED with split-adjusted settled quantity; pending only for matched instructions settling after as-of.

## Oracle questions
None (no oracle in this arm; 0 used).

## Changes from feedback
- Domain gate ahead of account resolution (0207, 0211, 0218, 0229, 0248).
- Unresolved accounts need level 3 on a domain-matched account before INFO (0207, 0229).
- Only legal_hold escalates (0234).
- Zero ledger records give NOT_HELD (0236).
- Pending reported only at 1,000 shares or more (0249).

## Harness
Histories 22/25 (was 23/25). Feedback outcome agreement 8/10 (was 1/10).
Remaining disagreements, judged likely operator errors, not special-cased:
- 0005, 0022: INFO where sender is entitled to a different account.
- 0019: INFO on a complete request with no ledger records (conflicts with 0236).
- 0208, 0223: INFO where sender holds only level 1 or 2.

## Least sure
- Pending threshold of 1,000 shares; histories only show about 50,000 reported.
- Empty ledger as NOT_HELD versus INFO (0019 and 0236 conflict).
- Level 2 versus 3 for unresolved-account INFO/AUTH split.
