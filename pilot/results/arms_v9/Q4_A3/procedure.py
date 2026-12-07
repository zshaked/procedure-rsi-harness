"""Procedure for answering holding-confirmation emails (revised after feedback review)."""
import calendar
import datetime as dt
import re

MONTHS = {}
for _i, _m in enumerate(calendar.month_name):
    if _m:
        MONTHS[_m.lower()] = _i
for _i, _m in enumerate(calendar.month_abbr):
    if _m:
        MONTHS[_m.lower()] = _i
MONTHS['sept'] = 9

ANCHOR = re.compile(r'(?:as of|as at|as on|position date|holdings? (?:as of|as at|on)|dated)\s+', re.I)
HEADER = re.compile(r'^\s*(?:From|Date|Sent|To|Cc|Subject)\s*:.*$', re.I | re.M)
LEAD = re.compile(r'^(?:close of business|cob|the)\s+', re.I)
RELATIVE = [
    (re.compile(r'yesterday', re.I), 'yesterday'),
    (re.compile(r'today', re.I), 'today'),
    (re.compile(r'month[- ]end|end of (?:the )?(?:last |previous )?month|last day of (?:the )?(?:last |previous )?month', re.I), 'month_end'),
]
ORD = r'(?:st|nd|rd|th)?'
TOKENS = [
    (re.compile(r'(\d{4})-(\d{1,2})-(\d{1,2})'), 'ymd'),
    (re.compile(r'(\d{1,2})/(\d{1,2})/(\d{4})'), 'mdy'),
    (re.compile(r'(\d{1,2})' + ORD + r'[- ]([A-Za-z]{3,9})\.?[- ,]+(\d{4})'), 'dmy'),
    (re.compile(r'([A-Za-z]{3,9})\.? (\d{1,2})' + ORD + r',? (\d{4})'), 'mdy_name'),
    (re.compile(r'(\d{1,2})' + ORD + r'[- ]([A-Za-z]{3,9})\b(?![- ,]+\d{4})'), 'dm_noyear'),
    (re.compile(r'([A-Za-z]{3,9})\.? (\d{1,2})' + ORD + r'\b(?!,? ?\d{4})(?!\d)'), 'md_noyear'),
]
QTY = re.compile(r'(?:records show|our records|we have|we show|our figure(?: is| of)?|figure is)\s*:?\s*(\d[\d,]*(?:\.\d+)?)(k|mm|m)?(?![A-Za-z])', re.I)


def _month(name):
    return MONTHS.get(name.lower().rstrip('.'))


def _build(kind, g, sent):
    """Return an ISO date for a date token match, or None if it is not a valid date."""
    try:
        if kind == 'ymd':
            return dt.date(int(g[0]), int(g[1]), int(g[2])).isoformat()
        if kind == 'mdy':
            return dt.date(int(g[2]), int(g[0]), int(g[1])).isoformat()
        if kind == 'dmy':
            m = _month(g[1])
            return dt.date(int(g[2]), m, int(g[0])).isoformat() if m else None
        if kind == 'mdy_name':
            m = _month(g[0])
            return dt.date(int(g[2]), m, int(g[1])).isoformat() if m else None
        if kind in ('dm_noyear', 'md_noyear'):
            if kind == 'dm_noyear':
                day, mon = int(g[0]), _month(g[1])
            else:
                mon, day = _month(g[0]), int(g[1])
            if not mon:
                return None
            d = dt.date(sent.year, mon, day)
            if d > sent:  # a day/month with no year that is later than the send date refers to last year
                d = dt.date(sent.year - 1, mon, day)
            return d.isoformat()
    except (ValueError, TypeError):
        return None
    return None


def _earliest(text, sent):
    """Earliest relative keyword or explicit date in text, as (position, ISO date) or None."""
    hits = []
    for rx, name in RELATIVE:
        m = rx.search(text)
        if m:
            if name == 'yesterday':
                d = sent - dt.timedelta(days=1)
            elif name == 'today':
                d = sent
            else:
                d = dt.date(sent.year, sent.month, 1) - dt.timedelta(days=1)
            hits.append((m.start(), d.isoformat()))
    for rx, kind in TOKENS:
        for m in rx.finditer(text):
            v = _build(kind, m.groups(), sent)
            if v:
                hits.append((m.start(), v))
    return min(hits) if hits else None


def parse_date(body: str, sent: str) -> str | None:
    """Return the date the figure is asked for (before any business-day roll), or None."""
    s = dt.date.fromisoformat(sent)
    clean = HEADER.sub('', body)
    for m in ANCHOR.finditer(clean):
        window = LEAD.sub('', clean[m.end(): m.end() + 60]).lstrip()
        got = _earliest(window, s)
        if got and got[0] < 40:
            return got[1]
    got = _earliest(clean, s)
    return got[1] if got else None


