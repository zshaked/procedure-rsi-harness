# Worked repair examples

Each example is a past repair of a procedure for a DIFFERENT desk, whose rules and thresholds differ from this one. The values in them do not apply here. What carries over is how the repairer went from the feedback to the faulty rule, checked it against the histories, and changed the rule rather than individual emails.

### Example 1

The repairer's own note:

# CHANGE

**Pattern in feedback.** Most of the ten feedback emails were CONFIRMED or NOT_HELD replies that the old procedure turned into REQUEST_AUTHORIZATION. Each of those contacts held a level-2 entitlement on the account. The old gate required level 3.

**Wrong rules in procedure.py.**
1. The authorization gate was `lvl < 3`. The desk acts on level 2, and level 1 is still insufficient (Q0-0023 in histories).
2. With no account named, the procedure returned REQUEST_INFO whenever the sender had more than one live entitlement. Q0-0229 shows that when none of those accounts holds the named security, the desk asks for authorization.
3. `no_email_confirm` returned REQUEST_AUTHORIZATION. Q0-0017 (histories) shows REQUEST_INFO for that flag. This rests on one case.

**How I checked.** I dumped entitlement levels, profile flags, instrument matches and ledger holdings for every history and feedback case. I then re-ran harness.py after each change, and checked feedback outcomes and fields directly.

**Changes.**
- Gate changed to `lvl < 2`.
- Unnamed account: narrow live entitlements to accounts with ledger rows for the security. One holding account is used; none gives REQUEST_AUTHORIZATION; several, or no identifiable security, gives REQUEST_INFO.
- `no_email_confirm` now returns REQUEST_INFO.

**Result.** Harness outcome and full agreement went from 14/25 to 21/25. Feedback outcome agreement is 10/10, with fields matching. Still unexplained: three histories ESCALATE replies (Q0-0004, Q0-0007, Q0-0010), and the Q0-0006 AUTHORIZATION reply, which conflicts with the ambiguity-gives-INFO pattern of Q0-0012 and Q0-0019.

The change it made:

```diff
--- before.py
+++ after.py
@@ -57,6 +57,16 @@
     ref = request['mentions']['account_text']
     if ref is None:
+        iname = request['mentions']['instrument_text']
         if len(live) == 1:
             accts = live
+        elif len(live) > 1 and iname:
+            # no account named: the sender's live entitlements that actually hold the security
+            ins0 = tools.search_instruments(iname)
+            if len(ins0) != 1:
+                return out('REQUEST_INFO')
+            held = [a for a in live if tools.get_ledger(a, ins0[0]['id'])]
+            if not held:
+                return out('REQUEST_AUTHORIZATION')
+            accts = held
         else:
             return out('REQUEST_INFO')
@@ -69,9 +79,9 @@
         return out('REQUEST_AUTHORIZATION')
     lvl = max([e['level'] for e in ents if e['account_id'] == aid and e['expires'] >= sent] or [0])
-    if lvl == 0 or lvl < 3:
+    if lvl < 2:
         return out('REQUEST_AUTHORIZATION')
     prof = tools.get_client_profile(aid)
     if prof['no_email_confirm']:
-        return out('REQUEST_AUTHORIZATION')
+        return out('REQUEST_INFO')
     iref = request['mentions']['instrument_text']
     if not iref:
```

### Example 2

The repairer's own note:

# CHANGE

**Pattern in the feedback.** Five of the six feedback emails are CONFIRMED replies where the desk also reports pending settlements of 423 to 894 units. The procedure reported pending only above 1,000. Every feedback pending figure is the sum of matched instructions settling after the as-of date, and the pending date is the latest of them. Q0-0018 in histories shows the same sum rule at 61,344. No history has a matched future instruction that the operator left out.

**Wrong rule 1 (pending threshold).** `if pend > 1000:` was the wrong test. Changed to `if pend > 0:`.

