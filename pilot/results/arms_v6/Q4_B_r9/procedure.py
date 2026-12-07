"""Procedure for the confirmation desk (archive-and-reviewer arm)."""
import datetime as dt
import re

MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                       'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
MN = r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
TOL = 0.10  # client figure may differ from ours by up to this share before escalation


def _strip_fwd(body):
    """Drop the header block of a forwarded message (From/Date/... lines right after the marker)."""
    keep, in_header = [], False
    for line in body.split('\n'):
        if 'Forwarded message' in line:
            in_header = True
            continue
        if in_header:
            if re.match(r'\s*(From|Date|Sent|To|Subject):', line):
                continue
            if not line.strip():
                in_header = False
                continue
            in_header = False
        keep.append(line)
    return '\n'.join(keep)


def _mi(s):
    return MON[s[:3].lower()]


def _abs_dates(body):
    out = []
    for m in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', body):
        out.append((m.start(), _mk(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', body):
        out.append((m.start(), _mk(int(m[3]), int(m[1]), int(m[2]))))
    for m in re.finditer(r'\b(\d{1,2})[- ]' + MN + r'[- ](\d{4})\b', body, re.I):
        out.append((m.start(), _mk(int(m[3]), _mi(m[2]), int(m[1]))))
    for m in re.finditer(r'\b' + MN + r'\.? (\d{1,2}),? (\d{4})\b', body, re.I):
        out.append((m.start(), _mk(int(m[3]), _mi(m[1]), int(m[2]))))
    for m in re.finditer(r'\b(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,? )?(\d{1,2}) ' + MN + r' (\d{4})\b', body, re.I):
        out.append((m.start(), _mk(int(m[3]), _mi(m[2]), int(m[1]))))
    out = [(p, d) for p, d in out if d is not None]
    out.sort(key=lambda x: x[0])
    return [d for _, d in out]


def _mk(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _rel_dates(body, sent):
    b = body.lower()
    out = []
    if re.search(r'\byesterday\b', b):
        out.append(sent - dt.timedelta(days=1))
    if re.search(r'\btoday\b', b):
        out.append(sent)
    if re.search(r'(last day of last month|end of last month|month-end|month end)', b):
        out.append(sent.replace(day=1) - dt.timedelta(days=1))
    return out


def _as_of(body, sent, tools):
    body = _strip_fwd(body)
    cands = [d for d in _abs_dates(body) if d] + _rel_dates(body, sent)
    if not cands:
        return None
    cal = tools.get_calendar(cands[0].isoformat())
    if cal['business_day']:
        return cal['date']
    return cal['previous_business_day']


def _resolve_account(req, tools):
    m = req.get('mentions') or {}
    txt = (m.get('account_text') or '').strip()
    if txt:
        hits = tools.search_accounts(txt)
        if len(hits) == 1:
            return hits[0]['id']
        if len(hits) > 1:
            return None
    body = _strip_fwd(req.get('body') or '')
    ids = set()
    for t in re.findall(r'\b(?:ACC|SA)-\d+\b', body, re.I):
        hits = tools.search_accounts(t)
        if len(hits) == 1:
            ids.add(hits[0]['id'])
    return ids.pop() if len(ids) == 1 else None


def _resolve_instrument(req, tools):
    m = req.get('mentions') or {}
    txt = (m.get('instrument_text') or '').strip()
    if txt:
        hits = tools.search_instruments(txt)
        if len(hits) == 1:
            return hits[0]['id']
        if len(hits) > 1:
            return None
    body = _strip_fwd(req.get('body') or '')
    ids = set()
    for t in re.findall(r'\bUS[0-9A-Z]{10}\b', body):
        hits = tools.search_instruments(t)
        if len(hits) == 1:
            ids.add(hits[0]['id'])
    return ids.pop() if len(ids) == 1 else None


def _position(tools, acc, ins, asof):
    led = tools.get_ledger(acc, ins)
    splits = tools.get_corporate_actions(ins)
    total = 0
    for t in led:
        if t['date'] > asof:
            continue
        q = t['qty']
        for s in splits:
            if asof >= s['date'] and t['date'] < s['date']:
                q *= s['ratio']
        total += q
    return total


def _pending(tools, acc, ins, asof):
    rows = [x for x in tools.get_instructions(acc, ins)
            if x['status'] == 'matched' and x['settle_date'] > asof]
    if not rows:
        return None, None
    return sum(x['qty'] for x in rows), max(x['settle_date'] for x in rows)


def _claim(body):
    m = re.search(r'(?:our figure is|our records show|we show|we have|we hold|on our books)\s*:?\s*'
                  r'([\d][\d,\.]*(?:[ ]*(?:mm|m|k)\b)?)', _strip_fwd(body), re.I)
    if not m:
        return None
    t = m.group(1).replace(',', '').strip().lower().rstrip('.')
    mult = 1.0
    if t.endswith('mm'):
        mult, t = 1e6, t[:-2]
    elif t.endswith('m'):
        mult, t = 1e6, t[:-1]
    elif t.endswith('k'):
        mult, t = 1e3, t[:-1]
    try:
        return float(t) * mult
    except ValueError:
        return None


def _base():
    return {"outcome": None, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}


def _client_domains(tools):
    """Every domain on any client profile (search_accounts('') returns all accounts)."""
    doms = set()
    for a in tools.search_accounts(''):
        prof = tools.get_client_profile(a['id']) or {}
        doms.update(d.lower() for d in prof.get('domains', []))
    return doms


def respond(request, tools):
    sent = dt.date.fromisoformat(request['sent'])
    sender = tools.get_contact((request.get('from') or '').strip().lower())
    out = _base()
    if sender is None:
        out['outcome'] = 'REQUEST_AUTHORIZATION'
        return out
    dom = (request.get('from') or '').split('@')[-1].strip().lower()
    if dom not in _client_domains(tools):
        # not a client's domain (e.g. a public mailbox): no authority to see anything
        out['outcome'] = 'REQUEST_AUTHORIZATION'
        return out

    acc = _resolve_account(request, tools)
    ins = _resolve_instrument(request, tools)
    out.update(account_id=acc, instrument_id=ins)
    if acc is None:
        out['outcome'] = 'REQUEST_INFO'
        return out

    # the sender needs a current level 2+ entitlement to this account, from a domain on its profile
    prof = tools.get_client_profile(acc) or {}
    ents = [e for e in tools.get_entitlements(sender['contact_id'])
            if e['account_id'] == acc and e['expires'] >= request['sent'] and e['level'] >= 2]
    if not ents or dom not in [d.lower() for d in prof.get('domains', [])]:
        out['outcome'] = 'REQUEST_AUTHORIZATION'
        return out
    if ins is None:
        out['outcome'] = 'REQUEST_INFO'
        return out

    asof = _as_of(request.get('body') or '', sent, tools)
    if asof is None or asof > request['sent']:
        # undated, or a date after the request was sent: nothing can be given
        out['outcome'] = 'REQUEST_INFO'
        return out
    out['as_of'] = asof

    if prof.get('legal_hold'):
        out['outcome'] = 'ESCALATE'
        return out

    pos = _position(tools, acc, ins, asof)
    if pos <= 0:
        out['outcome'] = 'NOT_HELD'
        return out

    pend, pdate = _pending(tools, acc, ins, asof)
    total = pos + (pend or 0)
    claim = _claim(request.get('body') or '')
    if claim is not None and abs(claim - total) > TOL * total:
        # the client's own figure is materially different from ours
        out['outcome'] = 'ESCALATE'
        return out

    out.update(outcome='CONFIRMED', settled=pos, pending=pend, pending_date=pdate)
    return out