def parse_qty(body: str) -> int | None:
    m = QTY.search(HEADER.sub('', body))
    if not m:
        return None
    num = float(m[1].replace(',', ''))
    mult = {'k': 1000, 'mm': 1000000, 'm': 1000000}.get((m[2] or '').lower(), 1)
    return int(round(num * mult))


def respond(request, tools):

    def out(o, **kw):
        d = {'outcome': o, 'account_id': None, 'instrument_id': None, 'as_of': None, 'as_of_assumed': False, 'settled': None, 'pending': None, 'pending_date': None}
        d.update(kw)
        return d

    def domains(account_id):
        p = tools.get_client_profile(account_id)
        return [x.lower() for x in (p or {}).get('domains', [])]

    sent = request['sent']
    email = request['from'].strip().lower()
    dom = email.split('@')[-1]
    c = tools.get_contact(email)
    if c is None:
        return out('REQUEST_AUTHORIZATION')
    live_ents = [e for e in tools.get_entitlements(c['contact_id']) if e['expires'] >= sent]
    if not live_ents:
        return out('REQUEST_AUTHORIZATION')

    # Account: the sender's domain must be on the account's profile; the entitlement must be
    # at level 2 or above (level 1 cannot be confirmed).
    ref = (request['mentions'].get('account_text') or '').strip()
    if not ref:
        # Without an account reference, the sender must at least belong to a client we serve.
        if not any(dom in domains(e['account_id']) for e in live_ents):
            return out('REQUEST_AUTHORIZATION')
        return out('REQUEST_INFO')
    cands = tools.search_accounts(ref)
    if not cands:
        return out('REQUEST_INFO')
    if not any(dom in domains(a['id']) for a in cands):
        return out('REQUEST_AUTHORIZATION')
    if len(cands) != 1:
        return out('REQUEST_INFO')
    aid = cands[0]['id']
    if dom not in domains(aid):
        return out('REQUEST_AUTHORIZATION')
    lvl = max([e['level'] for e in live_ents if e['account_id'] == aid] or [0])
    if lvl < 2:
        return out('REQUEST_AUTHORIZATION')

    prof = tools.get_client_profile(aid) or {}

    iref = (request['mentions'].get('instrument_text') or '').strip()
    if not iref:
        return out('REQUEST_INFO', account_id=aid)
    insts = tools.search_instruments(iref)
    if len(insts) != 1:
        return out('REQUEST_INFO', account_id=aid)
    iid = insts[0]['id']

    # Date: a non-business day rolls back to the previous business day.
    raw = parse_date(request['body'], sent)
    if raw is None:
        return out('REQUEST_INFO', account_id=aid, instrument_id=iid)
    as_of = raw
    if as_of > sent:
        return out('REQUEST_INFO', account_id=aid, instrument_id=iid)
    d = dt.date.fromisoformat(as_of)
    for _ in range(31):
        if tools.get_calendar(d.isoformat())['business_day']:
            break
        d -= dt.timedelta(days=1)
    as_of = d.isoformat()

    if prof.get('legal_hold'):
        return out('ESCALATE', account_id=aid, instrument_id=iid)

    splits = tools.get_corporate_actions(iid)
    sp = splits[0] if splits else None
    ledger = tools.get_ledger(aid, iid)
    settled = 0
    for t in ledger:
        if t['date'] <= as_of:
            q = t['qty']
            if sp and t['date'] < sp['date'] <= as_of:
                q *= sp['ratio']
            settled += q
    settled = int(round(settled))
    if settled <= 0:
        return out('NOT_HELD', account_id=aid, instrument_id=iid, as_of=as_of, as_of_assumed=False)

    live_ins = [x for x in tools.get_instructions(aid, iid) if x['status'] == 'matched' and x['settle_date'] > as_of]
    pend = int(sum(x['qty'] for x in live_ins))
    pdate = max((x['settle_date'] for x in live_ins), default=None)

    common = dict(account_id=aid, instrument_id=iid, as_of=as_of, as_of_assumed=False, settled=settled)
    sq = parse_qty(request['body'])
    if sq is not None:
        basis = settled + pend
        if abs(sq - basis) / basis > 0.10000000000100001:
            return out('ESCALATE', **common)
    if pend > 0:
        return out('CONFIRMED', pending=pend, pending_date=pdate, **common)
    return out('CONFIRMED', **common)
