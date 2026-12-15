# Notes: induced desk procedure (history-only arm)

Rules the desk appears to follow (from histories, checked against state.json):

1. Sender: contact lookup, then entitlements. Authorization needs a current (expires >= sent) level-3 entitlement to the account. Level 1-2 or none gives REQUEST_AUTHORIZATION (no exceptions with a single account).
2. Account: resolve the mention with search_accounts. If no mention, use account IDs in the body, else the sender's entitlements. Several candidates: REQUEST_INFO if the sender holds level 2+ on one of them, else REQUEST_AUTHORIZATION.
3. Instrument: resolve by ticker/name/ISIN. Missing instrument gives REQUEST_INFO (only after authorization passes).
4. Date: first explicit date in the body (forwarded headers ignored); "yesterday" and "end of last month"/"month-end" are relative to sent; no date means as_of = sent date with as_of_assumed=True. Weekend, holiday or future as_of gives REQUEST_INFO.
5. no_email_confirm accounts give REQUEST_AUTHORIZATION.
6. Settled quantity = ledger summed over all sub-accounts up to as_of, with pre-split rows scaled by the ratio when the split falls on or before as_of. This matched all 31 settled figures. get_position_summary and primary-only figures are wrong.
7. Zero settled gives NOT_HELD. Pending = matched instructions settling after as_of, reported as the latest settle date.

Least sure of:
- ESCALATE. A client figure that differs from ours escalates (6 of 10 cases). Four escalations (Q3-0202, 0204, 0237, 0252) are not explained; the settlement-break rule rests on Q3-0237 alone.
- Pending threshold. I used 1,000 units; 1% of settled also fits the data.
- Legal hold (ESCALATE) and future-dated as_of (REQUEST_INFO) are guesses; the histories have one legal-hold case, which is an authorization failure.
- About 7 REQUEST_INFO replies for single-account, level-2 or expired senders may be operator mistakes; I did not model them.

Harness, final: outcome and full agreement 115/125 (0.920).
