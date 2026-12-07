## Rules believed
1. One account must resolve; none or several gives REQUEST_INFO; no account named gives REQUEST_AUTHORIZATION.
2. Sender needs an unexpired level-3 entitlement to the account, else REQUEST_AUTHORIZATION. Checked first.
3. No date gives the sent date, as_of_assumed=true. Future, weekend or holiday dates give REQUEST_INFO.
4. Instrument must resolve to one security, else REQUEST_INFO. Legal hold gives ESCALATE; no_email_confirm gives REQUEST_AUTHORIZATION.
5. Settled = ledger quantity up to as_of. Zero gives NOT_HELD.
6. Any requester figure differing from settled gives ESCALATE. Settled of 1,000,000 or more gives ESCALATE.
7. Pending = matched instructions settling after as_of, within 30 days of the sent date.

## Oracle questions (15 used)
1. Q3-0028, level-2 access gives authorisation. Accepted.
2. Q3-0058, CONFIRMED on Saturday 31 Jan. Rejected (ask which date). Added non-business rule.
3. Q3-0123, pending 20 days out. Accepted.
4. Q3-0148, split-adjusted 2,163,600 for a later split. Rejected. Later splits no longer applied.
5. Q3-0145, CONFIRMED 2,794,890. Rejected (size escalates). Added size rule.
6. Q3-0031, CONFIRMED 1,216,563. Rejected for size. Threshold set at 1,000,000.
7. Q3-0051, future date gives REQUEST_INFO. Accepted.
8. Q3-0055, no account gives authorisation. Accepted.
9. Q3-0029, 1 Jan 2026 gives REQUEST_INFO. Accepted; added two holidays.
10. Q3-0084, no_email_confirm gives authorisation. Accepted.
11. Q3-0080, zero holding with a claimed figure. Rejected (NOT_HELD). Reordered.
12. Q3-0074, figure off by 656 units gives ESCALATE. Accepted; no tolerance.
13. Q3-0193, pending settling before sent date. Accepted.
14. Q3-0186, CONFIRMED on default date. Accepted.
15. Q3-0148, unadjusted 721,200 for a later split. Accepted.

## Least sure
- Exact size threshold (between 855,399 and 1,216,563).
- Split restatement when a split falls before as_of (untested).
- Legal hold ESCALATE (untested); pending window (20 and 81 days only).
- History Q3-0022 (INFO, not AUTH) read as an operator mistake.
