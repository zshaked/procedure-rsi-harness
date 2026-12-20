# Notes: procedure.py revision (improve-existing arm)

## Rules the desk appears to follow
- Ambiguous account or instrument names give REQUEST_INFO; the sender's entitlements do not disambiguate (Q2-0002, Q2-0005).
- Authorization: known contact, unexpired level 2+ on the account, sender domain in the profile. Otherwise REQUEST_AUTHORIZATION.
- Legal hold or no-email-confirm gives ESCALATE.
- As-of date from the body, relative phrases resolved against sent date, rolled back to a business day.
- Settled quantity is split-adjusted as at the as-of date.
- A client figure that differs from settled gives ESCALATE.

## What I changed
- Added a split-basis check before the figure-mismatch ESCALATE. If the client's figure is the same holding on another split basis (figure x ratio = settled, or settled x ratio = figure), the desk confirms the split-adjusted settled figure. Evidence: feedback Q2-0229 (client quoted 80,536, which is 161,072 / 2 after a 2:1 split; operator confirmed 161,072). Unlabeled Q2-0128 (339,563 x 3 = 1,018,689) now gives CONFIRMED.
- Updated the rule 7 docstring.

## Left unchanged
- Feedback Q2-0218 (operator REQUEST_INFO, procedure REQUEST_AUTHORIZATION). The entitlement expired on 2026-03-10. Other no-valid-entitlement cases get REQUEST_AUTHORIZATION, including expired level 1 (Q2-0009). The reply is generic clarification text, so I treat this as an operator error.
- History Q2-0006 (operator ESCALATE, procedure CONFIRMED). Every check passes and the figure equals settled. I find no rule that explains it, so I treat it as an operator mistake.

## Least sure of
- The split-basis rule is symmetric for splits on any date. Only the pre-split direction appears in the data.
- Multi-split cases are untested.
- Harness: 24/25 full agreement; the miss is Q2-0006.
