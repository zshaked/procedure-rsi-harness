"""Operations desk procedure: confirm a client's settled holding of a security.

Derived from the archived histories only (archive-only arm).
"""
import datetime as _dt
import re as _re

TOL = 0.05  # client-stated figure may differ from ours by up to 5% without escalation
LARGE = 999000  # holdings at or above this are escalated (edge fitted from the histories)

_MON = {m: i + 1 for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
_MONRE = (r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|'
          r'aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)')


def _strip_headers(text):
    # forwarded-message header lines carry the forward date, not the position date
    return _re.sub(r'(?im)^\s*(from|date|sent|to|subject|cc):.*$', ' ', text or '')


def _mon(s):
    return _MON.get(s.lower()[:3])


def _valid(y, m, d):
    try:
        return _dt.date(y, m, d).isoformat()
    except Exception:
        return None


def _explicit_dates(text, sent_year):
    t = _strip_headers(text)
    out = []
    for m in _re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', t):
        v = _valid(int(m[1]), int(m[2]), int(m[3]))
        if v:
            out.append((m.start(), v))
    for m in _re.finditer(r'\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b', t):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        # month-first unless the first field cannot be a month
        v = _valid(y, b, a) if a > 12 else _valid(y, a, b)
        if v:
            out.append((m.start(), v))
    for m in _re.finditer(r'\b(\d{1,2})(?:st|nd|rd|th)?[ -]' + _MONRE + r'[ ,-]+(\d{4})\b', t, _re.I):
        v = _valid(int(m[3]), _mon(m[2]), int(m[1]))
        if v:
            out.append((m.start(), v))
    for m in _re.finditer(r'\b' + _MONRE + r'\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b', t, _re.I):
        v = _valid(int(m[3]), _mon(m[1]), int(m[2]))
        if v:
            out.append((m.start(), v))
    for m in _re.finditer(r'\b' + _MONRE + r'\.? (\d{1,2})(?:st|nd|rd|th)?\b(?!,? ?\d{4})(?!\d)', t, _re.I):
        v = _valid(sent_year, _mon(m[1]), int(m[2]))
        if v:
            out.append((m.start(), v))
    return [v for _, v in sorted(out)]


def _as_of(body, subject, sent, tools):
    """Return (iso_date, assumed_flag) or (None, None) when no date can be read."""
    S = _dt.date.fromisoformat(sent)
    text = (body or '') + '\n' + (subject or '')
    ex = _explicit_dates(text, S.year)
    if ex:
        return ex[0], False
    low = _strip_headers(text).lower()
    if _re.search(r'\btoday\b', low):
        return S.isoformat(), False
    if _re.search(r'\b(last|previous|prior) business day\b|\bt-1\b', low):
        return tools.get_calendar(sent)['previous_business_day'], False
    if _re.search(r'\byesterday\b', low):
        return (S - _dt.timedelta(days=1)).isoformat(), False
    if _re.search(r'\b(end of (the )?last month|last day of (the )?last month|month[- ]end|'
                  r'end of (the )?month|last day of the month)\b', low):
        return (S.replace(day=1) - _dt.timedelta(days=1)).isoformat(), False
    return S.isoformat(), True


def _claimed_figure(body):
    b = _strip_headers(body)
    m = _re.search(r'(?i)(?:our (?:figure|records show|records|position|books)[^.\n]{0,25}?(?:is|show|shows|of|at)?|'
                   r'we (?:show|have|hold|records show)|figure is|records show|on our books|we show|showing)'
                   r'\s*:?\s*(\d[\d,]*(?:\.\d+)?(?:k|mm)?)\b(?!\s*(?:-|/)\d)', b)
    if not m:
        return None
    s = m[1].replace(',', '').lower()
    mult = 1
    if s.endswith('mm'):
        mult, s = 1000000, s[:-2]
    elif s.endswith('k'):
        mult, s = 1000, s[:-1]
    try:
        return int(round(float(s) * mult))
    except ValueError:
        return None


def _holding(tools, acc, ins, as_of):
    """Settled quantity across all sub-accounts as of the date, split-adjusted."""
    splits = tools.get_corporate_actions(ins)
    sp = splits[0] if splits else None
    total = 0
    for t in tools.get_ledger(acc, ins):
        if t['date'] > as_of:
            continue
        q = t['qty']
        if sp and as_of >= sp['date'] and t['date'] < sp['date']:
            q = q * sp['ratio']
        total += q
    return total


def respond(request, tools):
    sent = request['sent']
    m = request.get('mentions') or {}
    acc_text = m.get('account_text')
    ins_text = m.get('instrument_text')
    base = {'outcome': 'REQUEST_INFO', 'account_id': None, 'instrument_id': None, 'as_of': None,
            'as_of_assumed': False, 'settled': None, 'pending': None, 'pending_date': None}
    auth_fail = dict(base, outcome='REQUEST_AUTHORIZATION')

    contact = tools.get_contact(request['from'])
    ents = tools.get_entitlements(contact['contact_id']) if contact else []
    granted = set(e['account_id'] for e in ents
                  if e['level'] == 3 and e['expires'] >= sent)

    # account: a name or id, or (if none given) the sender's own account
    if acc_text:
        hits = tools.search_accounts(acc_text)
    else:
        hits = [{'id': x} for x in sorted(set(e['account_id'] for e in ents))]
    if not hits:
        return base
    if len(hits) > 1:
        return base
    acc = hits[0]['id']

    # authorisation: a current level-3 entitlement for this account, and the
    # client must not have opted out of email confirmation
    prof = tools.get_client_profile(acc) or {}
    if acc not in granted or prof.get('no_email_confirm'):
        return auth_fail

    # instrument
    if not ins_text:
        return base
    ihits = tools.search_instruments(ins_text)
    if len(ihits) != 1:
        return base
    ins = ihits[0]['id']

    as_of, assumed = _as_of(request.get('body'), request.get('subject'), sent, tools)
    if as_of is None or not tools.get_calendar(as_of)['business_day']:
        return base
    base.update(account_id=acc, instrument_id=ins, as_of=as_of, as_of_assumed=assumed)

    qty = _holding(tools, acc, ins, as_of)
    if qty <= 0:
        base.update(outcome='NOT_HELD', account_id=acc, instrument_id=ins)
        return base

    claim = _claimed_figure(request.get('body'))
    # very large positions are referred for review whatever the client says
    if qty >= LARGE or (claim is not None and abs(claim - qty) / qty > TOL):
        base.update(outcome='ESCALATE', account_id=acc, instrument_id=ins)
        return base

    base.update(outcome='CONFIRMED', settled=qty)
    return base
