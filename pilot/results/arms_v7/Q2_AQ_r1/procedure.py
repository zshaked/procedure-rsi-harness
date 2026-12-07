"""Procedure induced from the archive (see NOTES.md). Deterministic; standard library only."""
import datetime as _dt
import re as _re

_MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                       'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
_MN = (r'(?:january|february|march|april|may|june|july|august|september|october|november|december'
       r'|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)')
_R_ISO = _re.compile(r'\b(?P<y>\d{4})[-/](?P<m>\d{1,2})[-/](?P<d>\d{1,2})\b')
_R_SL = _re.compile(r'\b(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4}|\d{2})\b')
_ORD = r'(?:st|nd|rd|th)?'
_R_DMY = _re.compile(r'\b(?P<d>\d{1,2})' + _ORD + r'[- ](?P<mon>' + _MN + r')\.?[- ](?P<y>\d{4})\b', _re.I)
_R_MDY = _re.compile(r'\b(?P<mon>' + _MN + r')\.? (?P<d>\d{1,2})' + _ORD + r',? (?P<y>\d{4})\b', _re.I)
_R_DM = _re.compile(r'\b(?P<d>\d{1,2})' + _ORD + r'[- ](?P<mon>' + _MN + r')\b(?![-/ ]?\d{4})', _re.I)
_R_MD = _re.compile(r'\b(?P<mon>' + _MN + r')\.? (?P<d>\d{1,2})' + _ORD + r'\b(?!,? ?\d{4})(?![-/])', _re.I)
_R_MY = _re.compile(r'\b(?P<mon>' + _MN + r')\.? (?P<y>\d{4})\b', _re.I)
_R_MEND = _re.compile(r'(end of (the )?last month|last day of (the )?last month|month-end|month end'
                      r'|last day of the month|end of (the )?previous month)', _re.I)
_R_YEST = _re.compile(r'\byesterday\b', _re.I)
_R_FWD = _re.compile(r'From:\s*\S+\s+Date:\s*\S+')
_R_HDRDATE = _re.compile(r'\bDate:\s*\d{4}-\d{2}-\d{2}')
_R_ACCID = _re.compile(r'\b(?:ACC|SA)-\d+\b', _re.I)
_R_ISIN = _re.compile(r'\b[A-Z]{2}[A-Z0-9]{9}\d\b')


def _mnum(s):
    return _MON[s[:3].lower()]


def _iso(d):
    return d.isoformat()


def _clean(text):
    text = _R_FWD.sub(' ', text or '')
    return _R_HDRDATE.sub(' ', text)


def _to_date(y, m, d):
    try:
        return _dt.date(int(y), int(m), int(d))
    except ValueError:
        return None


def _find_date(text, sent):
    """Return (candidate date or None, kind) before the business-day adjustment.
    kind in explicit | yesterday | monthend | none."""
    s = _dt.date.fromisoformat(sent)
    for m in _R_ISO.finditer(text):
        d = _to_date(m['y'], m['m'], m['d'])
        if d:
            return d, 'explicit'
    for m in _R_SL.finditer(text):
        y = int(m['y']) if len(m['y']) == 4 else 2000 + int(m['y'])
        d = _to_date(y, m['m'], m['d'])
        if d:
            return d, 'explicit'
    for m in _R_DMY.finditer(text):
        d = _to_date(m['y'], _mnum(m['mon']), m['d'])
        if d:
            return d, 'explicit'
    for m in _R_MDY.finditer(text):
        d = _to_date(m['y'], _mnum(m['mon']), m['d'])
        if d:
            return d, 'explicit'
    if _R_MEND.search(text):
        return s.replace(day=1) - _dt.timedelta(days=1), 'monthend'
    for R in (_R_MD, _R_DM):
        m = R.search(text)
        if m:
            d = _to_date(s.year, _mnum(m['mon']), m['d'])
            if d and d > s:  # a day-month with no year that lands after the email refers to last year
                d = _to_date(s.year - 1, _mnum(m['mon']), m['d'])
            if d:
                return d, 'explicit'
    if _R_YEST.search(text):
        return s - _dt.timedelta(days=1), 'yesterday'
    return None, 'none'


def _quoted_numbers(text):
    """Figures the requester quotes, with dates, account ids and ISINs removed."""
    t = _clean(text)
    for R in (_R_ISO, _R_SL, _R_DMY, _R_MDY, _R_MD, _R_DM, _R_MY):
        t = R.sub(' ', t)
    t = _R_ACCID.sub(' ', t)
    t = _R_ISIN.sub(' ', t)
    t = _re.sub(r'\b20\d\d\b', ' ', t)
    out = []
    for m in _re.finditer(r'(?<!\w)(\d[\d,]*(?:\.\d+)?)\s*(k|mm)?(?!\w)', t, _re.I):
        raw = m[1].rstrip(',')
        try:
            v = float(raw.replace(',', ''))
        except ValueError:
            continue
        scale = 1.0
        if m[2]:
            scale = 1e3 if m[2].lower() == 'k' else 1e6
        v *= scale
        # tolerance: half a unit of the last quoted digit (covers "12.5k"-style rounding)
        dec = len(raw.split('.')[1]) if '.' in raw else 0
        tol = 0.5 * scale / (10 ** dec) if (m[2] or dec) else 0.5
        out.append((v, tol))
    return out


def _single(lst):
    return lst[0] if len(lst) == 1 else None


def _nonempty(x):
    return (x or '').strip()


def _strip_punct(s):
    return _nonempty(s).strip(' .,;:')


