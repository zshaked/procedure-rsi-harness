# NOTES

## Rules the desk appears to follow
1. Account: unique match on the mention; ambiguous or unknown gives REQUEST_INFO. No account named: the sender's single live entitlement.
2. Authorization: live level-3 entitlement to that account, else REQUEST_AUTHORIZATION. Expired entitlements do not count.
3. Instrument: unique match, else REQUEST_INFO.
4. Legal hold: ESCALATE (untested).
5. no_email_confirm: REQUEST_AUTHORIZATION.
6. Non-business date: REQUEST_INFO. No date: sent date, as_of_assumed true.
7. Settled: all sub-accounts up to as_of. Splits on or before as_of scale earlier entries (untested).
8. Quoted figure equal to settled or settled plus pending: confirm. Otherwise ESCALATE, including settled 0.
9. Settled above 1,000,000: ESCALATE.
10. Settled 0: NOT_HELD.
11. Pending: earliest matched instruction settling after as_of, within 75 days of sent.

## Oracle questions (14 of 15 used)
1. Q3-0022 RA (operator said REQUEST_INFO): acceptable.
2. Q3-0127 CONFIRMED on a Saturday: rejected (non-business date).
3. Q3-0127 REQUEST_INFO: acceptable.
4. Q3-0080 ESCALATE (quote vs zero holding): acceptable.
5. Q3-0074 ESCALATE (quote = settled + pending): rejected, "fine to confirm with settled". Now CONFIRMED with pending.
6. Q3-0145 CONFIRMED, split-adjusted 2,794,890: rejected (size).
7. Q3-0031 CONFIRMED 1,216,563: rejected (size). Now ESCALATE.
8. Q3-0145 CONFIRMED raw 1,051,242: rejected (size). Threshold between 855,399 and 1,051,242; 1,000,000 chosen.
9. Q3-0031 ESCALATE: acceptable.
10. Q3-0123 CONFIRMED with pending 13,615 (20 days after sent): acceptable.
11. Q3-0046 CONFIRMED with pending 39,948 (68 days after sent): acceptable. Window set to 75.
12. Q3-0062 ESCALATE (account inferred from sole entitlement): acceptable.
13. Q3-0053 RA (expired entitlement): acceptable.
14. Q3-0026 RA (level 2): acceptable.

## Least sure of
- Size threshold (855k to 1.05M).
- Pending window (68 to 80 days from sent).
- Split adjustment before as_of; legal hold; unparsed month-end phrasing.
- Settled-plus-pending quote matching rests on one case.
