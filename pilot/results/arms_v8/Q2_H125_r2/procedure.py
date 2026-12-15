"""Operations desk procedure: confirm a client's holding of a security.

Uses only the standard library and the `tools` argument.
"""
import datetime as _dt
import re as _re

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_RELATIVE_MONTH_END = _re.compile(r"(end of (the )?last month|last day of (the )?last month|month[- ]?end|end of (the )?month)", _re.I)
_NUM = r"-?\d[\d,]*(?:\.\d+)?"


def _iso(d):
    return d.isoformat()


def _business_day_on_or_before(tools, iso):
    cal = tools.get_calendar(iso)
    return iso if cal["business_day"] else cal["previous_business_day"]


def _parse_explicit_date(text):
    """Return an ISO date string found in text, or None."""
    t = text
    m = _re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        return _safe(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t)
    if m:
        return _safe(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    mon = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
    m = _re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[ -]" + mon + r"[ ,-]+(\d{4})\b", t, _re.I)
    if m:
        return _safe(int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1)))
    m = _re.search(r"\b" + mon + r"\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", t, _re.I)
    if m:
        return _safe(int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2)))
    return None


def _safe(y, mo, d):
    try:
        return _iso(_dt.date(y, mo, d))
    except ValueError:
        return None


def _strip_headers(body):
    """Drop forwarded-message header lines so their dates are not read as the position date."""
    keep = []
    for line in body.splitlines():
        if _re.match(r"\s*(-{3,}\s*Forwarded message|From:|Date:|To:|Subject:|Sent:|Cc:)", line, _re.I):
            continue
        keep.append(line)
    return "\n".join(keep)


def _as_of(body, sent, tools):
    """Return (as_of_iso or None, assumed_bool)."""
    sent_d = _dt.date.fromisoformat(sent)
    body = _strip_headers(body)
    if _re.search(r"\byesterday\b", body, _re.I):
        d = _iso(sent_d - _dt.timedelta(days=1))
        return _business_day_on_or_before(tools, d), False
    if _re.search(r"\btoday\b", body, _re.I) and not _parse_explicit_date(body):
        return _business_day_on_or_before(tools, sent), False
    if _RELATIVE_MONTH_END.search(body):
        first = sent_d.replace(day=1)
        last_prev = first - _dt.timedelta(days=1)
        return _business_day_on_or_before(tools, _iso(last_prev)), False
    explicit = _parse_explicit_date(body)
    if explicit:
        return _business_day_on_or_before(tools, explicit), False
    return _business_day_on_or_before(tools, sent), True


def _client_figure(body):
    """Quantity quoted by the client, or None."""
    m = _re.search(r"(?:figure (?:is|of)|we show|records show|we have|books show|show)\s+(" + _NUM + r")\s*(k|mm)?\b",
                   body, _re.I)
    if not m:
        return None
    raw = m.group(1).replace(",", "")
    try:
        v = float(raw)
    except ValueError:
        return None
    mult = {"k": 1e3, "mm": 1e6}.get((m.group(2) or "").lower(), 1)
    return int(round(v * mult))


def _resolve_account(req, tools):
    m = req.get("mentions") or {}
    text = m.get("account_text")
    cands = tools.search_accounts(text) if text else []
    if len(cands) != 1:
        ids = _re.findall(r"\b(?:ACC-\d{5}|SA-\d{6})\b", req.get("body", ""))
        found = []
        for i in ids:
            found += [a["id"] for a in tools.search_accounts(i)]
        found = sorted(set(found))
        if len(found) == 1:
            return found[0]
        return None
    return cands[0]["id"]


def _resolve_instrument(req, tools):
    m = req.get("mentions") or {}
    text = m.get("instrument_text")
    cands = tools.search_instruments(text) if text else []
    if len(cands) != 1:
        isins = _re.findall(r"\bUS[A-Z0-9]{10}\b", req.get("body", ""))
        found = set()
        for i in isins:
            if tools.get_instrument(i):
                found.add(i)
        return found.pop() if len(found) == 1 else None
    return cands[0]["id"]


def _authorized(tools, sender, account_id, sent, body_domain_ok):
    c = tools.get_contact(sender)
    if not c:
        return False
    for e in tools.get_entitlements(c["contact_id"]):
        if e["account_id"] != account_id:
            continue
        if e["level"] >= 2 and e["expires"] >= sent:
            return True
    return False


def _figure_agrees(tools, instrument_id, client_qty, settled):
    """Client figure agrees with our position, or with it on the pre-split basis."""
    if client_qty == settled:
        return True
    for s in tools.get_corporate_actions(instrument_id):
        if s["ratio"] and client_qty * s["ratio"] == settled:
            return True
    return False


def _position(tools, account_id, instrument_id, as_of):
    total = 0
    splits = tools.get_corporate_actions(instrument_id)
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"] <= as_of:
                q *= s["ratio"]
        total += q
    return int(round(total))


def _pending(tools, account_id, instrument_id, as_of):
    rows = [x for x in tools.get_instructions(account_id, instrument_id)
            if x["status"] != "cancelled" and x["settle_date"] > as_of]
    return rows


def _out(outcome, account_id=None, instrument_id=None, as_of=None, assumed=False,
         settled=None, pending=None, pending_date=None):
    return {"outcome": outcome, "account_id": account_id, "instrument_id": instrument_id,
            "as_of": as_of, "as_of_assumed": bool(assumed), "settled": settled,
            "pending": pending, "pending_date": pending_date}


def respond(request, tools):
    sent = request["sent"]
    body = request.get("body", "")
    sender = request["from"].strip().lower()

    account_id = _resolve_account(request, tools)
    instrument_id = _resolve_instrument(request, tools)
    if account_id is None or instrument_id is None:
        return _out("REQUEST_INFO")

    as_of, assumed = _as_of(body, sent, tools)

    # Authorization: entitled contact (level >= 2, unexpired) from a domain of the client.
    profile = tools.get_client_profile(account_id) or {"domains": [], "legal_hold": False}
    domain = sender.split("@")[-1]
    if not _authorized(tools, sender, account_id, sent, True) or domain not in profile.get("domains", []):
        return _out("REQUEST_AUTHORIZATION", account_id, instrument_id)

    settled = _position(tools, account_id, instrument_id, as_of)
    pend = _pending(tools, account_id, instrument_id, as_of)
    if any(x["status"] == "unmatched" for x in pend) or profile.get("legal_hold"):
        return _out("ESCALATE", account_id, instrument_id)

    if settled < 0:
        return _out("ESCALATE", account_id, instrument_id)
    if settled == 0:
        return _out("NOT_HELD", account_id, instrument_id, as_of, assumed)

    client_qty = _client_figure(body)
    if client_qty is not None and not _figure_agrees(tools, instrument_id, client_qty, settled):
        return _out("ESCALATE", account_id, instrument_id)

    pending_qty, pending_date = None, None
    if pend:
        pending_qty = sum(x["qty"] for x in pend)
        pending_date = max(x["settle_date"] for x in pend)
    return _out("CONFIRMED", account_id, instrument_id, as_of, assumed, settled, pending_qty, pending_date)
