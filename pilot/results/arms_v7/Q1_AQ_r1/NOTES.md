# NOTES: archive plus operator arm

## Rules the desk appears to follow
1. Account: the mention must match exactly one account (search_accounts). Ambiguous or missing mention gives REQUEST_INFO.
2. Authorisation: the sender's contact needs a level-3 entitlement to that account, unexpired on the sent date, and the sender's domain must be on the client profile. Otherwise REQUEST_AUTHORIZATION.
3. Instrument: the mention must match one instrument, else REQUEST_INFO.
4. Date: explicit dates, "yesterday" (sent minus 1) and month-end (last day of previous month). No date, a weekend or holiday as-of, or a future date gives REQUEST_INFO.
5. Quantity: ledger sum over all sub-accounts up to as_of, with split ratios applied to earlier entries.
6. ESCALATE if legal hold, quantity at least 1,000,000, or the sender's quoted figure differs by more than 5%.
7. NOT_HELD if quantity is zero or below.
8. CONFIRMED: settled = quantity; pending = matched instructions settling after as_of (summed, latest settle date, raw quantities).

## Oracle questions (5 of 15 used)
- U-0022: CONFIRMED with assumed as_of = sent date, no date in request. Not acceptable ("go back and ask for a date"). Kept REQUEST_INFO.
- A-0109: CONFIRMED on a 1.3M position. I mistakenly sent placeholder account and instrument IDs, so this answer is contaminated. Its reason ("positions that size always escalate") led to the next question.
- U-0224: CONFIRMED on 1,239,607 settled. Not acceptable, same reason. Added the 1,000,000 rule; the archive cut-off is between 998,832 (confirmed) and 1,005,894 (escalated).
- U-0001: REQUEST_AUTHORIZATION for an ambiguous account name. Not acceptable ("can't tell which account"). Kept REQUEST_INFO.
- U-0079: CONFIRMED with weekend as-of 2026-01-31. Not acceptable ("not a business day"). Kept REQUEST_INFO.

## Least sure of
- The 5% tolerance: archive deviations sit at 2–4% (both outcomes) and 7%+ (escalated); no unlabeled case falls in 5–7%.
- Pending: reported in 33 of 38 archive cases where it was computable.
- About 6% of authorisation and information replies disagree with the rules. No feature separates them; treated as operator noise.
- Four archive escalations below 1M with no quoted figure are unexplained.
- Entitlement expiring exactly on the sent date is untested; I treat it as valid.
- ESCALATE: the operators fill as_of and settled, but the spec limits them to CONFIRMED and NOT_HELD. I followed the spec.
