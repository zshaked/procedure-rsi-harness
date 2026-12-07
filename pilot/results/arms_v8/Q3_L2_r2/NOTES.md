# Notes (improved procedure)

Rules the desk appears to follow:
- Resolve the account (ID, sub-account ID, name); an ambiguous name is REQUEST_INFO only if the sender has standing on a candidate, otherwise REQUEST_AUTHORIZATION.
- Authorisation needs a current level-3 entitlement to the account, and it is checked before the date. Profile no_email_confirm gives REQUEST_AUTHORIZATION; legal_hold gives ESCALATE.
- Figures are account totals across all custody sub-accounts, with corporate-action splits applied. Settled = trades on or before the as-of date.
- Pending = matched instructions settling after the as-of date and within a window of the email date. Unmatched and cancelled instructions are ignored.
- A client-stated figure that differs from settled gives ESCALATE. No date named means the as-of date is the email date (as_of_assumed).

Changed:
- Removed the settlement-break ESCALATE. Feedback Q3-0228, Q3-0233 and Q3-0234 all had unmatched or cancelled instructions before the as-of date, and the operator confirmed or gave NOT_HELD. No history supports it.
- Pending horizon changed from 90 days after the as-of date to 30 days after the email date. Q3-0210 (35 days after the email, not reported) and Q3-0008 (7 days, reported) fit this; the old rule did not.

Least sure of:
- Q3-0204 (sub-account SA-387788 named; operator ESCALATE). I kept the account-total CONFIRMED, judging the escalation an operator error. A sub-account-scoped escalation rule would change about 21 unlabeled emails.
- Q3-0022 (all three details given, operator REQUEST_INFO). I treat it as an operator error. It is the only history where a non-business-day date beats an authorisation failure.
- The 30-day pending window is only bounded by the data (between 11 and 35 days).
- Negative balance and figure-mismatch ESCALATE rules, and the future-date REQUEST_INFO rule, have little or no history support.
