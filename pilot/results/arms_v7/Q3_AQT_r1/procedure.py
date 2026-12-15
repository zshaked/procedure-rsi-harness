import re
import datetime as dt

MONS = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
MON = r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'


def _mon(s):
    return MONS[s[:3].lower()]


def _safe_date(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _find_dates(text):
    out = []
    for m in re.finditer(r'(\d{4})-(\d{1,2})-(\d{1,2})', text):
        x = _safe_date(int(m[1]), int(m[2]), int(m[3]))
        if x: out.append(x)
    for m in re.finditer(r'(\d{1,2})/(\d{1,2})/(\d{4})', text):
        x = _safe_date(int(m[3]), int(m[1]), int(m[2]))
        if x: out.append(x)
    for m in re.finditer(r'(\d{1,2})(?:st|nd|rd|th)?[- ]' + MON + r'[- ,]+(\d{4})', text, re.I):
        x = _safe_date(int(m[3]), _mon(m[2]), int(m[1]))
        if x: out.append(x)
    for m in re.finditer(MON + r'\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})', text, re.I):
        x = _safe_date(int(m[3]), _mon(m[1]), int(m[2]))
        if x: out.append(x)
    return out


def _rel_dates(text, sent):
    out = []
    t = text.lower()
    if re.search(r'\byesterday\b', t):
        out.append(sent - dt.timedelta(days=1))
    if re.search(r'month[- ]end|end of (the )?(last|previous) month|last day of (the )?(last|previous) month', t):
        out.append(sent.replace(day=1) - dt.timedelta(days=1))
    return out


def _as_of(req, sent):
    text = (req.get('subject') or '') + '\n' + (req.get('body') or '')
    text = re.sub(r'Date: \d{4}-\d{2}-\d{2}', '', text)
    ex = sorted(set(_find_dates(text)))
    if ex:
        return ex[0], False
    rel = _rel_dates(text, sent)
    if rel:
        return rel[0], False
    return sent, True


def _num(s):
    s = s.replace(',', '')
    m = re.match(r'^(\d+(?:\.\d+)?)(k|m|mm)?$', s, re.I)
    if not m:
        return None
    mult = {'': 1, 'k': 1e3, 'm': 1e6, 'mm': 1e6}[(m[2] or '').lower()]
    return int(round(float(m[1]) * mult))


def _stated_figure(body):
    b = re.sub(r'\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b|\b\d{1,2}-[A-Za-z]{3}-\d{4}\b', '', body or '')
    m = re.findall(r'(?:show|have|records show|our figure is|figure is)\s+([\d,\.]+(?:k|mm|m)?)\b', b, re.I)
    vals = [_num(x) for x in m]
    vals = [v for v in vals if v is not None]
    return vals[0] if vals else None


def _holding(tools, aid, iid, as_of):
    led = tools.get_ledger(aid, iid)
    splits = [s for s in tools.get_corporate_actions(iid) if s['date'] <= as_of]
    total = 0
    for t in led:
        if t['date'] > as_of:
            continue
        q = t['qty']
        for s in splits:
            if t['date'] < s['date']:
                q = q * s['ratio']
        total += q
    return int(round(total))


def _respond(request, tools):
    sent = dt.date.fromisoformat(request['sent'])
    men = request.get('mentions') or {}
    acc_t = (men.get('account_text') or '').strip()
    ins_t = (men.get('instrument_text') or '').strip()
    base = {"outcome": None, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    contact = tools.get_contact(request['from'])
    ents = tools.get_entitlements(contact["contact_id"]) if contact else []
    as_of_d, assumed = _as_of(request, sent)
    as_of = as_of_d.isoformat()

    def live_l3(aid):
        return any(e["account_id"] == aid and e["level"] == 3 and (not e.get("expires") or e["expires"] >= request["sent"])
                   for e in ents)

    # 1. account
    if acc_t:
        accs = tools.search_accounts(acc_t)
        if len(accs) != 1:
            base["outcome"] = "REQUEST_INFO"
            return base
        aid = accs[0]["id"]
    else:
        cands = sorted({e["account_id"] for e in ents if e["level"] == 3 and (not e.get("expires") or e["expires"] >= request["sent"])})
        if len(cands) == 0:
            base["outcome"] = "REQUEST_AUTHORIZATION"
            return base
        if len(cands) > 1:
            base["outcome"] = "REQUEST_INFO"
            return base
        aid = cands[0]
    base["account_id"] = aid

    # 2. authorization
    prof = tools.get_client_profile(aid) or {}
    if not contact or not live_l3(aid) or prof.get("no_email_confirm"):
        base["outcome"] = "REQUEST_AUTHORIZATION"
        return base

    # 3. instrument
    inss = tools.search_instruments(ins_t) if ins_t else []
    if len(inss) != 1:
        base["outcome"] = "REQUEST_INFO"
        return base
    iid = inss[0]["id"]
    base["instrument_id"] = iid

    # 4. date
    if as_of_d > sent or not tools.get_calendar(as_of)["business_day"]:
        base["outcome"] = "REQUEST_INFO"
        return base

    base["as_of"], base["as_of_assumed"] = as_of, assumed
    if prof.get("legal_hold"):
        base["outcome"] = "ESCALATE"
        return base
    qty = _holding(tools, aid, iid, as_of)
    if qty <= 0:
        base["outcome"] = "NOT_HELD"
        return base
    stated = _stated_figure(request.get('body'))
    if stated is not None and abs(stated - qty) / qty > 0.05:
        base["outcome"] = "ESCALATE"
        return base
    base["outcome"] = "CONFIRMED"
    base["settled"] = qty
    pend = [x for x in tools.get_instructions(aid, iid)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    if pend:
        base["pending"] = sum(int(x["qty"]) for x in pend)
        base["pending_date"] = max(x["settle_date"] for x in pend)
    return base


def respond(request, tools):
    out = _respond(request, tools)
    if out["outcome"] == "REQUEST_AUTHORIZATION":
        out["account_id"] = None
        out["instrument_id"] = None
    return out