**Wrong rule 2 (no account named).** The procedure returned REQUEST_INFO whenever the sender had more than one authorised account. Feedback Q0-0229 has no account named, and the operator replied REQUEST_AUTHORIZATION. None of the sender's three authorised accounts holds VLU. Changed to: candidates are the sender's unexpired level-2+ entitlements; if several, keep those holding the named security; none holding it means REQUEST_AUTHORIZATION; one means use it; several means REQUEST_INFO. The single-candidate path is unchanged.

**Checks.** The harness is unchanged at 20/25 outcome and full agreement, so no history regressed. All six feedback cases now match on outcome and fields. The revised procedure runs on all 175 unlabeled requests without errors.

**Not changed.** The five history disagreements remain: three ESCALATE replies (Q0-0004, Q0-0007, Q0-0010) whose trigger I could not find, Q0-0006 (ambiguous name, operator AUTH), and Q0-0017 (no_email_confirm, operator REQUEST_INFO). The no-account rule rests on one case.

The change it made:

```diff
--- before.py
+++ after.py
@@ -57,8 +57,17 @@
     ref = request['mentions']['account_text']
     if ref is None:
-        if len(live) == 1:
-            accts = live
-        else:
-            return out('REQUEST_INFO')
+        # No account named: the sender's own authorised accounts (level >= 2) are the candidates.
+        cands = sorted({e['account_id'] for e in ents if e['expires'] >= sent and e['level'] >= 2})
+        if len(cands) > 1 and request['mentions']['instrument_text']:
+            insts0 = tools.search_instruments(request['mentions']['instrument_text'])
+            if len(insts0) == 1:
+                # Keep only candidates that actually hold the named security.
+                held = [a for a in cands if sum(t['qty'] for t in tools.get_ledger(a, insts0[0]['id'])) > 0]
+                if not held:
+                    return out('REQUEST_AUTHORIZATION')
+                cands = held
+        if not cands:
+            return out('REQUEST_AUTHORIZATION')
+        accts = cands
     else:
         accts = [a['id'] for a in tools.search_accounts(ref)]
@@ -120,5 +129,5 @@
         if not (presplit is not None and sq == presplit) and abs(sq - basis) / basis > 0.10000000000100001:
             return out('ESCALATE', **common)
-    if pend > 1000:
+    if pend > 0:
         return out('CONFIRMED', pending=pend, pending_date=pdate, **common)
     return out('CONFIRMED', **common)
```

### Example 3

The repairer's own note:

# CHANGE

**Pattern in the feedback.** Most of the 14 disagreements were REQUEST_AUTHORIZATION where the operator confirmed, and the senders held level-2 entitlements. Other misses were pending quantities below 1,000 that operators reported, weekend or holiday dates that operators rolled back to the previous business day, a legal-hold escalation, and an unnamed account that operators sent to authorization.

**Wrong rules in procedure.py.**
1. Authorization required level 3; level 2 is enough (level 1 is not). Changed to `lvl < 2`.
2. Pending was reported only above 1,000 units. Operators report any positive matched pending quantity. Changed to `pend > 0`.
3. The non-business-day rollback sat after a `return`, so it never ran and such requests returned REQUEST_INFO. Now it uses `previous_business_day` from `get_calendar`.
4. An unnamed account with more than one live entitlement returned REQUEST_INFO. Changed to REQUEST_AUTHORIZATION, unless exactly one live entitlement identifies the account.

**How I checked.** I compared each feedback email's reply fields with the procedure output in a scratch script. Feedback now agrees 14/14. Harness moved from 14/25 to 20/25 full agreement.

**Left unresolved.** Q0-0004, Q0-0007 and Q0-0010 are ESCALATE in the histories but CONFIRMED in my procedure. I could not find a rule that separates them from confirmed cases. Q0-0006 (ambiguous name, REQUEST_AUTHORIZATION) and Q0-0017 (no_email_confirm account, REQUEST_INFO) conflict with other rules, so they may be operator errors.

