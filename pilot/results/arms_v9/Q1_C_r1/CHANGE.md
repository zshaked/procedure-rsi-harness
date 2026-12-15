# CHANGE

**Pattern in feedback.** Six disagreements were authorisation cases. The account was ambiguous or missing, and the sender had no unexpired level-3 entitlement. The operator refused, but the procedure asked for clarification, because it resolved the account before checking authorisation. Separately, 0234 was confirmed despite `no_email_confirm`.

**Wrong rules.** (1) Account resolution preceded authorisation, and a non-unique or missing account always gave REQUEST_INFO. (2) `no_email_confirm` escalated.

**Checks.** I tested each rule against all 25 histories and the feedback cases. Sender-domain membership came from the profiles via `search_accounts("")`. A missing account gives REQUEST_INFO for a client-domain sender (0010, 0011) and REQUEST_AUTHORIZATION otherwise (0218, 0248). Several candidates give REQUEST_INFO only if the sender is authorised for one (0024), otherwise REQUEST_AUTHORIZATION (0207, 0211, 0229).

**Changes.** Candidate accounts are computed first, then handled as above. ESCALATE now depends on legal hold only.

**Result.** Histories 23/25, unchanged. Feedback outcome agreement 1/10 to 7/10.

**Left unchanged.** Empty ledger stays REQUEST_INFO: 0019 agrees, but 0236 expects NOT_HELD. Pending 51 (0249) is still reported, since no rule explains its omission. The level-3 threshold stays. 0208, 0223, 0005 and 0022 disagree and look like operator errors.
