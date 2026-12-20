# Notes: revised procedure (Q3_L2_r1)

## Rules the desk appears to follow
- Account: named account resolved via tools (ID, sub-account, name, short name); ambiguous names ask for info only when the requester is known for a candidate; otherwise authorization.
- Authorization: a live level-3 entitlement to the account, else REQUEST_AUTHORIZATION.
- Position: settled quantity at the as-of date, summed over all custody sub-accounts and split-adjusted.
- As-of: the date stated in the email, or the sent date if none is given; relative phrases resolve to a business date.
- Pending: only matched instructions settling after the as-of date and within about a month of the request are reported (the histories fit anything from 11 to 34 days).
- Figure: a client-quoted quantity that differs from the settled position is an ESCALATE.

## What I changed and why
1. Pending window 60 days to 30 days. Q3-0210 (matched 348 settling 35 days after the request) was not reported by the operator, while Q3-0233 (11 days) was.
2. Break rule: "unmatched settling on/before as-of" to "cancelled settling on/before as-of". Q3-0233 had an unmatched instruction 36 days before the as-of date and the operator confirmed. Q3-0202 had two cancelled instructions before the as-of date and the operator escalated. No history case contradicts the cancelled rule.

Result: histories unchanged at 24/25 outcome and full agreement. On the four feedback emails the revision now agrees on three (Q3-0202, Q3-0210, Q3-0233).

## Least sure of
- Q3-0204 (sub-account SA-387788, forwarded request): ESCALATE in the operator reply, but I found no data signal (no break, figure, legal hold or domain mismatch). It may be an operator error or a sub-account rule. I did not add a sub-account rule: there is one example, and about 20 unlabeled emails name sub-accounts.
- Q3-0022 (history, named ID with no entitlement, requester entitled to another account): operator said REQUEST_INFO; the procedure says REQUEST_AUTHORIZATION, consistent with comparable cases (Q3-0005, Q3-0016). Probably an operator mistake.
- The cancelled-break rule rests on one example; the 30-day window is inferred from a narrow range.
