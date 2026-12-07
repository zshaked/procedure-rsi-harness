# Notes (archive plus reviewer arm; no oracle)

Harness: outcome agreement 1487/1600 (92.9%); full agreement 1485/1600 (92.8%). Oracle questions used: 0.

## Rules the desk appears to follow
1. Account must resolve to one account by name or id; unresolved or ambiguous names give REQUEST_INFO, except public-mail senders (gmail, yahoo, outlook, proton), who get REQUEST_AUTHORIZATION.
2. Authorisation (checked before completeness): level-3 entitlement to the account, unexpired at the sent date, and sender domain among the client's domains. Otherwise REQUEST_AUTHORIZATION.
3. Completeness: security resolves uniquely; an as-of date is stated; the date is a business day and not after the sent date. Otherwise REQUEST_INFO. Forwarded-header dates are ignored.
4. Quantity: ledger sum up to the as-of date; pre-split holdings scaled by the split ratio when as-of is on or after the split; floored at zero. Zero gives NOT_HELD.
5. Client figure more than 5% from the desk figure, or legal hold, gives ESCALATE.
6. Otherwise CONFIRMED, with matched later settlements as pending.

## Oracle questions
None.

## Changes driven by archive analysis
- Weekend or holiday as-of dates give REQUEST_INFO (about 115 of 124 cases).
- Forwarded-header dates were read as the as-of date; now stripped.
- The 5% tolerance follows the clustering of mismatch ratios (confirmations at 0-4%, escalations at 7% and above).
- Public-mail senders with unresolved accounts moved from INFO to AUTH.

## Least sure
- About 28 archived ESCALATEs have no visible trigger; possibly operator noise.
- Ambiguous names with a mismatched domain split about evenly between INFO and AUTH.
- About 5 authorised weekend as-of requests were confirmed; treated as noise.
- No-date requests were confirmed in 3 of about 50 cases; treated as INFO.
- The 5% tolerance is inferred, not confirmed.
