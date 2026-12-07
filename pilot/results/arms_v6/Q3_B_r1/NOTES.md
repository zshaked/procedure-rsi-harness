# NOTES (archive plus reviewer arm; no oracle, 0 questions)

Harness: outcome 1490/1600 (93.1%); full 1474/1600 (92.1%).

## Rules the procedure follows
1. Unknown sender gives REQUEST_AUTHORIZATION. So does no level-3 entitlement to the account that is unexpired at send date, or a profile with no_email_confirm.
2. Account from the mention; else ACC/SA ids in the body; else the sender's only entitlement. Ambiguous or unmatched gives REQUEST_INFO.
3. Instrument must resolve uniquely (mention, else ISIN in body), otherwise REQUEST_INFO.
4. Date: first requested date in the body, ignoring forwarded Date: headers. None means as_of = send date, assumed true. Relative phrases resolve from send date. Future or non-business date gives REQUEST_INFO.
5. Settled = ledger sum over all sub-accounts to as_of. A split on or before as_of multiplies earlier records.
6. Legal hold gives ESCALATE. Settled <= 0 gives NOT_HELD. A client figure more than 5% from settled (or settled plus matched future settlements) gives ESCALATE. Otherwise CONFIRMED.

## Oracle questions
None (archive arm).

## Least sure
- Pending: reported in 16 of 44 CONFIRMED cases with matched future settlements. No feature separated them, so pending is never reported. A 10% threshold scores 32 vs 28 of 44 on the archive, but reviewer suggestions do not fit it.
- Escalation without a client figure (about 10%): no feature found; treated as noise.
- Tolerance: any threshold from 5% to 8% scores the same.
- Legal hold: 3 escalations vs 2 confirmations; adopted on priors.
- Low-level entitlements, ambiguous names, weekend dates: about 5% noise.
