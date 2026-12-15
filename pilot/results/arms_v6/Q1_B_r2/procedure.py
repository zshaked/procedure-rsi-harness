"""Operations desk procedure: confirm a client's holding of a security.

Rules (induced from the archive of operator replies):
- Account and security must resolve uniquely, the as-of date must be stated and be a
  business day not after the sent date; otherwise ask for information (REQUEST_INFO).
- The sender must hold a level-3 entitlement to the account that is unexpired at the
  sent date, and the sender's email domain must belong to the account's client domains;
  otherwise REQUEST_AUTHORIZATION.
- Settled quantity = ledger sum up to the as-of date, with pre-split holdings multiplied
  by a split ratio when the as-of date is on or after the split date; floored at zero.
- Zero settled quantity gives NOT_HELD.
- A figure quoted by the client that differs from the desk figure by more than 5% gives
  ESCALATE, as does a legal hold.
- Otherwise CONFIRMED, with matched settlements after the as-of date reported as pending.
"""
import datetime as dt
import re

_PUBLIC_MAIL = {'gmail.com', 'yahoo.com', 'outlook.com', 'hotmail.com', 'proton.me', 'icloud.com'}

_MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                        'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
_MONRE = r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*'


def _strip_fwd(body):
    """Remove forwarded-message headers, whose dates are not the requested as-of date."""
    return re.sub(r'-+\s*Forwarded message\s*-+\s*(From:[^\n]*\n?)?(Date:[^\n]*\n?)?', ' ',
                  body or '', flags=re.I)


def _safe(y, m, d):
    try:
        return dt.date(y, m, d)
    except (ValueError, TypeError):
        return None


def _month_end(y, m):
    if m == 12:
        return dt.date(y, 12, 31)
    return dt.date(y, m + 1, 1) - dt.timedelta(days=1)