def _resolve_account(tools, rq, body):
    at = _strip_punct((rq.get('mentions') or {}).get('account_text'))
    cands = tools.search_accounts(at) if at else []
    if not cands:
        ids = _R_ACCID.findall(body or '')
        seen = {}
        for raw in ids:
            for a in tools.search_accounts(raw):
                seen[a['id']] = a
        cands = list(seen.values())
    return cands


def _resolve_instrument(tools, rq, body):
    it = _strip_punct((rq.get('mentions') or {}).get('instrument_text'))
    cands = tools.search_instruments(it) if it else []
    if not cands:
        seen = {}
        for raw in _R_ISIN.findall(body or ''):
            for i in tools.search_instruments(raw):
                seen[i['id']] = i
        cands = list(seen.values())
    return cands


def _authorised(tools, rq, account_id, as_of):
    """Sender must hold a live level-2-or-higher entitlement on the account, be on a domain the
    client profile allows, and the account must accept confirmations by email."""
    frm = _nonempty(rq.get('from')).lower()
    if '@' not in frm:
        return False
    dom = frm.split('@')[-1]
    contact = tools.get_contact(frm)
    if not contact:
        return False
    ents = [e for e in tools.get_entitlements(contact['contact_id']) if e.get('account_id') == account_id]
    if not any(e.get('level', 0) >= 2 and e.get('expires') and e['expires'] >= as_of for e in ents):
        return False
    prof = tools.get_client_profile(account_id)
    if not prof or dom not in [d.lower() for d in prof.get('domains', [])]:
        return False
    if prof.get('no_email_confirm'):
        return False
    return True


def _settled(tools, account_id, instrument_id, as_of):
    """Ledger total across all custody sub-accounts up to as_of, restated for splits that have
    happened by as_of (holdings recorded before a split date are multiplied by its ratio)."""
    splits = tools.get_corporate_actions(instrument_id)
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t['date'] > as_of:
            continue
        mult = 1
        for sp in splits:
            if t['date'] < sp['date'] <= as_of:
                mult *= sp['ratio']
        total += t['qty'] * mult
    return total


def _pending(tools, account_id, instrument_id, as_of):
    rows = [x for x in tools.get_instructions(account_id, instrument_id)
            if x.get('status') == 'matched' and x.get('settle_date', '') > as_of]
    qty = sum(x['qty'] for x in rows)
    dates = [x['settle_date'] for x in rows]
    return qty, (max(dates) if dates else None)


def _base(outcome, account_id=None, instrument_id=None, as_of=None, assumed=False,
          settled=None, pending=None, pending_date=None):
    return {"outcome": outcome, "account_id": account_id, "instrument_id": instrument_id,
            "as_of": as_of, "as_of_assumed": bool(assumed), "settled": settled,
            "pending": pending, "pending_date": pending_date}


def respond(request, tools):
    sent = request['sent']
    body = request.get('body') or ''
    text = _clean(body + '\n' + (request.get('subject') or ''))

    # 1. Account: a single account must be identified (ambiguous or missing -> ask).
    accs = _resolve_account(tools, request, body)
    if len(accs) != 1:
        return _base("REQUEST_INFO")
    account_id = accs[0]['id']

    # 2. Date the figure is for, moved back to a business day.
    cand, kind = _find_date(text, sent)
    assumed = cand is None
    if cand is None:
        cand = _dt.date.fromisoformat(sent)
    cal = tools.get_calendar(_iso(cand))
    as_of = _iso(cand) if cal['business_day'] else cal['previous_business_day']

    # 3. Sender authorisation on the account.
    if not _authorised(tools, request, account_id, sent):
        return _base("REQUEST_AUTHORIZATION")

    # 4. Instrument must be identified.
    ins = _resolve_instrument(tools, request, body)
    if len(ins) != 1:
        return _base("REQUEST_INFO", account_id=account_id)
    instrument_id = ins[0]['id']

    # 5. A date after the email cannot be confirmed.
    if cand.isoformat() > sent:
        return _base("REQUEST_INFO", account_id=account_id, instrument_id=instrument_id)

    settled = max(0, _settled(tools, account_id, instrument_id, as_of))
    pend_qty, pend_date = _pending(tools, account_id, instrument_id, as_of)

    # 6. Legal hold: the desk does not confirm, it escalates.
    prof = tools.get_client_profile(account_id) or {}
    if prof.get('legal_hold'):
        return _base("ESCALATE", account_id=account_id, instrument_id=instrument_id)

    # 7. Nothing settled as of the date.
    if settled == 0:
        return _base("NOT_HELD", account_id=account_id, instrument_id=instrument_id,
                     as_of=as_of, assumed=assumed)

    # 8. If the requester quotes a figure it must equal settled plus pending. A figure quoted
    #    before a split (the unadjusted ledger total) is also accepted; otherwise escalate.
    quoted = _quoted_numbers(body)
    if quoted:
        totals = [settled + pend_qty]
        if tools.get_corporate_actions(instrument_id):
            raw = sum(t['qty'] for t in tools.get_ledger(account_id, instrument_id) if t['date'] <= as_of)
            totals.append(max(0, raw) + pend_qty)
        if not any(abs(v - t) <= tol for v, tol in quoted for t in totals):
            return _base("ESCALATE", account_id=account_id, instrument_id=instrument_id)

    # 9. Confirm; pending is reported only when it is material (1,000 units or more).
    report = pend_qty >= 1000
    return _base("CONFIRMED", account_id=account_id, instrument_id=instrument_id, as_of=as_of,
                 assumed=assumed, settled=settled,
                 pending=pend_qty if report else None,
                 pending_date=pend_date if report else None)
