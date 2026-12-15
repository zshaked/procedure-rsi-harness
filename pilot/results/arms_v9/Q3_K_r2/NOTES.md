# NOTES

No oracle in this arm; 0 oracle questions used.

## Rules the desk appears to follow
1. No unexpired entitlement, or no contact: REQUEST_AUTHORIZATION.
2. Account not resolving to exactly one account: REQUEST_INFO. No account named: use the sender's only unexpired entitlement, else REQUEST_INFO.
3. No current level-3 entitlement on the resolved account: REQUEST_AUTHORIZATION.
4. Instrument not resolvable: REQUEST_INFO.
5. Client flag no_email_confirm: REQUEST_AUTHORIZATION.
6. As-of date (given, or email date) non-business, or after the request: REQUEST_INFO.
7. legal_hold, or unmatched/cancelled instruction due on or before as-of: ESCALATE.
8. Negative settled, or mismatch with client figure: ESCALATE. Zero: NOT_HELD.
9. Otherwise CONFIRMED. Pending: matched instructions settling after as-of, up to 60 days after the request; pending_date is the latest.

## Changes made
Weekend as-of asks rather than rolls back; authorization precedes account ambiguity; fallback counts all unexpired entitlements; pending window 60 days; break rule added.

## Least sure
- Pending window: 60 days fits one boundary case; 75 days or 90 days from as-of also fit.
- Pending date: latest chosen from one case.
- Cancelled items as breaks: one case (Q3-0202).
- Q3-0204 (sub-account named, no instructions): operator ESCALATE, my rules CONFIRMED. Cause unknown.
- Q3-0022 (unentitled account, operator REQUEST_INFO): kept REQUEST_AUTHORIZATION, as Q3-0010 and Q3-0014 show authorization before the date check. Probably an operator error.
- Weekend-sent emails with no date: treated as REQUEST_INFO; no evidence.

Histories: 24/25 outcome and full. Feedback: 10/11 outcome.
