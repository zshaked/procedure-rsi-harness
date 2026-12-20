"""Operations desk procedure: confirm a client's holding of a security (induced from archive)."""
import datetime as dt
import re

MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                       'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
MONRE = (r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|'
         r'aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)')
ENT_MIN_LEVEL = 3


def _date(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _strip_headers(body):
    # forwarded-message headers ("Date: 2026-02-06") are not the requested date
    return "\n".join(l for l in body.splitlines()
                     if not re.match(r'\s*(From|Date|Sent|To|Subject):', l))


def find_dates(body, sent, prev_bd=None):
    """Requested dates in order of appearance: list of date objects."""
    t = _strip_headers(body)
    s = dt.date.fromisoformat(sent)
    found = []
    for m in re.finditer(r'(\d{4})-(\d{2})-(\d{2})', t):
        d = _date(int(m[1]), int(m[2]), int(m[3]))
        if d:
            found.append((m.start(), d))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', t):
        d = _date(int(m[3]), int(m[1]), int(m[2]))
        if d:
            found.append((m.start(), d))
    for m in re.finditer(r'\b(\d{1,2})(?:st|nd|rd|th)?[- ]' + MONRE + r'[- ,]+(\d{4})\b', t, re.I):
        d = _date(int(m[3]), MON[m[2][:3].lower()], int(m[1]))
        if d:
            found.append((m.start(), d))
    for m in re.finditer(r'\b' + MONRE + r'\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b', t, re.I):
        d = _date(int(m[3]), MON[m[1][:3].lower()], int(m[2]))
        if d:
            found.append((m.start(), d))
    low = t.lower()
    for m in re.finditer(r'\byesterday\b', low):
        found.append((m.start(), s - dt.timedelta(days=1)))
    for m in re.finditer(r'\b(month-end|month end|end of last month|last day of last month|'
                         r'end of the last month)\b', low):
        found.append((m.start(), s.replace(day=1) - dt.timedelta(days=1)))
    for m in re.finditer(r'\btoday\b', low):
        found.append((m.start(), s))
    if prev_bd is not None:
        for m in re.finditer(r'\b(last|prior|previous) business day\b', low):
            found.append((m.start(), prev_bd))
    found.sort(key=lambda x: x[0])
    return [d for _, d in found]


def claimed_quantities(body):
    """Figures the client itself quotes ("we show X", "our records show X", ...)."""
    out = []
    pat = (r'(?:we show|we have|our figure is|our records show|records show|on our books|'
           r'we hold|shows|show|have)\s+(?:a total of\s+)?(\d[\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b')
    for m in re.finditer(pat, _strip_headers(body), re.I):
        v = float(m[1].replace(',', ''))
        suf = (m[2] or '').lower()
        if suf == 'k':
            v *= 1000
        elif suf in ('mm', 'm'):
            v *= 1e6
        out.append(v)
    return out


def _tokens_for_instrument(body):
    return set(re.findall(r'\b[A-Z]{2}[A-Z0-9]{9}\b', _strip_headers(body)))


def respond(request, tools):
    body = request.get("body") or ""
    sent = request["sent"]
    mentions = request.get("mentions") or {}
    sender = request["from"].strip().lower()
    base = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None,
            "as_of": None, "as_of_assumed": False, "settled": None,
            "pending": None, "pending_date": None}

    def out(**kw):
        r = dict(base)
        r.update(kw)
        return r

    # 1. Sender must be a known contact with an entitlement to the account.
    contact = tools.get_contact(sender)
    if contact is None:
        return out(outcome="REQUEST_AUTHORIZATION")
    ents = tools.get_entitlements(contact["contact_id"])

    # 2. Account: from the mention, otherwise from the sender's own entitlements.
    acc_text = mentions.get("account_text")
    account = None
    if acc_text:
        hits = tools.search_accounts(acc_text)
        if len(hits) == 1:
            account = hits[0]["id"]
        else:
            return out(outcome="REQUEST_INFO")
    if account is None and not acc_text:
        # identifiers quoted in the body (ACC-/SA- ids)
        ids = []
        for tok in re.findall(r'\b(?:ACC|SA)-\d+\b', _strip_headers(body), re.I):
            for h in tools.search_accounts(tok):
                if h["id"] not in ids:
                    ids.append(h["id"])
        if len(ids) == 1:
            account = ids[0]
    if account is None and not acc_text:
        cands = sorted({e["account_id"] for e in ents})
        if len(cands) == 1:
            account = cands[0]
        elif len(cands) > 1:
            return out(outcome="REQUEST_INFO")
    if account is None:
        return out(outcome="REQUEST_AUTHORIZATION" if not ents else "REQUEST_INFO")

    # 3. Authorization: a current level-3 entitlement to this account.
    dates = find_dates(body, sent, dt.date.fromisoformat(tools.get_calendar(sent)["previous_business_day"]))
    as_of = dates[0].isoformat() if dates else sent
    assumed = not dates
    ok_ent = [e for e in ents if e["account_id"] == account and e["level"] >= ENT_MIN_LEVEL
              and e["expires"] >= sent]
    prof = tools.get_client_profile(account) or {}
    if not ok_ent or prof.get("no_email_confirm"):
        return out(outcome="REQUEST_AUTHORIZATION", account_id=None)

    # 4. Instrument.
    ins_text = mentions.get("instrument_text")
    instrument = None
    if ins_text:
        ins = tools.search_instruments(ins_text)
        if len(ins) == 1:
            instrument = ins[0]["id"]
    if instrument is None and not ins_text:
        for tok in sorted(_tokens_for_instrument(body)):
            if tools.get_instrument(tok):
                instrument = tok
                break
    if instrument is None:
        return out(outcome="REQUEST_INFO", account_id=account)

    # 5. Date: the figure must be for a business day.
    if as_of > sent or not tools.get_calendar(as_of)["business_day"]:
        return out(outcome="REQUEST_INFO", account_id=account, instrument_id=instrument)

    # 6. Settled position at as_of across all sub-accounts; splits adjust earlier records.
    settled = 0
    split = tools.get_corporate_actions(instrument)
    for t in tools.get_ledger(account, instrument):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for sp in split:
            if sp["date"] <= as_of and t["date"] < sp["date"]:
                q = q * sp["ratio"]
        settled += q

    pend = [x for x in tools.get_instructions(account, instrument)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    pending_total = sum(x["qty"] for x in pend)

    res = dict(account_id=account, instrument_id=instrument, as_of=as_of, as_of_assumed=assumed)
    if prof.get("legal_hold"):
        return out(outcome="ESCALATE", account_id=account, instrument_id=instrument)
    if settled <= 0:
        return out(outcome="NOT_HELD", **res)

    claims = claimed_quantities(body)
    if claims:
        rel = min(min(abs(c - settled) / settled, abs(c - settled - pending_total) / (settled + pending_total or 1))
                  for c in claims)
        if rel > 0.05:
            return out(outcome="ESCALATE", account_id=account, instrument_id=instrument)

    return out(outcome="CONFIRMED", settled=settled, **res)