def _find_dates(text, sent):
    out = []
    for m in re.finditer(r'\b(\d{4})-(\d{1,2})-(\d{1,2})\b', text):
        out.append((m.start(), _safe(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r'\b(\d{4})/(\d{1,2})/(\d{1,2})\b', text):
        out.append((m.start(), _safe(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', text):
        out.append((m.start(), _safe(int(m[3]), int(m[1]), int(m[2]))))
    for m in re.finditer(r'\b(\d{1,2})(?:st|nd|rd|th)?[\s-]+(' + _MONRE + r')[\s,-]+(\d{4})\b', text, re.I):
        out.append((m.start(), _safe(int(m[3]), _MON[m[2][:3].lower()], int(m[1]))))
    for m in re.finditer(r'\b(' + _MONRE + r')\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b', text, re.I):
        out.append((m.start(), _safe(int(m[3]), _MON[m[1][:3].lower()], int(m[2]))))
    s = dt.date.fromisoformat(sent)
    low = text.lower()
    for m in re.finditer(r'\byesterday\b', low):
        out.append((m.start(), s - dt.timedelta(days=1)))
    for m in re.finditer(r'(last day of last month|end of last month|month-end|month end)', low):
        y, mo = s.year, s.month - 1
        if mo == 0:
            y, mo = y - 1, 12
        out.append((m.start(), _month_end(y, mo)))
    return [(p, d) for p, d in out if d is not None]


def _as_of(body, sent):
    ds = sorted(_find_dates(_strip_fwd(body), sent), key=lambda x: x[0])
    return ds[0][1].isoformat() if ds else None


def _resolve_account(req, tools):
    mentions = req.get('mentions') or {}
    cands = []
    t = mentions.get('account_text')
    if t:
        cands = tools.search_accounts(t)
    if not cands:
        ids = list(dict.fromkeys(re.findall(r'\b(?:ACC|SA)-\d+\b', _strip_fwd(req.get('body')))))
        for x in ids:
            cands = tools.search_accounts(x)
            if cands:
                break
    if len(cands) == 1:
        return cands[0]['id']
    return None


def _resolve_instrument(req, tools):
    mentions = req.get('mentions') or {}
    t = mentions.get('instrument_text')
    hits = tools.search_instruments(t) if t else []
    if not hits:
        isins = re.findall(r'\b[A-Z]{2}[A-Z0-9]{9}\d\b', _strip_fwd(req.get('body')))
        for x in dict.fromkeys(isins):
            hits = tools.search_instruments(x)
            if hits:
                break
    return hits[0]['id'] if len(hits) == 1 else None


def _authorised(req, acc, sent, tools):
    c = tools.get_contact((req.get('from') or '').lower())
    if not c:
        return False
    ok = any(e['account_id'] == acc and e['level'] == 3 and e['expires'] >= sent
             for e in tools.get_entitlements(c['contact_id']))
    if not ok:
        return False
    prof = tools.get_client_profile(acc) or {}
    dom = (req.get('from') or '').lower().split('@')[-1]
    return dom in (prof.get('domains') or [])


_NUM = re.compile(r'(?<![\w/-])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?:\s*(k|mm|m|million|thousand))?(?![\w/-])', re.I)
_TRIG = re.compile(r'\b(?:show|shows|have|has|figure(?:\s+is|\s+of)?|records?\s+show|on\s+our\s+books|books)\b'
                   r'[^\d\n]{0,25}?(\d[\d,]*(?:\.\d+)?)\s*(k|mm|m|million|thousand)?\b', re.I)


def _scrub(body):
    b = _strip_fwd(body)
    b = re.sub(r'\b\d{4}-\d{1,2}-\d{1,2}\b', ' ', b)
    b = re.sub(r'\b\d{4}/\d{1,2}/\d{1,2}\b', ' ', b)
    b = re.sub(r'\b\d{1,2}/\d{1,2}/\d{4}\b', ' ', b)
    b = re.sub(r'\b\d{1,2}(?:st|nd|rd|th)?[\s-]+' + _MONRE + r'[\s,-]+\d{4}\b', ' ', b, flags=re.I)
    b = re.sub(r'\b' + _MONRE + r'\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\b', ' ', b, flags=re.I)
    b = re.sub(r'\b(?:ACC|SA)-\d+\b', ' ', b)
    b = re.sub(r'\b[A-Z]{2}[A-Z0-9]{9}\d\b', ' ', b)
    return b


_BROAD = re.compile(r'(?<![\w.])(\d{1,3}(?:,\d{3})+|\d{3,}(?:\.\d+)?|\d+(?:\.\d+)?)\s*(k|mm|m|million|thousand|units|shares)?(?![\w/-])', re.I)


def _claims(body):
    out = []
    for m in _BROAD.finditer(_scrub(body)):
        if m.group(2) is None and not (m.group(1).count(',') or len(m.group(1)) >= 3):
            continue
        try:
            v = float(m.group(1).replace(',', ''))
        except ValueError:
            continue
        mu = (m.group(2) or '').lower()
        if mu in ('k', 'thousand'):
            v *= 1000
        elif mu in ('m', 'mm', 'million'):
            v *= 1e6
        out.append(v)
    return out


def _settled(acc, ins, as_of, tools):
    sp = tools.get_corporate_actions(ins)
    tot = 0
    for t in tools.get_ledger(acc, ins):
        if t['date'] <= as_of:
            q = t['qty']
            if sp and as_of >= sp[0]['date'] and t['date'] < sp[0]['date']:
                q = q * sp[0]['ratio']
            tot += q
    return max(tot, 0)


def respond(request, tools):
    sent = request['sent']
    out = dict(outcome=None, account_id=None, instrument_id=None, as_of=None, as_of_assumed=False,
               settled=None, pending=None, pending_date=None)
    acc = _resolve_account(request, tools)
    if acc is None:
        # Public mail senders are not client domains: the desk asks for authorisation.
        sender_dom = (request.get('from') or '').lower().split('@')[-1]
        if sender_dom in _PUBLIC_MAIL:
            out['outcome'] = 'REQUEST_AUTHORIZATION'
        else:
            out['outcome'] = 'REQUEST_INFO'
        return out
    as_of = _as_of(request.get('body'), sent)
    if not _authorised(request, acc, sent, tools):
        out['outcome'] = 'REQUEST_AUTHORIZATION'
        return out
    ins = _resolve_instrument(request, tools)
    if (ins is None or as_of is None or as_of > sent
            or not tools.get_calendar(as_of)['business_day']):
        out.update(outcome='REQUEST_INFO', account_id=acc)
        return out
    out.update(account_id=acc, instrument_id=ins, as_of=as_of)
    if (tools.get_client_profile(acc) or {}).get('legal_hold'):
        out['outcome'] = 'ESCALATE'
        return out
    q = _settled(acc, ins, as_of, tools)
    if q == 0:
        out['outcome'] = 'NOT_HELD'
        return out
    if any(abs(x - q) > 0.05 * q for x in _claims(request.get('body'))):
        out['outcome'] = 'ESCALATE'
        return out
    out.update(outcome='CONFIRMED', settled=q)
    pend = [x for x in tools.get_instructions(acc, ins)
            if x['status'] == 'matched' and x['settle_date'] > as_of]
    if pend:
        out['pending'] = sum(x['qty'] for x in pend)
        out['pending_date'] = max(x['settle_date'] for x in pend)
    return out
