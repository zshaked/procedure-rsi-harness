import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _out(outcome, **kw):
    base = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    base.update(kw)
    return base


def _month_num(s):
    return MONTHS.get(s[:3].lower())


def _parse_date(text, sent):
    """Return ISO date string or None. Relative phrases resolve against the sent date."""
    t = text.lower()
    s = dt.date.fromisoformat(sent)
    if re.search(r"\byesterday\b", t):
        return (s - dt.timedelta(days=1)).isoformat()
    if re.search(r"\b(end of|last day of) last month\b", t):
        first = s.replace(day=1)
        return (first - dt.timedelta(days=1)).isoformat()
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        return m.group(0)
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t)
    if m:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    m = re.search(r"\b([a-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", t)
    if m and _month_num(m.group(1)):
        return dt.date(int(m.group(3)), _month_num(m.group(1)), int(m.group(2))).isoformat()
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[ -]([a-z]{3,9})[ ,-]+(\d{4})\b", t)
    if m and _month_num(m.group(2)):
        return dt.date(int(m.group(3)), _month_num(m.group(2)), int(m.group(1))).isoformat()
    return None


def _date_text(body):
    """Pick the figure date out of the body: first phrase that parses, ignoring forwarded headers."""
    body = "\n".join(l for l in body.splitlines() if not re.match(r"\s*(Date|From|Sent|To|Subject):", l))
    cands = re.findall(r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4}|\d{1,2}[ -][A-Za-z]{3,9}[ ,-]+\d{4}|yesterday|(?:end of|last day of) last month|month-end)", body)
    return cands[0] if cands else None


def _find_account(req, tools):
    m = req.get("mentions") or {}
    text = m.get("account_text")
    hits = []
    if text:
        hits = tools.search_accounts(text)
    if not hits:
        ids = re.findall(r"\b(?:ACC|SA)-\d+\b", req.get("body", ""))
        for x in ids:
            if x.startswith("ACC-"):
                hits.append({"id": x})
            else:
                for a in tools.search_accounts(x):
                    hits.append(a)
    ids = sorted({h["id"] for h in hits})
    return ids[0] if len(ids) == 1 else None


def _find_instrument(req, tools):
    m = req.get("mentions") or {}
    text = m.get("instrument_text")
    hits = tools.search_instruments(text) if text else []
    if not hits:
        for tok in re.findall(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b", req.get("body", "")):
            hits = tools.search_instruments(tok) or hits
            if hits:
                break
    ids = sorted({h["id"] for h in hits})
    return ids[0] if len(ids) == 1 else None


def _authorised(req, account_id, tools):
    c = tools.get_contact(req["from"].lower())
    if not c:
        return False
    prof = tools.get_client_profile(account_id)
    if not prof:
        return False
    dom = req["from"].lower().split("@")[-1]
    if dom not in prof.get("domains", []):
        return False
    ref = dt.date.fromisoformat(req["sent"])
    for e in tools.get_entitlements(c["contact_id"]):
        if e["account_id"] == account_id and e["level"] >= 3 and dt.date.fromisoformat(e["expires"]) >= ref:
            return True
    return False


def _settled(account_id, instrument_id, as_of, tools):
    ref = dt.date.fromisoformat(as_of)
    total = 0
    acts = tools.get_corporate_actions(instrument_id)
    led = tools.get_ledger(account_id, instrument_id)
    for t in led:
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for a in acts:
            if a["type"] == "split" and dt.date.fromisoformat(a["date"]) <= ref and t["date"] < a["date"]:
                q = q * a["ratio"]
        total += q
    return total


FIGURE_TOLERANCE = 0.05


def _client_figure(body):
    """Quantity the client quotes for their own position, or None."""
    m = re.search(r"(?:figure is|records show|we show|we have|show|have)\s+(\d[\d,]*(?:\.\d+)?)(?![-/\d])\s*(k|mm|m)?\b",
                  body, re.I)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    mult = {"k": 1e3, "mm": 1e6, "m": 1e6}.get((m.group(2) or "").lower(), 1)
    return num * mult


def _figure_disagrees(client_qty, settled):
    if client_qty is None or settled is None:
        return False
    if settled == 0:
        return client_qty != 0
    return abs(client_qty - settled) / abs(settled) > FIGURE_TOLERANCE


def _pending(account_id, instrument_id, as_of, tools):
    rows = [x for x in tools.get_instructions(account_id, instrument_id)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    if not rows:
        return None, None
    return sum(x["qty"] for x in rows), max(x["settle_date"] for x in rows)


def respond(request, tools):
    req = request
    acc = _find_account(req, tools)
    if acc is None:
        return _out("REQUEST_INFO")
    if not _authorised(req, acc, tools):
        return _out("REQUEST_AUTHORIZATION")
    ins = _find_instrument(req, tools)
    if ins is None:
        return _out("REQUEST_INFO", account_id=acc)
    date_txt = _date_text(req.get("body", ""))
    try:
        as_of = _parse_date(date_txt, req["sent"]) if date_txt else None
    except ValueError:
        as_of = None
    if as_of is None:
        return _out("REQUEST_INFO", account_id=acc, instrument_id=ins)
    cal = tools.get_calendar(as_of)
    if not cal["business_day"]:
        return _out("REQUEST_INFO", account_id=acc, instrument_id=ins)
    prof = tools.get_client_profile(acc) or {}
    if prof.get("legal_hold") or prof.get("no_email_confirm"):
        return _out("ESCALATE", account_id=acc, instrument_id=ins)
    settled = _settled(acc, ins, as_of, tools)
    pend, pdate = _pending(acc, ins, as_of, tools)
    if settled == 0 and pend is None:
        return _out("NOT_HELD", account_id=acc, instrument_id=ins, as_of=as_of)
    if _figure_disagrees(_client_figure(req.get("body", "")), settled):
        return _out("ESCALATE", account_id=acc, instrument_id=ins)
    return _out("CONFIRMED", account_id=acc, instrument_id=ins, as_of=as_of,
                settled=settled, pending=pend, pending_date=pdate)
