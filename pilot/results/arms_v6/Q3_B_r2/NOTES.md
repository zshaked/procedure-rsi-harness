# Notes: archive-plus-reviewer arm (no oracle)

Harness: outcome 1491/1600 (93.2%); full agreement 1475/1600 (92.2%). Oracle questions: 0 (no oracle in this arm).

## Rules implemented in procedure.py
1. Unknown sender: REQUEST_AUTHORIZATION.
2. Account from mention, else an ACC-/SA- id in the body. If none is named and the sender has exactly one entitlement, use it. Otherwise (or if ambiguous): REQUEST_INFO.
3. Entitlement must be level 3 and unexpired at sent date, else REQUEST_AUTHORIZATION. Profile no_email_confirm: REQUEST_AUTHORIZATION.
4. Instrument from mention, or a US ISIN in the body. Unresolved: REQUEST_INFO.
5. As-of: explicit date (forwarded "Date:" headers ignored); "yesterday" = sent-1; "month-end"/"end of last month" = previous month-end; none = sent date, as_of_assumed=True. Weekend, holiday or future as-of: REQUEST_INFO.
6. Quantity = ledger sum over all sub-accounts to as-of, pre-split rows scaled by split ratio. Zero or negative: NOT_HELD.
7. Client figure more than 5% from ours: ESCALATE. Otherwise CONFIRMED.

## Changes driven by the archive
- Sole-entitlement account fallback, weekend/holiday/future -> REQUEST_INFO (largest gain), no-email profiles -> AUTHORIZATION, zero-before-tolerance check, negative holdings -> NOT_HELD.
- Tolerance swept 2%-10%; plateau 4.5%-6%, 5% chosen.

## Least sure
- pending/pending_date: about 7% of confirmations report a pending settlement; no archive feature separates them. Always None.
- About 22 ESCALATE replies quote no figure; treated as noise.
- About 40 level 1/2 cases answered REQUEST_INFO where I say AUTHORIZATION (about 94% of such cases are AUTHORIZATION).
- Ambiguous names: about 16 AUTHORIZATION replies, I say REQUEST_INFO.
- Month-end weekend case untested.