The change it made:

```diff
--- before.py
+++ after.py
@@ -57,8 +57,10 @@
     ref = request['mentions']['account_text']
     if ref is None:
+        # No account named: only a single live entitlement identifies the account;
+        # otherwise the sender cannot be shown to be authorised for a specific account.
         if len(live) == 1:
             accts = live
         else:
-            return out('REQUEST_INFO')
+            return out('REQUEST_AUTHORIZATION')
     else:
         accts = [a['id'] for a in tools.search_accounts(ref)]
@@ -69,5 +71,6 @@
         return out('REQUEST_AUTHORIZATION')
     lvl = max([e['level'] for e in ents if e['account_id'] == aid and e['expires'] >= sent] or [0])
-    if lvl == 0 or lvl < 3:
+    # Level 2 is sufficient; level 1 (or none) needs authorisation.
+    if lvl < 2:
         return out('REQUEST_AUTHORIZATION')
     prof = tools.get_client_profile(aid)
@@ -89,9 +92,6 @@
     cal = tools.get_calendar(as_of)
     if not cal['business_day']:
-        return out('REQUEST_INFO', account_id=aid, instrument_id=iid)
-        d = dt.date.fromisoformat(as_of)
-        while not tools.get_calendar(d.isoformat())['business_day']:
-            d -= dt.timedelta(days=1)
-        as_of = d.isoformat()
+        # Weekends and market holidays roll back to the previous business day.
+        as_of = cal['previous_business_day']
     if prof['legal_hold']:
         return out('ESCALATE', account_id=aid, instrument_id=iid)
@@ -121,5 +121,6 @@
         if not (presplit is not None and sq == presplit) and abs(sq - basis) / basis > 0.10000000000100001:
             return out('ESCALATE', **common)
-    if pend > 1000:
+    # Any matched, not-yet-settled quantity is reported, however small.
+    if pend > 0:
         return out('CONFIRMED', pending=pend, pending_date=pdate, **common)
     return out('CONFIRMED', **common)
```

### Example 4

The repairer's own note:

# CHANGE: sender-domain check at the authorization gate

**Pattern in feedback.** Eight of nine feedback emails had operators reply REQUEST_AUTHORIZATION where the procedure confirmed or escalated. In each, the sender's domain is not among the domains the client profile registers for the account (`profiles[account]["domains"]`). Examples: yahoo, proton and gmail senders, and look-alikes such as brightwaterfunds.com against brightwateram.com. The contact's entitlement was live, so the check passed. The domain was computed (`dom`) but never used.

**Wrong rule.** The authorization gate checked only entitlement level and the `no_email_confirm` flag, not that the sender belongs to the client.

**Check.** Histories: 25/25 full agreement (was 24/25); the fixed history is Q2-0014, a proton.me sender previously answered NOT_HELD. Feedback: 8 of 9 match. Unlabeled: 17 requests change, all to REQUEST_AUTHORIZATION, each with an unregistered sender domain.

**Change.** In `procedure.py`, after the `no_email_confirm` check, a sender domain (case-insensitive) absent from the profile's domains now returns REQUEST_AUTHORIZATION. It sits before the missing-instrument REQUEST_INFO, a judgement with no direct history evidence.

**Residual.** Q2-0218 (operator REQUEST_INFO, procedure REQUEST_AUTHORIZATION) has an expired level-3 entitlement, conflicting with the expired level-1 case Q2-0009. I treat it as a likely operator error and did not special-case it.

The change it made:

```diff
--- before.py
+++ after.py
@@ -71,4 +71,8 @@
     if prof['no_email_confirm']:
         return out('REQUEST_AUTHORIZATION')
+    # The sender's email domain must be one the client has registered; otherwise the
+    # desk asks for authorization even when the contact holds a live entitlement.
+    if dom.lower() not in {d.lower() for d in prof['domains']}:
+        return out('REQUEST_AUTHORIZATION')
     iref = request['mentions']['instrument_text']
     if not iref:
```

