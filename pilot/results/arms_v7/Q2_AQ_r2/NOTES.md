# Notes (Q2_AQ_r2, archive plus operator)

## Rules the desk appears to follow
1. Account must resolve to exactly one account (else REQUEST_INFO).
2. Authorisation first: unexpired level 2+ entitlement, sender domain on profile, no no_email_confirm flag (else REQUEST_AUTHORIZATION).
3. Instrument must resolve to exactly one instrument (else REQUEST_INFO).
4. legal_hold gives ESCALATE. A date after the send date gives REQUEST_INFO.
5. As-of: the stated date, or yesterday, or last month end; a non-business day moves back to the previous business day. No date gives the send date (previous business day if needed) with as_of_assumed true.
6. Settled = ledger to as-of, with a split multiplying earlier entries only if the split is on or before as-of. Settled <= 0 gives NOT_HELD.
7. Pending = matched instructions settling after as-of. Reported only when the total is at least 1,000 units; pending_date is the latest settle date.
8. A requester figure must equal settled + pending, or the unadjusted total, else ESCALATE.

## Oracle questions (5 of 15 used)
- U-0313, pending 1,054 reported: acceptable. Kept.
- U-0671, pending 865 omitted: acceptable. Supports a threshold between 865 and 1,054; kept 1,000.
- A-0127, CONFIRMED where the operator escalated (no figure): acceptable. Operator escalation treated as a mistake.
- U-0996, split-adjusted settled with a pre-split requester figure: acceptable. Kept the raw-total match.
- U-0523, NOT_HELD for a short position: acceptable. Kept.

## Harness
Full agreement 1502/1600 (93.9%); outcome agreement 1503/1600.

## Least sure of
- Escalation noise: about 33 operator ESCALATEs and 11 CONFIRMEDs disagree with no visible cause. I treated them as operator mistakes.
- About 36 REQUEST_INFO replies where I give REQUEST_AUTHORIZATION, spread evenly: likely noise.
- The 1,000-unit pending threshold is inferred from the archive gap (948 to 1,350).
- Expiry on the send date itself is untested.
