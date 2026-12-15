import datetime as dt
import re

_MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                        'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}


def _strip_headers(body):
    # forwarded-message headers carry the email date, not the as-of date
    return re.sub(r'Date:\s*\S+', ' ', body)


def _explicit_dates(body):
    out = []
    for m in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', body):
        out.append((m.start(), m[0], dt.date(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', body):
        out.append((m.start(), m[0], dt.date(int(m[3]), int(m[1]), int(m[2]))))
    for m in re.finditer(r'\b(\d{1,2})[- ]([A-Za-z]{3})[a-z]*[- ](\d{4})\b', body):
        if m[2].lower() in _MON:
            out.append((m.start(), m[0], dt.date(int(m[3]), _MON[m[2].lower()], int(m[1]))))
    for m in re.finditer(r'\b([A-Za-z]{3})[a-z]* (\d{1,2}),? (\d{4})\b', body):
        if m[1].lower() in _MON:
            out.append((m.start(), m[0], dt.date(int(m[3]), _MON[m[1].lower()], int(m[2]))))
    for m in re.finditer(r'\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]* (\d{1,2}) ([A-Za-z]{3})[a-z]* (\d{4})\b', body):
        if m[2].lower() in _MON:
            out.append((m.start(), m[0], dt.date(int(m[3]), _MON[m[2].lower()], int(m[1]))))
    out.sort()
    return out


_QNUM = re.compile(r'(?:figure is|we show|records show|we have|show|our figure|figure:)\s*(\d[\d,]*(?:\.\d+)?)(mm|m|k)?\b', re.I)


def _quoted_figure(body):
    m = _QNUM.search(_strip_headers(body))
    if not m:
        return None
    v = float(m.group(1).replace(',', ''))
    mult = {'mm': 1e6, 'm': 1e6, 'k': 1e3, None: 1}[m.group(2).lower() if m.group(2) else None]
    return v * mult


def _business_day(tools, d):
    cal = tools.get_calendar(d.isoformat())
    return cal["business_day"], cal["previous_business_day"]


def _resolve_as_of(body, sent, tools):
    """Return (as_of date, assumed flag)."""
    b = _strip_headers(body).lower()
    ex = _explicit_dates(_strip_headers(body))
    if ex:
        d = ex[0][2]
        ok, prev = _business_day(tools, d)
        return (d.isoformat() if ok else prev), False
    if 'yesterday' in b:
        d = sent - dt.timedelta(days=1)
        ok, prev = _business_day(tools, d)
        return (d.isoformat() if ok else prev), False
    if re.search(r'month-end|end of last month|last day of last month|as (?:at|of) month|last month', b):
        first = sent.replace(day=1)
        d = first - dt.timedelta(days=1)
        ok, prev = _business_day(tools, d)
        return (d.isoformat() if ok else prev), False
    ok, prev = _business_day(tools, sent)
    return (sent.isoformat() if ok else prev), True


def _resolve_account(text, tools):
    if not text:
        return None
    hits = tools.search_accounts(text)
    return hits[0]["id"] if len(hits) == 1 else None


def _resolve_instrument(text, tools):
    if not text:
        return None
    hits = tools.search_instruments(text)
    return hits[0]["id"] if len(hits) == 1 else None


def _base(outcome, acc=None, ins=None):
    return {"outcome": outcome, "account_id": acc, "instrument_id": ins, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    body = request.get("body", "")
    m = request.get("mentions", {}) or {}
    acc = _resolve_account(m.get("account_text"), tools)
    if acc is None:
        return _base("REQUEST_INFO")
    as_of, assumed = _resolve_as_of(body, sent, tools)

    contact = tools.get_contact(request["from"])
    profile = tools.get_client_profile(acc) or {}
    dom = request["from"].split("@")[-1].lower()
    authorised = False
    if contact:
        for e in tools.get_entitlements(contact["contact_id"]):
            if e["account_id"] == acc and e["level"] >= 2 and e["expires"] >= request["sent"]:
                authorised = True
    domain_ok = dom in [d.lower() for d in profile.get("domains", [])]
    if not authorised or not domain_ok or profile.get("no_email_confirm"):
        return _base("REQUEST_AUTHORIZATION")

    ex = _explicit_dates(_strip_headers(body))
    if ex and ex[0][2] > sent:
        # a stated date that has not happened yet cannot be confirmed
        return _base("REQUEST_INFO", acc, _resolve_instrument(m.get("instrument_text"), tools))
    ins = _resolve_instrument(m.get("instrument_text"), tools)
    if ins is None:
        return _base("REQUEST_INFO", acc)
    if profile.get("legal_hold"):
        # the desk does not give a figure for a held account
        return _base("ESCALATE", acc, ins)

    # figure: sum of settled ledger over all sub-accounts up to as_of, split-adjusted
    rows = tools.get_ledger(acc, ins)
    splits = tools.get_corporate_actions(ins)
    settled = 0
    for t in rows:
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"] and as_of >= s["date"]:
                q = q * s["ratio"]
        settled += q
    pend = [i for i in tools.get_instructions(acc, ins) if i["status"] == "matched"
            and i["settle_date"] > as_of]
    quoted = _quoted_figure(body)
    pend_total = sum(p["qty"] for p in pend)
    if settled <= 0:
        out = _base("NOT_HELD", acc, ins)
    elif quoted is not None and abs(quoted - (settled + pend_total)) >= 0.5 and abs(quoted - settled) >= 0.5:
        out = _base("ESCALATE", acc, ins)
        out["as_of"] = as_of
        out["as_of_assumed"] = assumed
        out["settled"] = settled
        return out
    else:
        out = _base("CONFIRMED", acc, ins)
    out["as_of"] = as_of
    out["as_of_assumed"] = assumed
    if settled != 0:
        out["settled"] = settled
    if pend and pend_total >= 1000:
        out["pending"] = pend_total
        out["pending_date"] = max(p["settle_date"] for p in pend)
    return out