### Example 5

The repairer's own note:

# CHANGE

**Pattern in feedback.** Seven of the eight feedback disagreements have an as-of date on a weekend or market holiday (e.g. Sat 4 Apr 2026, Good Friday 3 Apr 2026). The operator used the previous business day each time; the procedure answered REQUEST_INFO. The eighth (Q2-0218) is covered below.

**Wrong rule.** In `respond()`, a `return out('REQUEST_INFO', ...)` sat directly before the roll-back loop, making the loop unreachable. Two histories (Q2-0006, Q2-0017) disagreed for the same reason.

**Change.** The non-business-day branch now sets `as_of` to `cal['previous_business_day']` and continues.

**Checks.** Harness went from 23/25 to 25/25 full agreement. All seven rollback feedback cases match on outcome and every field. Of 175 unlabeled requests, 26 outcomes changed, all from REQUEST_INFO.

**Also changed.** `parse_date` returned None for a date at a line end with no punctuation, silently falling back to the sent date. It also failed on ordinals, weekday names with commas, "today" and slash-year dates. Rewritten to handle these.

**Not changed.** Q2-0218 has a lapsed entitlement; the operator replied REQUEST_INFO. Other lapsed or missing entitlements get REQUEST_AUTHORIZATION (Q2-0009), so I judge Q2-0218 a likely operator error.

**Uncertain.** The `pend > 1000` threshold: 771 was not reported (Q2-0229), 6,931 was (Q2-0200).

The change it made:

```diff
--- before.py
+++ after.py
@@ -3,34 +3,44 @@
 import datetime as dt
 import re
-MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
+MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m} | {'sept': 9}
+
+def _clean_date_text(t: str) -> str:
+    t = re.sub(r'\b(\d{1,2})(st|nd|rd|th)\b', r'\1', t, flags=re.I)
+    t = re.sub(r'\b(close of business|end of day)\b', '', t, flags=re.I)
+    t = re.sub(r'\b(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day)?\b\.?,?', '', t, flags=re.I)
+    t = re.sub(r'^\s*on\s+', '', t, flags=re.I)
+    return re.sub(r'\s+', ' ', t).strip(' ,.?;')
 
 def parse_date(body: str, sent: str) -> str | None:
     s = dt.date.fromisoformat(sent)
     b = body
-    if re.search('end of last month|month-end|last day of last month', b):
+    if re.search('end of last month|month-end|last day of last month', b, re.I):
         return (dt.date(s.year, s.month, 1) - dt.timedelta(days=1)).isoformat()
-    m = re.search('(?:as of|as at|position date)\\s+(.*?)(?:[.?]\\s|[.?]$|\\.\\n|\\?\\n|$)', b)
+    m = re.search(r'(?:as of|as at|position date)\s+', b, re.I)
     if not m:
         return None
-    t = m.group(1).strip().rstrip('.?')
-    if t.startswith('yesterday'):
+    cand = b[m.end():m.end() + 80]
+    t = re.split(r'\n|[?!;]|\.(?:\s|$)', cand)[0]
+    t = _clean_date_text(t)
+    tl = t.lower()
+    if tl.startswith('yesterday'):
         return (s - dt.timedelta(days=1)).isoformat()
-    t = t.replace('close of business ', '')
-    for pat in ('(\\d{4})-(\\d{2})-(\\d{2})',):
-        mm = re.match(pat, t)
+    if tl.startswith('today') or tl.startswith('now'):
+        return s.isoformat()
+    try:
+        mm = re.match(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', t)
         if mm:
             return dt.date(int(mm[1]), int(mm[2]), int(mm[3])).isoformat()
-    mm = re.match('(\\d{1,2})/(\\d{1,2})/(\\d{4})', t)
-    if mm:
-        return dt.date(int(mm[3]), int(mm[1]), int(mm[2])).isoformat()
-    mm = re.match('(\\d{1,2})-([A-Za-z]{3})-(\\d{4})', t)
-    if mm:
-        return dt.date(int(mm[3]), MONTHS[mm[2].lower()], int(mm[1])).isoformat()
-    mm = re.match('([A-Za-z]+) (\\d{1,2}), (\\d{4})', t)
-    if mm:
-        return dt.date(int(mm[3]), MONTHS[mm[1].lower()], int(mm[2])).isoformat()
-    mm = re.match('(?:[A-Za-z]{3} )?(\\d{1,2}) ([A-Za-z]+) (\\d{4})', t)
-
... [diff truncated]
```

