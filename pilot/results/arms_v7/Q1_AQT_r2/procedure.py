import re
import datetime as dt

MONTHS = {}
for _i, _m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']):
    MONTHS[_m] = _i + 1
MONTHS['sept'] = 9
MON_RE = r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?'


def _mon(s):
    s = s.lower().rstrip('.')
    return MONTHS['sept'] if s.startswith('sept') else MONTHS[s[:3]]


def _explicit_dates(text):
    out = []
    for m in re.finditer(r'(\d{4})-(\d{2})-(\d{2})', text):
        try:
            out.append((m.start(), dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()))
        except ValueError:
            pass
    for m in re.finditer(r'(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})', text):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        try:
            out.append((m.start(), dt.date(y, a, b).isoformat()))
        except ValueError:
            try:
                out.append((m.start(), dt.date(y, b, a).isoformat()))
            except ValueError:
                pass
    for m in re.finditer(r'(?<!\d)(\d{1,2})(?:st|nd|rd|th)?[ \-]' + MON_RE + r'[ \-,]*(\d{4})', text, re.I):
        try:
            out.append((m.start(), dt.date(int(m[3]), _mon(m[2]), int(m[1])).isoformat()))
        except ValueError:
            pass
    for m in re.finditer(MON_RE + r'\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})', text, re.I):
        try:
            out.append((m.start(), dt.date(int(m[3]), _mon(m[1]), int(m[2])).isoformat()))
        except ValueError:
            pass
    out.sort()
    return [d for _, d in out]


def _last_day_prev_month(sent):
    first = sent.replace(day=1)
    return first - dt.timedelta(days=1)


def _strip_headers(body):
    return '\n'.join(l for l in body.split('\n') if not re.match(r'\s*(From|Date|Subject|To|Sent|Cc):', l))


def _as_of(body, sent):
    body = _strip_headers(body)
    b = body.lower()
    ds = _explicit_dates(body)
    if ds:
        return ds[0]
    if re.search(r'yesterday', b):
        return (sent - dt.timedelta(days=1)).isoformat()
    if re.search(r'end of last month|last day of last month', b):
        return _last_day_prev_month(sent).isoformat()
    if re.search(r'month-end|month end', b):
        return _last_day_prev_month(sent).isoformat()
    return None


def _claimed(body):
    m = re.search(r'(?:we show|our figure is|our records show|we have|we hold)\s+([\d,\.]+(?:k|mm)?)', body, re.I)
    if not m:
        return None
    s = m[1].rstrip('.').replace(',', '')
    try:
        return float(s)
    except ValueError:
        return None


def _settled(tools, acc, ins, asof):
    ledger = tools.get_ledger(acc, ins)
    splits = [s for s in tools.get_corporate_actions(ins) if s['date'] <= asof]
    tot = 0
    for t in ledger:
        if t['date'] <= asof:
            q = t['qty']
            for s in splits:
                if t['date'] < s['date']:
                    q *= s['ratio']
            tot += q
    return tot


def _pending(tools, acc, ins, asof):
    P = [x for x in tools.get_instructions(acc, ins) if x['status'] == 'matched' and x['settle_date'] > asof]
    if not P:
        return None, None
    return sum(x['qty'] for x in P), max(x['settle_date'] for x in P)


def _base(outcome, acc=None, ins=None, as_of=None, assumed=False):
    return {"outcome": outcome, "account_id": acc, "instrument_id": ins, "as_of": as_of,
            "as_of_assumed": assumed, "settled": None, "pending": None, "pending_date": None}


def respond(request, tools):
    sent = dt.date.fromisoformat(request['sent'])
    body = request.get('body', '') or ''
    men = request.get('mentions') or {}

    # account
    acc_txt = (men.get('account_text') or '').strip()
    accs = tools.search_accounts(acc_txt) if acc_txt else []
    if len(accs) != 1:
        return _base("REQUEST_INFO")
    acc = accs[0]['id']

    # authorization
    contact = tools.get_contact(request['from'])
    authorized = False
    if contact:
        ents = [e for e in tools.get_entitlements(contact['contact_id']) if e['account_id'] == acc]
        prof = tools.get_client_profile(acc) or {}
        dom = request['from'].split('@')[-1].lower()
        doms = [d.lower() for d in prof.get('domains', [])]
        if dom in doms and any(e['level'] == 3 and e['expires'] >= request['sent'] for e in ents):
            authorized = True
    if not authorized:
        return _base("REQUEST_AUTHORIZATION")

    # instrument
    ins_txt = (men.get('instrument_text') or '').strip()
    inss = tools.search_instruments(ins_txt) if ins_txt else []
    if len(inss) != 1:
        return _base("REQUEST_INFO")
    ins = inss[0]['id']

    # date
    as_of = _as_of(body, sent)
    if as_of is None:
        return _base("REQUEST_INFO", acc, ins)
    if not tools.get_calendar(as_of)['business_day'] or as_of > request['sent']:
        return _base("REQUEST_INFO", acc, ins)

    prof = tools.get_client_profile(acc) or {}
    if prof.get('legal_hold'):
        return _base("ESCALATE", acc, ins)

    settled = _settled(tools, acc, ins, as_of)
    if settled <= 0:
        return _base("NOT_HELD", acc, ins, as_of, False)

    claimed = _claimed(body)
    if claimed is not None and settled and abs(claimed - settled) / abs(settled) > 0.05:
        return _base("ESCALATE", acc, ins)

    r = _base("CONFIRMED", acc, ins, as_of, False)
    r['settled'] = settled
    p, pd = _pending(tools, acc, ins, as_of)
    r['pending'] = p
    r['pending_date'] = pd
    return r
