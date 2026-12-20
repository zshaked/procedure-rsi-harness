import datetime as _dt
import re

_MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
_DAYS = ('sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat')
_ACCID = re.compile(r'\b(?:ACC|SA)-\d+\b', re.I)
_ISIN = re.compile(r'\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b')
_TOK = re.compile(r"[A-Za-z0-9][A-Za-z0-9&\-\.']*")
_TOL = 0.05  # relative gap between stated and settled figure above which the desk escalates
_PENDING_MIN = 2000  # matched future settlements are reported only from this quantity


def _strip_headers(text):
    return re.sub(r"(?m)^(From|Date|Sent|To|Subject):.*$", "", text or "")


def _month_end(y, m):
    nxt = _dt.date(y + (m == 12), m % 12 + 1, 1)
    return nxt - _dt.timedelta(days=1)


def _explicit_dates(text, sent=None):
    t = _strip_headers(text)
    S = _dt.date.fromisoformat(sent) if sent else None
    out = []

    def _year(two_or_four):
        y = int(two_or_four)
        return 2000 + y if y < 100 else y

    for m in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', t):
        out.append((m.start(), _dt.date(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b', t):
        try:
            out.append((m.start(), _dt.date(_year(m[3]), int(m[1]), int(m[2]))))
        except ValueError:
            pass
    for m in re.finditer(r'\b(\d{1,2})(?:st|nd|rd|th)?[ -]+([A-Za-z]{3,9})\.?(?:[ ,-]+(\d{4}))?\b', t):
        mo = _MON.get(m[2].lower()[:3])
        if mo and m[2].lower() not in _DAYS:
            y = int(m[3]) if m[3] else (S.year if S else None)
            if y is None:
                continue
            try:
                dd = _dt.date(y, mo, int(m[1]))
                if not m[3] and dd > S:
                    dd = _dt.date(y - 1, mo, int(m[1]))
                out.append((m.start(), dd))
            except ValueError:
                pass
    for m in re.finditer(r'\b([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?\b', t):
        mo = _MON.get(m[1].lower()[:3])
        if mo and m[1].lower() not in _DAYS:
            y = int(m[3]) if m[3] else (S.year if S else None)
            if y is None:
                continue
            try:
                dd = _dt.date(y, mo, int(m[2]))
                if not m[3] and dd > S:
                    dd = _dt.date(y - 1, mo, int(m[2]))
                out.append((m.start(), dd))
            except ValueError:
                pass
    out.sort()
    return out


def _as_of(body, sent, tools=None):
    """Return (date, assumed). Explicit date first, then relative phrases, else sent date (assumed)."""
    S = _dt.date.fromisoformat(sent)
    ex = _explicit_dates(body, sent)
    if ex:
        return ex[0][1], False
    b = _strip_headers(body).lower()
    if re.search(r'\byesterday\b', b):
        return S - _dt.timedelta(1), False
    if re.search(r'\btoday\b', b):
        return S, False
    if re.search(r'\b(last|previous|prior) business day\b', b) and tools is not None:
        return _dt.date.fromisoformat(tools.get_calendar(sent)["previous_business_day"]), False
    y, m = (S.year, S.month - 1) if S.month > 1 else (S.year - 1, 12)
    if re.search(r'\b(end of|last day of) last month\b', b):
        return _month_end(y, m), False
    if re.search(r'\b(month-end|month end|end of month|end-of-month)\b', b):
        return _month_end(y, m), False
    if re.search(r'\b(year-end|year end|end of (the )?(last )?year)\b', b):
        return _dt.date(S.year - 1, 12, 31), False
    if re.search(r'\b(quarter-end|quarter end|end of (the )?(last )?quarter)\b', b):
        q_start_month = ((S.month - 1) // 3) * 3 + 1
        return _month_end(S.year, q_start_month - 1) if q_start_month > 1 else _dt.date(S.year - 1, 12, 31), False
    return S, True


def _is_business_day(tools, d):
    return tools.get_calendar(d.isoformat())["business_day"]


def _stated_qty(body):
    b = _strip_headers(body).replace('\u00a0', ' ')
    m = re.search(r'(?:figure is|we show|records show|books (?:show|are|is)|we have|we hold|on our books|show|have)\s+(-?\d[\d,]*(?:\.\d+)?)(\s*(?:k|mm|m)\b)?', b, re.I)
    if not m:
        return None
    v = float(m.group(1).replace(',', ''))
    unit = (m.group(2) or '').strip().lower()
    return v * {'k': 1e3, 'mm': 1e6, 'm': 1e6}.get(unit, 1)


def _settled(tools, account_id, instrument_id, d):
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] <= d.isoformat():
            mult = 1
            for s in tools.get_corporate_actions(instrument_id):
                if t["date"] < s["date"] <= d.isoformat():
                    mult *= s["ratio"]
            total += t["qty"] * mult
    return int(round(total))


def _ngrams(text, maxn=5):
    toks = [t.rstrip(".") for t in _TOK.findall(text)]
    for n in range(1, maxn + 1):
        for i in range(len(toks) - n + 1):
            yield " ".join(toks[i:i + n])


def _out(outcome, account_id=None, instrument_id=None, as_of=None, assumed=False, settled=None):
    return {"outcome": outcome, "account_id": account_id, "instrument_id": instrument_id,
            "as_of": as_of, "as_of_assumed": assumed, "settled": settled, "pending": None,
            "pending_date": None}


def _body_accounts(tools, body):
    found = []
    for m in _ACCID.finditer(_strip_headers(body)):
        for a in tools.search_accounts(m.group(0)):
            if a["id"] not in found:
                found.append(a["id"])
    if not found:
        for ng in _ngrams(_strip_headers(body)):
            if len(ng) < 4:
                continue
            for a in tools.search_accounts(ng):
                names = (a["name"].lower(), (a["short_name"] or "").lower(), a["id"].lower())
                if ng.lower() in names and a["id"] not in found:
                    found.append(a["id"])
    return found


def _body_instruments(tools, body):
    found = []
    for m in _ISIN.finditer(_strip_headers(body)):
        for i in tools.search_instruments(m.group(0)):
            if i["id"] not in found:
                found.append(i["id"])
    if not found:
        for ng in _ngrams(_strip_headers(body)):
            if len(ng) < 2:
                continue
            for i in tools.search_instruments(ng):
                if i["id"] not in found:
                    found.append(i["id"])
    return found


def respond(request, tools):
    body = request.get("body", "")
    sent = request["sent"]
    m = request.get("mentions") or {}
    contact = tools.get_contact(request["from"].lower())
    acc_text = (m.get("account_text") or "").strip()
    ins_text = (m.get("instrument_text") or "").strip()

    d, assumed = _as_of(body, sent, tools)
    as_of = d.isoformat()

    accs = [a["id"] for a in tools.search_accounts(acc_text)] if acc_text else []
    if not accs:
        accs = _body_accounts(tools, body)
    inss = [i["id"] for i in tools.search_instruments(ins_text)] if ins_text else []
    if not inss:
        inss = _body_instruments(tools, body)

    if contact is None:
        return _out("REQUEST_AUTHORIZATION")
    ents = tools.get_entitlements(contact["contact_id"])

    if not accs and ents:
        held = sorted({e["account_id"] for e in ents})
        if len(held) == 1:
            accs = held
        elif not held:
            return _out("REQUEST_AUTHORIZATION")
    if not accs:
        if not ents:
            return _out("REQUEST_AUTHORIZATION")
        return _out("REQUEST_INFO", as_of=as_of, assumed=assumed)
    if len(accs) != 1:
        return _out("REQUEST_INFO", as_of=as_of, assumed=assumed)
    acc = accs[0]
    mine = [e for e in ents if e["account_id"] == acc]
    if not mine or mine[0]["level"] != 3 or mine[0]["expires"] < sent:
        return _out("REQUEST_AUTHORIZATION")
    profile = tools.get_client_profile(acc) or {}
    if profile.get("no_email_confirm"):
        return _out("REQUEST_AUTHORIZATION")

    if len(inss) != 1:
        return _out("REQUEST_INFO", acc, None, as_of, assumed)
    ins = inss[0]

    if d > _dt.date.fromisoformat(sent) or not _is_business_day(tools, d):
        return _out("REQUEST_INFO", acc, ins, as_of, assumed)

    settled = _settled(tools, acc, ins, d)
    if settled <= 0:
        return _out("NOT_HELD", acc, ins, as_of, assumed)

    stated = _stated_qty(body)
    if stated is not None and abs(stated - settled) > _TOL * abs(settled):
        return _out("ESCALATE", acc, ins)

    res = _out("CONFIRMED", acc, ins, as_of, assumed, settled)
    future = [x for x in tools.get_instructions(acc, ins)
              if x["status"] == "matched" and x["settle_date"] > as_of]
    pq = sum(x["qty"] for x in future)
    if future and pq >= _PENDING_MIN:
        res["pending"] = pq
        res["pending_date"] = max(x["settle_date"] for x in future)
    return res