### Example 6

The repairer's own note:

# CHANGE.md

**Pattern in feedback.** Most disagreements were requests dated on a weekend or market holiday (returned REQUEST_INFO, but the desk rolls back to the previous business day), level-2 entitlements the desk confirms, and senders on domains the client profile does not list (confirmed, but the desk refuses them).

**Wrong rules in procedure.py.**
1. The roll-back block sat after a `return`, so it never ran. Now `as_of = cal['previous_business_day']`.
2. Authorization threshold was `lvl < 3`. Now `lvl < 2`; level 1 is still refused.
3. No sender-domain check. Added `dom not in prof['domains']` (REQUEST_AUTHORIZATION), plus a guard for a missing profile.

**How I checked.** I tabulated sender domain, profile domains, live entitlement level and reply for all 44 histories and feedback emails. The three rules explain the replies except one case (below). Harness: 21/25 to 25/25 full agreement. Feedback set: 18/19 agree, against 0/19 before. Unlabeled requests run with no exceptions.

**Left open.** Q2-0218 (only entitlement expired 2026-03-10) got REQUEST_INFO. The other expired-entitlement case got REQUEST_AUTHORIZATION, so I kept that and treat Q2-0218 as a likely operator error.

The change it made:

```diff
--- before.py
+++ after.py
@@ -66,8 +66,10 @@
         return out('REQUEST_AUTHORIZATION')
     lvl = max([e['level'] for e in ents if e['account_id'] == aid and e['expires'] >= sent] or [0])
-    if lvl == 0 or lvl < 3:
+    if lvl < 2:
         return out('REQUEST_AUTHORIZATION')
     prof = tools.get_client_profile(aid)
-    if prof['no_email_confirm']:
+    if prof is None or prof['no_email_confirm']:
+        return out('REQUEST_AUTHORIZATION')
+    if dom not in prof['domains']:
         return out('REQUEST_AUTHORIZATION')
     iref = request['mentions']['instrument_text']
@@ -86,9 +88,5 @@
     cal = tools.get_calendar(as_of)
     if not cal['business_day']:
-        return out('REQUEST_INFO', account_id=aid, instrument_id=iid)
-        d = dt.date.fromisoformat(as_of)
-        while not tools.get_calendar(d.isoformat())['business_day']:
-            d -= dt.timedelta(days=1)
-        as_of = d.isoformat()
+        as_of = cal['previous_business_day']
     if prof['legal_hold']:
         return out('ESCALATE', account_id=aid, instrument_id=iid)
```

### Example 7

The repairer's own note:

# CHANGE

**Pattern in the feedback.** Two of the three emails (Q4-0223, Q4-0237) name no account. The sender's domain matched a single live level-3 entitlement, and the desk still asked for the account (REQUEST_INFO). The procedure instead filled in that account from the lone entitlement.

**Wrong rule.** In `respond`, when `account_text` was None the code set `accts = live` if the contact had exactly one live entitlement. The desk does not infer the account. The fix requires a named account: after the domain check, a missing `account_text` returns REQUEST_INFO.

