# NOTES

This arm had no oracle, so no oracle questions were asked.

**Rules the procedure follows (revised)**
- Account: a named account must resolve to one account. An unnamed account is used only if the sender has exactly one live entitlement; otherwise REQUEST_AUTHORIZATION.
- Authorization: the sender needs a live entitlement of level 2 or higher on the account. Level 1, none, or an unknown contact gives REQUEST_AUTHORIZATION.
- Profile: no_email_confirm gives REQUEST_AUTHORIZATION; legal_hold gives ESCALATE (after the date checks).
- Instrument: must resolve uniquely by ticker, old ticker, name or id.
- Date: explicit or relative dates; a missing date is assumed to be the sent date. Future dates need REQUEST_INFO. Weekends and holidays roll back to the previous business day.
- Figure: settled quantity from the ledger up to as_of, with splits applied. Zero or less gives NOT_HELD.
- Pending: matched instructions settling after as_of are reported whenever positive, with the latest settle date.
- Quantity claim: escalates if it differs from settled by more than 10%.

**Least sure of**
- Escalations in Q0-0004, Q0-0007 and Q0-0010 have no rule I can find; the procedure confirms them.
- The unnamed-account rule rests on one feedback case (Q0-0229).
- Ambiguous names (Q0-0006 says authorization, Q0-0012 and Q0-0019 say info) and the no_email_confirm reply in Q0-0017 conflict with other cases, so they may be operator errors.
- The 10% tolerance is consistent with most claims, but Q0-0007 and Q0-0010 (4% off) are escalated while Q0-0001 and Q0-0013 (7-8% off) are confirmed.

**Scores.** Feedback 14/14 full agreement. Histories 20/25 full agreement.
