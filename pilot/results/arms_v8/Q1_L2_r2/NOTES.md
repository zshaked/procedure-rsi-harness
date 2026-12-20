# Notes: revised procedure.py

## Rules the desk appears to follow
- Authorisation comes before request-detail checks. Sender needs a known contact with a level-3 entitlement to the account, unexpired at the sent date, and a domain on the account profile; otherwise REQUEST_AUTHORIZATION. This now includes senders with no relationship to the account (feedback: 6 AUTH vs 0 RI).
- Unresolved account: AUTH unless the sender has a valid level-3, domain-matched relationship to some account, in which case REQUEST_INFO.
- Legal hold -> ESCALATE after authorisation. No-email-confirm does not block confirmation (Q1-0234 confirmed).
- Single explicit business date required; weekend or holiday -> REQUEST_INFO.
- No ledger rows, or settled <= 0 -> NOT_HELD (was REQUEST_INFO; Q1-0236).
- Pending reported only when material, about 1% of settled or more (Q1-0249 omitted a 51-unit pending on 18,162 settled; Q1-0003 and Q1-0006 reported 8 to 12 percent).

## Changed and why
- Authorisation now precedes the instrument and date checks.
- Removed the "no relationship -> REQUEST_INFO" branch.
- Added _authorised_somewhere for unresolved accounts.
- Removed no_email_confirm from ESCALATE.
- No ledger -> NOT_HELD.
- Added a pending materiality threshold.

## Results
- Histories: 21/25 full agreement (was 24/25). Mismatches: Q1-0005, Q1-0022 (no relationship, RI), Q1-0010 (unresolved account, level 2, RI), Q1-0019 (no ledger, RI). I treat these as operator errors, since the general rules disagree with them.
- Feedback: 13/15 outcome agreement (was 0/15). Remaining: Q1-0208 (level 1, Sunday, RI) and Q1-0223 (level 2, RI).

## Least sure of
- The 1% pending threshold is inferred from three data points.
- Whether no-ledger should be NOT_HELD or RI (Q1-0019 vs Q1-0236).
- Unresolved-account handling, and the Sunday/level-1 and level-2 RI cases.
- Unlabeled: 105 of 175 get AUTH; if the true rate is lower, the no-relationship rule is too strict.