**Checks.** The domain check still runs first, so Q4-0009 (gmail sender, no account named) stays REQUEST_AUTHORIZATION. Harness full agreement is 25/25 before and after. Q4-0223 and Q4-0237 now match the operator. On the 175 unlabeled emails, 4 outcomes change, all with a null account: two CONFIRMED and one NOT_HELD become REQUEST_INFO, and one REQUEST_AUTHORIZATION (a level-1 contact) becomes REQUEST_INFO.

**Not changed.** Q4-0202 (lapsed level-1 entitlement, operator REQUEST_INFO) still gets REQUEST_AUTHORIZATION. Every other requester without a live entitlement to the named account gets REQUEST_AUTHORIZATION (Q4-0005, Q4-0018, Q4-0020). I judge this reply likely an operator mistake. I did not add a special case for it. Five unlabeled emails come from contacts with no live entitlement and are affected by this choice.

**Least sure of.** Whether the desk sends REQUEST_INFO or REQUEST_AUTHORIZATION when the account is missing and the level is 1.

The change it made:

```diff
--- before.py
+++ after.py
@@ -60,11 +60,7 @@
         return out('REQUEST_AUTHORIZATION')
     ref = request['mentions']['account_text']
-    if ref is None:
-        if len(live) == 1:
-            accts = live
-        else:
-            return out('REQUEST_INFO')
-    else:
-        accts = [a['id'] for a in tools.search_accounts(ref)]
+    if not ref:
+        return out('REQUEST_INFO')
+    accts = [a['id'] for a in tools.search_accounts(ref)]
     if len(accts) != 1:
         return out('REQUEST_INFO')
```

### Example 8

The repairer's own note:

# CHANGE

**Pattern in the feedback.** Three of the four feedback emails (Q4-0203, Q4-0207, Q4-0248) have no position date in the body. The old procedure assumed the sent date and confirmed. The operators answered REQUEST_INFO and filled in the account and instrument. Two history rows (Q4-0014, Q4-0016) show the same pattern, so five of six disagreements are this one case. The fourth feedback email (Q4-0202) comes from a sender whose only entitlement lapsed on 2026-01-14. The operator answered REQUEST_INFO with no fields filled.

**Wrong rules in procedure.py.**
1. The `as_of is None` branch set `as_of = sent` with `as_of_assumed = True`. No history row shows an assumed date, so the desk asks for one instead.
2. A known sender with no live entitlement returned REQUEST_AUTHORIZATION. The one data point for this path is Q4-0202, which got REQUEST_INFO. Unknown senders keep REQUEST_AUTHORIZATION, since there is no evidence for them.

**How I checked.** I ran harness.py on all 25 histories and checked the four feedback rows against their operator fields. I also read the 175 unlabeled emails and counted the new outcomes. Lapsed-only senders appear 5 times there.

**Changes.**
- A missing or unreadable date now returns REQUEST_INFO, with account and instrument filled when resolved.
- Lapsed-only senders return REQUEST_INFO with empty fields.
- Date parsing is case-insensitive, accepts "today", "on ...", ordinal suffixes, and "end of previous month".
- Quantity parsing is case-insensitive.

**Result.** Harness outcome and full agreement are both 25/25. The four feedback rows now match on outcome and fields.

**Least sure of.** The lapsed-sender rule rests on one row, and Q4-0202 may be an operator error. Accounts with no_email_confirm set (4 unlabeled emails) are still not handled, because no history shows what the desk does for them.

The change it made:

