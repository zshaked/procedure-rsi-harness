# NOTES (archive-only arm; 0 oracle questions used)

Harness: outcome agreement 1501/1600 (93.8%); full agreement 1500/1600 (93.8%).

## Rules the procedure follows
- Authorised only with a non-expired level >= 2 entitlement on the account, sender domain in the client's domains, and no_email_confirm false. Otherwise REQUEST_AUTHORIZATION.
- Account: unique mention match, else a unique account named in the body. Ambiguous or missing gives REQUEST_INFO. Missing instrument gives REQUEST_INFO.
- Date after sent gives REQUEST_INFO. Relative dates ("yesterday", "end of last month", "month-end") resolve against sent. No date uses sent with as_of_assumed=true.
- as_of = requested date, moved back to the previous business day if it is a weekend or holiday.
- Quantity = ledger rows across all sub-accounts up to as_of, with rows before a split on or before as_of multiplied by its ratio. Quantity <= 0 gives NOT_HELD.
- Legal hold gives ESCALATE once authorised.
- Stated figure: equal to settled, or to settled plus pending, gives CONFIRMED. Equal to settled while pending exists, or any other figure, gives ESCALATE. No stated figure gives CONFIRMED.
- Pending = matched instructions settling after as_of, reported with the latest settle date when the total is >= 1000.

## Least sure of
- Pending threshold of 1000: reported totals run from 1350 up, unreported ones up to 948. The cut is a guess.
- Residual errors (about 6%) look like operator noise: ESCALATE on no-figure emails, CONFIRMED on mismatched figures, INFO versus AUTH for level-1 or unentitled senders. No rule separated them.
- Body-scan fallback when mentions are missing; "today" (absent from histories); regex stated-figure parsing.

## Process
- Early exploration printed the first 1.5 KB of state.json with head. No rule came from it; procedure.py reads state only through tools.
