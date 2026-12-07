import re
import datetime as dt

MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
TOL = 0.05  # relative tolerance between sender-quoted figure and our figure
BIG = 1000000  # holdings at or above this are escalated
REPORT_PENDING = False  # operators reported pending in only ~40% of cases with matched future settlements


def _mon(s):
    return MON.get(s[:3].lower())


def _strip_fwd(body):
    lines = [l for l in body.split('\n')
             if not re.match(r'^\s*(-+ ?Forwarded message ?-+|From:|Date:|Subject:|To:)', l)]
    return '\n'.join(lines)


def _parse_date(body, sent):
    b = _strip_fwd(body)
    if re.search(r'\byesterday\b', b, re.I):
        return (sent - dt.timedelta(days=1)), False
    if re.search(r'(last day of last month|end of last month|month-?end)', b, re.I):
        return sent.replace(day=1) - dt.timedelta(days=1), False
    m = re.search(r'\b(\d{4})-(\d{2})-(\d{2})\b', b)
    if m:
        return dt.date(int(m[1]), int(m[2]), int(m[3])), False
    m = re.search(r'\b(\d{1,2})[\s-]+([A-Za-z]{3,9})[\s,-]+(\d{4})\b', b)
    if m and _mon(m[2]):
        return dt.date(int(m[3]), _mon(m[2]), int(m[1])), False
    m = re.search(r'\b([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b', b)
    if m and _mon(m[1]):
        return dt.date(int(m[3]), _mon(m[1]), int(m[2])), False
    m = re.search(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', b)
    if m:
        a, c, y = int(m[1]), int(m[2]), int(m[3])
        if a > 12:
            return dt.date(y, c, a), False
        return dt.date(y, a, c), False
    return sent, True


def _is_bday(d, tools):
    return tools.get_calendar(d.isoformat())['business_day']


def _ledger_qty(tools, aid, iid, as_of):
    splits = tools.get_corporate_actions(iid)
    total = 0.0
    for t in tools.get_ledger(aid, iid):
        if t['date'] <= as_of:
            q = t['qty']
            for s in splits:
                if t['date'] < s['date'] <= as_of:
                    q *= s['ratio']
            total += q
    return total


def _quoted_figure(body):
    m = re.search(r'(figure is|shares on our books|records show|we show|our records show|we have|we hold|we show)\s*:?\s*([\d][\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b',
                  _strip_fwd(body), re.I)
    if not m:
        return None
    try:
        v = float(m[2].replace(',', ''))
    except ValueError:
        return None
    mult = {'k': 1e3, 'mm': 1e6, 'm': 1e6}.get((m[3] or '').lower(), 1)
    return v * mult


def respond(request, tools):
    sent = dt.date.fromisoformat(request['sent'])
    body = request['body']
    men = request.get('mentions') or {}
    base = {'outcome': None, 'account_id': None, 'instrument_id': None, 'as_of': None,
            'as_of_assumed': False, 'settled': None, 'pending': None, 'pending_date': None}

    def out(o, **kw):
        r = dict(base)
        r['outcome'] = o
        r.update(kw)
        if o not in ('CONFIRMED', 'NOT_HELD'):
            r['as_of'] = None
            r['as_of_assumed'] = False
        if o != 'ESCALATE' and o != 'CONFIRMED' and o != 'NOT_HELD':
            r['account_id'] = None
            r['instrument_id'] = None
        return r

    c = tools.get_contact(request['from'])
    ents = tools.get_entitlements(c['contact_id']) if c else []
    live3 = sorted({e['account_id'] for e in ents if e['level'] == 3 and e['expires'] >= request['sent']})

    # account: named in the mention, or the sender's own live level-3 accounts
    at = men.get('account_text')
    aid = None
    if at:
        hits = [h['id'] for h in tools.search_accounts(at)]
        if len(hits) != 1:  # ambiguous or unknown name: ask which account
            return out('REQUEST_INFO')
        aid = hits[0]
    else:
        if not live3:
            return out('REQUEST_AUTHORIZATION')
        if len(live3) >= 2:
            return out('REQUEST_INFO')
        aid = live3[0]

    if aid not in live3:
        return out('REQUEST_AUTHORIZATION')
    prof = tools.get_client_profile(aid) or {}
    if prof.get('no_email_confirm'):
        return out('REQUEST_AUTHORIZATION')

    iid = None
    it = men.get('instrument_text')
    if it:
        ins = tools.search_instruments(it)
        if len(ins) == 1:
            iid = ins[0]['id']
    as_of, assumed = _parse_date(body, sent)
    base['as_of'] = as_of.isoformat()
    base['as_of_assumed'] = assumed
    if iid is None:
        return out('REQUEST_INFO')
    if as_of > sent or not _is_bday(as_of, tools):
        return out('REQUEST_INFO')

    qty = _ledger_qty(tools, aid, iid, as_of.isoformat())
    fig = _quoted_figure(body)
    if prof.get('legal_hold'):  # legal hold: escalate regardless of the figure
        return out('ESCALATE', account_id=aid, instrument_id=iid)
    if qty <= 0:
        return out('NOT_HELD', account_id=aid, instrument_id=iid)
    if qty >= BIG or (fig is not None and abs(fig - qty) > TOL * max(abs(qty), 1)):
        return out('ESCALATE', account_id=aid, instrument_id=iid)

    pend = [x for x in tools.get_instructions(aid, iid) if x['status'] == 'matched' and x['settle_date'] > as_of.isoformat()]
    pending = sum(x['qty'] for x in pend) if (pend and REPORT_PENDING) else None
    pdate = max(x['settle_date'] for x in pend) if (pend and REPORT_PENDING) else None
    return out('CONFIRMED', account_id=aid, instrument_id=iid, settled=round(qty), pending=pending, pending_date=pdate)