```diff
--- before.py
+++ after.py
@@ -8,13 +8,18 @@
     s = dt.date.fromisoformat(sent)
     b = body
-    if re.search('end of last month|month-end|last day of last month', b):
+    if re.search('end of (?:the )?last month|end of (?:the )?previous month|last month-end|month-end|last day of last month', b, re.I):
         return (dt.date(s.year, s.month, 1) - dt.timedelta(days=1)).isoformat()
-    m = re.search('(?:as of|as at|position date)\\s+(.*?)(?:[.?]\\s|[.?]$|\\.\\n|\\?\\n|$)', b)
+    m = re.search('(?:as of|as at|position date)\\s+(.*?)(?:[.?]\\s|[.?]$|\\.\\n|\\?\\n|$)', b, re.I)
     if not m:
         return None
-    t = m.group(1).strip().rstrip('.?')
+    t = m.group(1).strip().rstrip('.?').lower()
     if t.startswith('yesterday'):
         return (s - dt.timedelta(days=1)).isoformat()
-    t = t.replace('close of business ', '')
+    if t.startswith('today'):
+        return s.isoformat()
+    t = re.sub('^(?:close of business|close|cob|end of day)\\s+(?:on\\s+)?', '', t)
+    t = re.sub('^on\\s+', '', t)
+    t = re.sub('(\\d{1,2})(?:st|nd|rd|th)\\b', '\\1', t)
+    t = t.title()
     for pat in ('(\\d{4})-(\\d{2})-(\\d{2})',):
         mm = re.match(pat, t)
@@ -36,5 +41,5 @@
 
 def parse_qty(body: str) -> int | None:
-    m = re.search('(?:records show|We have|our figure is|We show)\\s+([\\d,\\.]+)(k|mm)?', body)
+    m = re.search('(?:records show|we have|our figure is|we show)\\s+([\\d,\\.]+)(k|mm)?', body, re.I)
     if not m:
         return None
@@ -55,6 +60,9 @@
     ents = tools.get_entitlements(c['contact_id']) if c else []
     live = sorted({e['account_id'] for e in ents if e['expires'] >= sent})
-    if c is None or not live:
+    if c is None:
         return out('REQUEST_AUTHORIZATION')
+    if not live:
+        # known sender whose entitlements have all lapsed: operator asks for clarification
+        return out('REQUEST_INFO')
     if not any((dom in tools.get_client_profile(a)['domains'] for a in live)):
         return out('REQUEST_AUTHORIZATION')
@@ -82,8 +90,9 @@
         return out('REQUEST_INFO', account_id=aid)
     iid = insts[0]['id']
+    # The desk never assumes a position date: no stated date (or one we cannot read) -> ask for it.
     as_of = parse_date(request['body'], sent)
     assumed = False
     if as_of is None:
-        as_of, assumed = (sent, True)
+        return out('REQUEST_INFO', account_id=aid, instrument_id=iid)
     if as_of > sent:
         return out('REQUEST_INFO', account_id=aid, instrument_id=ii
... [diff truncated]
```

### Example 9

The repairer's own note:

# CHANGE

**Pattern in feedback.** Most of the 15 disagreements fall into three groups. (1) Authorised-looking requests that the operator refused: gmail, yahoo and outlook senders, and senders whose domain is not on the account profile (Q4-0200, Q4-0214, Q4-0231). (2) Operators confirmed at level 2 where the procedure refused (Q4-0208, Q4-0216, Q4-0217, Q4-0224, Q4-0229, Q4-0232). (3) Weekend or holiday dates that operators rolled back to the previous business day, where the procedure returned REQUEST_INFO (Q4-0235, Q4-0246).

**Wrong rules in procedure.py.**
- The sender's domain was computed (`dom`) but never checked against the account's profile domains.
- Authorisation required level 3 (`lvl < 3`). Level 2 entitlements are confirmed in the histories (e.g. Q4-0013, Q4-0015). Level 1 is refused (Q4-0011).
- The business-day roll-back sat after an unconditional `return`, so it never ran.
- The account-ambiguity check ran before authorisation.

**Checks.** I checked each rule against the histories and the tool data for every email: sender domain against profile domains, live entitlement levels, and the calendar for each date.

**Changes.** The sender domain must match the requested account's profile; a sender matching no candidate account gets REQUEST_AUTHORIZATION, while more than one candidate gives REQUEST_INFO. Level 2 or above is sufficient. Non-business days roll back. I also widened the date and quantity parsers.

