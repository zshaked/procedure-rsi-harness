# NOTES (revised procedure)

## Rules the desk appears to follow
- Resolve account and instrument from mention text (unique match); otherwise REQUEST_INFO.
- Authorization: known contact, level>=2 entitlement on the account not expired by the sent date, sender domain in the client profile domains; otherwise REQUEST_AUTHORIZATION.
- Legal hold or no-email-confirm goes to ESCALATE.
- As-of date from the body (forwarded headers ignored), relative phrases resolved against sent date, non-business days rolled back.
- Settled = ledger lines on or before as-of, split-adjusted. A client figure that differs from settled (and is not the same holding on a split basis) gives ESCALATE.
- Pending = matched instructions settling after as-of.

## Changed and why
- Added a check before authorization: if the client names a sub-account (SA-...) with no ledger lines for the instrument, return REQUEST_INFO. This explains feedback Q2-0218 (SA-252767 never held RDE; the position sits in SA-218955). The check runs before authorization because the operator chose REQUEST_INFO although the sender's entitlement had expired. It fires on 2 of 175 unlabeled requests.

## Least sure of
- Feedback Q2-0229: operator reported no pending (771 matched, settling 2026-05-01); the rule reports it. Only one other history reports pending (Q2-0021, 24,441 units). A materiality threshold would fit but has no support, so I kept the rule.
- History Q2-0006 (the only history miss): ESCALATE with figure equal to settled (9,509) while a matched pending exists. No general rule separates it from confirmed cases, so I treat it as a likely operator error.
- Expiry check: no history has an expired level>=2 entitlement, so it rests on the tools docstring.
- Calendar lists only 2026 holidays; 2025-12-25 and 2026-01-01 are not treated as holidays (Q2-0022 confirms 2026-01-01).
