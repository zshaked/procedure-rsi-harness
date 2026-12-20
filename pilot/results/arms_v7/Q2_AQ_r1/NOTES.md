# Notes: archive plus operator arm

Harness: outcome agreement 1504/1600 (0.940); full agreement 1503/1600 (0.939). Oracle questions used: 11 of 15.

## Rules (procedure.py)
1. Account mention resolves to exactly one account, else REQUEST_INFO.
2. Date: explicit date, "yesterday", or month-end; none means sent date (as_of_assumed). Non-business day moves to previous business day.
3. Sender entitled at level 2+ on the account, not expired at the sent date, sender domain in profile, no_email_confirm off; else REQUEST_AUTHORIZATION.
4. Instrument mention resolves to exactly one instrument, else REQUEST_INFO.
5. Date after the email: REQUEST_INFO.
6. Legal hold: ESCALATE.
7. Settled = ledger across sub-accounts up to as_of, restated by splits dated on or before as_of. Zero or negative: NOT_HELD.
8. Quoted figure must equal settled plus matched pending after as_of, or the unadjusted total when a split applies; else ESCALATE. No quoted figure, no check.
9. CONFIRMED. Pending reported only at 1,000 units or more; pending_date is the latest settle date.

## Oracle (11 used)
- A-0057 and A-0092, CONFIRMED where history says ESCALATE: accepted.
- A-0580, ESCALATE on an 8% quote gap: accepted.
- A-0000, CONFIRMED for an unauthorised sender: rejected (calibration).
- A-0686 with a guessed account: rejected (my error).
- A-0686 and A-0880, CONFIRMED on pre-split quotes: accepted. Added the unadjusted-total match.
- A-0011, REQUEST_AUTHORIZATION where history says INFO: accepted.
- U-0374, CONFIRMED on an entitlement lapsed before the request: rejected. Authorisation now uses the sent date.
- U-0816, ESCALATE for legal hold with zero holdings: accepted.
- U-0120, REQUEST_INFO for a future date: accepted.

## Least sure
- About 24 ESCALATEs with no quoted figure and about 36 INFO-versus-AUTH splits: likely operator noise.
- The 1,000-unit pending threshold (85 of 86 fit).
- Rounding for k or mm quotes (untested).
- Unknown senders: REQUEST_AUTHORIZATION by assumption.
