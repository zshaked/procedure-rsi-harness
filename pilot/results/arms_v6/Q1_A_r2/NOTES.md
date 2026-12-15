# NOTES (archive arm, no oracle)

## Rules the desk appears to follow
1. Forwarded messages: ignore the From/Date header lines; the header date is not the position date.
2. Account must resolve to exactly one account; zero or several matches give REQUEST_INFO.
3. Sender's email domain must be in the account's profile domains, and the sender needs an unexpired level-3+ entitlement to that account (expiry vs sent date). Otherwise REQUEST_AUTHORIZATION (checked before INFO).
4. Instrument must resolve to one instrument (ticker, old ticker, name or id), else REQUEST_INFO.
5. Dates: explicit formats, "yesterday" = sent minus 1 day, "end of last month"/"month-end" = previous month's last day. No date gives REQUEST_INFO. A weekend or holiday as_of gives REQUEST_INFO; a future as_of gives REQUEST_INFO.
6. Settled = ledger sum over all sub-accounts up to as_of, split-adjusted for splits on or before as_of. Settled <= 0 gives NOT_HELD.
7. Pending = matched instructions settling after as_of; summed, with the latest settle date.
8. A quoted quantity more than 5% away from settled gives ESCALATE; otherwise CONFIRMED.

## Oracle questions
None (archive arm). No changes were driven by oracle answers.

## Least sure of
- About 30 ESCALATE cases (mostly with no quantity or an exact match) are unexplained; treated as operator noise.
- The 5% tolerance is inferred from the gap distribution.
- Ambiguous accounts: INFO is the majority, but about 16% get AUTHORIZATION.
- No-date emails: about 43 get INFO versus 3 confirmed on the sent date; chose INFO.
- Legal-hold and no-email profiles show no visible effect; no special rule.
- About 42 unauthorised-looking requests got INFO from operators; unexplained.