**Result.** Histories: 25/25 outcome and full agreement (was 13/25). Feedback: 14/15 outcome agreement. The remaining one, Q4-0202, has only an expired entitlement, which the procedure refuses; I judge the operator's REQUEST_INFO a likely mistake and did not special-case it. Not verified: the profile's no_email_confirm flag (ignored, since Q4-0217 was confirmed despite it) and the NOT_HELD branch, which no history exercises.

The change it made:

```diff
--- before.py
+++ after.py
@@ -1,45 +1,111 @@
-"""Procedure for answering holding-confirmation emails."""
+"""Procedure for answering holding-confirmation emails (revised after feedback review)."""
 import calendar
 import datetime as dt
 import re
-MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
+
+MONTHS = {}
+for _i, _m in enumerate(calendar.month_name):
+    if _m:
+        MONTHS[_m.lower()] = _i
+for _i, _m in enumerate(calendar.month_abbr):
+    if _m:
+        MONTHS[_m.lower()] = _i
+MONTHS['sept'] = 9
+
+ANCHOR = re.compile(r'(?:as of|as at|as on|position date|holdings? (?:as of|as at|on)|dated)\s+', re.I)
+HEADER = re.compile(r'^\s*(?:From|Date|Sent|To|Cc|Subject)\s*:.*$', re.I | re.M)
+LEAD = re.compile(r'^(?:close of business|cob|the)\s+', re.I)
+RELATIVE = [
+    (re.compile(r'yesterday', re.I), 'yesterday'),
+    (re.compile(r'today', re.I), 'today'),
+    (re.compile(r'month[- ]end|end of (?:the )?(?:last |previous )?month|last day of (?:the )?(?:last |previous )?month', re.I), 'month_end'),
+]
+ORD = r'(?:st|nd|rd|th)?'
+TOKENS = [
+    (re.compile(r'(\d{4})-(\d{1,2})-(\d{1,2})'), 'ymd'),
+    (re.compile(r'(\d{1,2})/(\d{1,2})/(\d{4})'), 'mdy'),
+    (re.compile(r'(\d{1,2})' + ORD + r'[- ]([A-Za-z]{3,9})\.?[- ,]+(\d{4})'), 'dmy'),
+    (re.compile(r'([A-Za-z]{3,9})\.? (\d{1,2})' + ORD + r',? (\d{4})'), 'mdy_name'),
+    (re.compile(r'(\d{1,2})' + ORD + r'[- ]([A-Za-z]{3,9})\b(?![- ,]+\d{4})'), 'dm_noyear'),
+    (re.compile(r'([A-Za-z]{3,9})\.? (\d{1,2})' + ORD + r'\b(?!,? ?\d{4})(?!\d)'), 'md_noyear'),
+]
+QTY = re.compile(r'(?:records show|our records|we have|we show|our figure(?: is| of)?|figure is)\s*:?\s*(\d[\d,]*(?:\.\d+)?)(k|mm|m)?(?![A-Za-z])', re.I)
+
+
+def _month(name):
+    return MONTHS.get(name.lower().rstrip('.'))
+
+
+def _build(kind, g, sent):
+    """Return an ISO date for a date token match, or None if it is not a valid date."""
+    try:
+        if kind == 'ymd':
+            return dt.date(int(g[0]), int(g[1]), int(g[2])).isoformat()
+        if kind == 'mdy':
+            return dt.date(int(g[2]), int(g[0]), int(g[1])).isoformat()
+        if kind == 'dmy':
+            m = _month(g[1])
+            return dt.date(int(g[2]), m, int(g[0])).isoformat() if m else None
+        if kind == 'mdy_name':
+            m = _month(g[0])
+            return dt.date(int(g[2]), m, int(g[1])).isoformat() if m else None
+        if kind in ('dm_
... [diff truncated]
```
