# Notes (policy-first arm)

## Rules the procedure follows
1. Account and instrument must each resolve to exactly one record, else REQUEST_INFO.
2. As-of date: a stated date (ISO, US m/d/yyyy, "d Mon yyyy", etc.), "yesterday", or "end of last month" / "last day of last month" / "month-end". No date means the sent date (as_of_assumed true). A non-business day moves back to the previous business day.
3. Authorization: sender domain in the client profile's domains AND an unexpired entitlement of level 2 or more to the account, else REQUEST_AUTHORIZATION. This check comes before the flags below.
4. Legal hold (or no_email_confirm) on an authorized request gives ESCALATE.
5. Desk quantity: ledger summed over all sub-accounts up to as_of. A split on or before as_of multiplies earlier entries by its ratio.
6. Pending: matched instructions settling after as_of, summed; pending_date is the latest settle date. Unmatched and cancelled are ignored.
7. A quoted client figure must equal settled + pending, else ESCALATE. Zero holding gives NOT_HELD; otherwise CONFIRMED.

## Oracle questions (14 of 15 used)
- Q2-0036, AUTH (entitled level 2, non-client domain): acceptable. Kept domain rule.
- Q2-0096, CONFIRMED on legal-hold account: rejected ("goes to escalation"). Added ESCALATE.
- Q2-0123, NOT_HELD: acceptable.
- Q2-0025, pending settling after as_of but before sent: acceptable.
- Q2-0186, "last day of last month": acceptable. Fixed phrase handling (it had defaulted to sent date).
- Q2-0006, CONFIRMED: rejected. My typed response had pending null in error. Led to rule 7; ESCALATE now matches the operator.
- Q2-0135, weekend date, exact match: acceptable.
- Q2-0089, first ask: wrong instrument ID typed by hand, rejected. Retry with exact output: acceptable (pending summed, latest date).
- Q2-0097, CONFIRMED with matched pending: rejected. ESCALATE then accepted, confirming rule 7.
- Q2-0177, AUTH for unauthorized sender on legal-hold account: acceptable. Moved authorization before flags.
- Q2-0053, month-end: acceptable. Q2-0055, undated, sent on a holiday: acceptable.

## Least sure
- no_email_confirm giving ESCALATE: no history or unlabeled case tests it.
- Rule 7 only tested where the figure equals settled, not pending; a figure equal to the total is untested.
- Domain rule rests on one history (Q2-0014) plus one oracle answer.
- NOT_HELD with a nonzero client figure (goes to ESCALATE) is untested.
- Entitlement expiry checked against sent date, not as_of.
- Figure parsing needs a cue word (figure, show, have); other phrasings may be missed.
- Unknown sender (no contact record) gives REQUEST_AUTHORIZATION; no data either way.
