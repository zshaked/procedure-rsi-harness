# Notes: revised procedure.py

## Rules the desk appears to follow
- Account and instrument must each resolve to one record (sub-account IDs resolve too); otherwise REQUEST_INFO.
- Dates resolve against `sent`; a non-business day rolls back to the previous business day. No date gives as_of = sent (assumed). A date after `sent` gives REQUEST_INFO.
- Authorisation: sender domain in the client profile, plus a current level 2+ entitlement on that account; otherwise REQUEST_AUTHORIZATION.
- Desk figure: all custody sub-accounts, ledger on or before as_of, splits applied to earlier quantities.
- Quoted figure differs from desk figure: ESCALATE. No figure quoted: confirm desk figure.
- Desk figure 0 with no matched pending: NOT_HELD. Matched instructions settling after as_of are reported as pending.

## Changed
- Added `_split_basis_match`. A sender quoting a pre-split quantity (quoted x later split ratio = desk figure) gets the post-split desk figure confirmed, not ESCALATE. Basis: feedback Q2-0229 (80,536 quoted, operator confirmed 161,072 after a 2:1 split). It also changes unlabeled Q2-0128 (339,563 x 3 = 1,018,689) from ESCALATE to CONFIRMED.

## Left unchanged
- Feedback Q2-0218 (expired level-3 entitlement; operator said REQUEST_INFO, procedure gives REQUEST_AUTHORIZATION). I kept AUTHORIZATION because the desk uses it for authority problems and no other case shows REQUEST_INFO for them. Probably an operator mistake, not certain.
- History Q2-0006 (figure matches exactly; operator ESCALATE, procedure CONFIRMED). No rule I found explains it. Probably an operator error.

## Least sure of
- Splits dated after as_of (post-split quote against a pre-split desk figure): currently ESCALATE.
- "End of the month" is read as the previous month-end.
- Desk figure 0 with a pending instruction: CONFIRMED with settled 0.
