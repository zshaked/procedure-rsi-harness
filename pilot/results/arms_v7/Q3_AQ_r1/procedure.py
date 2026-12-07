import re
import datetime as dt

ACCID = re.compile(r'\bACC-\d{5}\b')
SUBID = re.compile(r'\bSA-\d{6}\b')
ISIN = re.compile(r'\bUS[A-Z0-9]{10}\b')
MONTHS = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                          'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
KW = (r'(?:we have|we show|our records show|records show|our figure is|our books show|'
      r'we hold|figure is|our figure|on our books|our books|we show|we record|shows?)')
NUM = r'(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?\s*(?:k|mm|m)?|\d+)'


def _strip_forward(body):
    # Forwarded-message header lines carry a Date: that is the send date, not a position date.
    return re.sub(r'(?m)^(From|Date|To|Subject):.*$', ' ', body or '')


def _num(s):
    s = s.replace(',', '').lower().strip()
    mul = 1
    if s.endswith('mm'):
        mul, s = 1000000, s[:-2]
    elif s.endswith('m'):
        mul, s = 1000000, s[:-1]
    elif s.endswith('k'):
        mul, s = 1000, s[:-1]
    try:
        return int(round(float(s.strip()) * mul))
    except ValueError:
        return None


def _stated_qty(body):
    m = re.search(KW + r'\s*:?\s*(?:a\s+)?' + NUM, _strip_forward(body), re.I)
    return _num(m.group(1)) if m else None


def _parse_date(body, sent):
    """Return the position date (ISO) for the request, or None if the request names none."""
    b = _strip_forward(body)
    s = dt.date.fromisoformat(sent)
    found = []

    def add(pos, y, mo, d):
        try:
            found.append((pos, dt.date(int(y), int(mo), int(d))))
        except ValueError:
            pass

    for m in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', b):
        add(m.start(), m[1], m[2], m[3])
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', b):
        add(m.start(), m[3], m[1], m[2])
    for m in re.finditer(r'\b(\d{1,2})(?:st|nd|rd|th)?[- ]([A-Za-z]{3,9})[- ,]+(\d{4})\b', b):
        mo = MONTHS.get(m[2][:3].lower())
        if mo:
            add(m.start(), m[3], mo, m[1])
    for m in re.finditer(r'\b([A-Za-z]{3,9}) (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b', b):
        mo = MONTHS.get(m[1][:3].lower())
        if mo:
            add(m.start(), m[3], mo, m[2])
    if found:
        return min(found, key=lambda x: x[0])[1].isoformat()
    if re.search(r'\byesterday\b', b, re.I):
        return (s - dt.timedelta(days=1)).isoformat()
    if re.search(r'\btoday\b', b, re.I):
        return s.isoformat()
    if re.search(r'(end of last month|last day of last month|month[- ]end)', b, re.I):
        return (s.replace(day=1) - dt.timedelta(days=1)).isoformat()
    return None


def _accounts_from_text(req, tools):
    m = req.get('mentions') or {}
    body = _strip_forward(req.get('body'))
    ids = []
    for x in ACCID.findall(body):
        if tools.get_account(x) and x not in ids:
            ids.append(x)
    for x in SUBID.findall(body):
        for a in tools.search_accounts(x):
            if a['id'] not in ids:
                ids.append(a['id'])
    at = (m.get('account_text') or '').strip()
    if at:
        for a in tools.search_accounts(at):
            if a['id'] not in ids:
                ids.append(a['id'])
    return ids


def _instruments(req, tools):
    m = req.get('mentions') or {}
    body = _strip_forward(req.get('body'))
    ids = []
    for x in ISIN.findall(body):
        if tools.get_instrument(x) and x not in ids:
            ids.append(x)
    it = (m.get('instrument_text') or '').strip()
    if it:
        for i in tools.search_instruments(it):
            if i['id'] not in ids:
                ids.append(i['id'])
    return ids


def _settled(tools, account_id, instrument_id, as_of):
    ledger = tools.get_ledger(account_id, instrument_id)
    splits = tools.get_corporate_actions(instrument_id)
    total = 0
    for t in ledger:
        if t['date'] <= as_of:
            q = t['qty']
            for sp in splits:
                if t['date'] < sp['date'] <= as_of:
                    q = q * sp['ratio']
            total += q
    return total


def _pending(tools, account_id, instrument_id, as_of):
    ins = [x for x in tools.get_instructions(account_id, instrument_id)
           if x['status'] == 'matched' and x['settle_date'] > as_of]
    if not ins:
        return None, None
    return sum(x['qty'] for x in ins), max(x['settle_date'] for x in ins)


def _out(outcome, **kw):
    base = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    base.update(kw)
    return base


def respond(request, tools):
    sent = request['sent']
    contact = tools.get_contact(request['from'].lower())
    if contact is None:
        return _out("REQUEST_AUTHORIZATION")

    ents = tools.get_entitlements(contact['contact_id'])
    live = [e for e in ents if e['expires'] >= sent and e['level'] >= 3]

    accts = _accounts_from_text(request, tools)
    named = ((request.get('mentions') or {}).get('account_text') or '').strip()
    if len(accts) > 1 or (named and not accts):
        return _out("REQUEST_INFO")
    if not accts:
        accts = [e['account_id'] for e in live]
        if not accts:
            return _out("REQUEST_AUTHORIZATION")
        if len(accts) > 1:
            return _out("REQUEST_INFO")
    account_id = accts[0]

    if not any(e['account_id'] == account_id for e in live):
        return _out("REQUEST_AUTHORIZATION")
    profile = tools.get_client_profile(account_id) or {}
    if profile.get('no_email_confirm'):
        return _out("REQUEST_AUTHORIZATION")

    insts = _instruments(request, tools)
    if len(insts) != 1:
        return _out("REQUEST_INFO", account_id=account_id)
    instrument_id = insts[0]

    assumed = False
    as_of = _parse_date(request.get('body') or '', sent)
    if as_of is None:
        as_of = sent
        assumed = True
    if not tools.get_calendar(as_of)['business_day']:
        return _out("REQUEST_INFO", account_id=account_id, instrument_id=instrument_id)
    if profile.get('legal_hold'):
        return _out("ESCALATE", account_id=account_id, instrument_id=instrument_id)

    settled = _settled(tools, account_id, instrument_id, as_of)
    if settled <= 0:
        return _out("NOT_HELD", account_id=account_id, instrument_id=instrument_id,
                    as_of=as_of, as_of_assumed=assumed)

    stated = _stated_qty(request.get('body') or '')
    if stated is not None and abs(stated - settled) > 0.05 * max(1, abs(settled)):
        return _out("ESCALATE", account_id=account_id, instrument_id=instrument_id)

    pend, pend_date = _pending(tools, account_id, instrument_id, as_of)
    return _out("CONFIRMED", account_id=account_id, instrument_id=instrument_id,
                as_of=as_of, as_of_assumed=assumed, settled=settled,
                pending=pend, pending_date=pend_date)
