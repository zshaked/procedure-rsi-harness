import re
import datetime as dt

MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
HDR = re.compile(r'^\s*(From|Date|Sent|To|Cc|Subject):', re.I)


def _clean(body):
    out = []
    for line in (body or '').split('\n'):
        if 'forwarded message' in line.lower():
            continue
        if HDR.match(line):
            continue
        out.append(line)
    return '\n'.join(out)


def _mon(s):
    return MON.get(s[:3].lower())


def _explicit_dates(text):
    res = []
    pats = [
        (r'\b(\d{4})-(\d{1,2})-(\d{1,2})\b', ('y', 'm', 'd')),
        (r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', ('m', 'd', 'y')),
        (r'\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b', ('d', 'm', 'y')),
        (r'\b(\d{1,2})(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3,9})\.?,?[\s-]+(\d{4})\b', ('d', 'mon', 'y')),
        (r'\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b', ('mon', 'd', 'y')),
    ]
    for pat, order in pats:
        for m in re.finditer(pat, text, re.I):
            g = dict(zip(order, m.groups()))
            try:
                if 'mon' in g:
                    mo, dd = _mon(g['mon']), int(g['d'])
                elif order == ('m', 'd', 'y') and int(g['m']) > 12:
                    mo, dd = int(g['d']), int(g['m'])
                else:
                    mo, dd = int(g['m']), int(g['d'])
                if mo is None:
                    continue
                d = dt.date(int(g['y']), mo, dd)
                res.append((m.start(), d))
            except Exception:
                pass
    res.sort(key=lambda x: x[0])
    return [d for _, d in res]


def _month_end_prev(sent):
    first = sent.replace(day=1)
    return first - dt.timedelta(days=1)


def _as_of(text, sent):
    low = text.lower()
    ds = _explicit_dates(text)
    if ds:
        return ds[0], False
    if re.search(r'yesterday', low):
        return sent - dt.timedelta(days=1), False
    if re.search(r'end of last month|last day of (the )?last month|end of the last month|month-?end|end of (the )?month', low):
        return _month_end_prev(sent), False
    return None, None


def _nums(s):
    return [float(x.replace(',', '')) for x in re.findall(r'-?\d[\d,]*(?:\.\d+)?', s)]


def _claimed(text):
    m = re.search(r'(?:we show|our records show|records show|our figure is|we have|we hold)\s+(?:approximately\s+)?(-?\d[\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b', text, re.I)
    if not m:
        return None
    v = float(m.group(1).replace(',', ''))
    if m.group(2):
        v *= 1000 if m.group(2).lower() == 'k' else 1_000_000
    return v


def _sent_date(sent):
    return dt.date.fromisoformat(sent)


def respond(request, tools):
    sent_s = request.get('sent')
    sent = _sent_date(sent_s)
    body = _clean(request.get('body', ''))
    m = request.get('mentions') or {}
    frm = (request.get('from') or '').lower()
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    # account, instrument, date
    accs = tools.search_accounts(m['account_text']) if m.get('account_text') else []
    instr = tools.search_instruments(m['instrument_text']) if m.get('instrument_text') else []
    as_of, assumed = _as_of(body, sent)

    if len(accs) != 1:
        return out
    acc = accs[0]['id']
    out['account_id'] = acc

    # authorization
    c = tools.get_contact(frm)
    prof = tools.get_client_profile(acc) or {}
    dom_ok = frm.split('@')[-1] in [d.lower() for d in prof.get('domains', [])]
    ents = tools.get_entitlements(c['contact_id']) if c else []
    ent = [e for e in ents if e['account_id'] == acc]
    authed = bool(c) and dom_ok and any(e['level'] >= 3 and e['expires'] >= sent_s for e in ent)
    if not authed:
        out['outcome'] = 'REQUEST_AUTHORIZATION'
        return out

    if len(instr) != 1 or as_of is None:
        return out
    ins = instr[0]['id']
    out['instrument_id'] = ins
    if as_of > sent or not tools.get_calendar(as_of.isoformat())['business_day']:
        return out

    as_of_s = as_of.isoformat()
    out['as_of'] = as_of_s
    out['as_of_assumed'] = bool(assumed)

    # settled position, split-adjusted across all sub-accounts
    splits = tools.get_corporate_actions(ins)
    total = 0
    for t in tools.get_ledger(acc, ins):
        if t['date'] > as_of_s:
            continue
        q = t['qty']
        for s in splits:
            if t['date'] < s['date'] <= as_of_s:
                q *= s['ratio']
        total += q
    if total <= 0:
        out['outcome'] = 'NOT_HELD'
        return out
    out['settled'] = int(total)

    pend = [x for x in tools.get_instructions(acc, ins) if x['status'] == 'matched' and x['settle_date'] > as_of_s]
    if pend:
        out['pending'] = int(sum(x['qty'] for x in pend))
        out['pending_date'] = max(x['settle_date'] for x in pend)

    claim = _claimed(body)
    if claim is not None and abs(claim - total) > 0.05 * max(total, 1):
        out['outcome'] = 'ESCALATE'
        return out
    out['outcome'] = 'CONFIRMED'
    return out
