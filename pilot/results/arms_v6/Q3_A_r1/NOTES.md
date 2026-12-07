# NOTES (archive-only arm, no oracle; 0 oracle questions used)

## Rules the desk appears to follow
1. Account: a mention resolving to one account is used. Ambiguous or unresolved mention -> REQUEST_INFO. No mention: the body's ACC/SA id, else the sender's single entitlement; several entitlements -> REQUEST_INFO; none -> REQUEST_AUTHORIZATION.
2. Authorization: no_email_confirm accounts -> REQUEST_AUTHORIZATION. Otherwise need an entitlement at level 3 with expires >= sent (level 1/2 and expired fail).
3. Instrument unresolved (mention, then ISIN/name in body) -> REQUEST_INFO.
4. Date: first date in the body (forwarded From/Date headers stripped). "yesterday" = sent-1; "month-end" / "end of last month" = previous month end. No date -> as_of = sent, as_of_assumed = true.
5. as_of on a weekend or market holiday -> REQUEST_INFO (about 267 of 274 cases).
6. Legal hold -> ESCALATE.
7. Quantity: ledger summed over all sub-accounts up to as_of. A split multiplies earlier entries only if its date <= as_of. Zero or negative -> NOT_HELD.
8. Client figure differing from the quantity by 5% or more -> ESCALATE; otherwise CONFIRMED.
9. pending: not reproduced; left null.

## Oracle questions
None (archive-only arm).

## Changes driven by the data
Stripped forwarded headers (a forward "Date:" was taken as as_of). Reordered authorization before instrument resolution. Restricted body account fallback to explicit ACC/SA ids (name scan gave false matches).

## Least sure
- Pending: reported in 16 of 228 CONFIRMED cases that had future matched instructions; no trigger found, so always null.
- ESCALATE with no stated figure (about 10% of cases): no feature separated them.
- 5% threshold: a few 4% cases fall on each side.
- Legal hold -> ESCALATE rests on 3 of 5 cases.
- About 24 level-3 unexpired senders got authorization with no visible cause.
- Ambiguous names: 17 of 234 got authorization.
- Unresolved explicit mention: no examples in the histories, so REQUEST_INFO is a guess.
- Weekend-sent request with no date: one exception to the business-day rule.

## Harness
Outcome agreement 1483/1600 (0.927); full agreement 1467/1600 (0.917).
