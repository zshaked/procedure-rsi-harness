# CHANGE

**Pattern in feedback.** Seven of the eight feedback disagreements have an as-of date on a weekend or market holiday (e.g. Sat 4 Apr 2026, Good Friday 3 Apr 2026). The operator used the previous business day each time; the procedure answered REQUEST_INFO. The eighth (Q2-0218) is covered below.

**Wrong rule.** In `respond()`, a `return out('REQUEST_INFO', ...)` sat directly before the roll-back loop, making the loop unreachable. Two histories (Q2-0006, Q2-0017) disagreed for the same reason.

**Change.** The non-business-day branch now sets `as_of` to `cal['previous_business_day']` and continues.

**Checks.** Harness went from 23/25 to 25/25 full agreement. All seven rollback feedback cases match on outcome and every field. Of 175 unlabeled requests, 26 outcomes changed, all from REQUEST_INFO.

**Also changed.** `parse_date` returned None for a date at a line end with no punctuation, silently falling back to the sent date. It also failed on ordinals, weekday names with commas, "today" and slash-year dates. Rewritten to handle these.

**Not changed.** Q2-0218 has a lapsed entitlement; the operator replied REQUEST_INFO. Other lapsed or missing entitlements get REQUEST_AUTHORIZATION (Q2-0009), so I judge Q2-0218 a likely operator error.

**Uncertain.** The `pend > 1000` threshold: 771 was not reported (Q2-0229), 6,931 was (Q2-0200).
