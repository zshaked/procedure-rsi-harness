"""Operations desk procedure: confirm a client's holding of a security.

Deterministic; standard library only; reads state only through the `tools` argument.
"""
import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

PENDING_MIN_QTY = 1000   # matched settlements after the as-of date are reported once they reach this size
LEVEL_NEEDED = 3         # entitlement level needed to see a holding


def _result(outcome, account=None, instrument=None, as_of=None, assumed=False,
            settled=None, pending=None, pending_date=None):
    return {"outcome": outcome, "account_id": account, "instrument_id": instrument,
            "as_of": as_of, "as_of_assumed": bool(assumed), "settled": settled,
            "pending": pending, "pending_date": pending_date}


# ---------------------------------------------------------------- text helpers

def _clean_body(body):
    """Drop forwarded-message headers, quoted header lines and the disclaimer so that
    header dates (e.g. 'Date: 2026-02-02') are not read as the position date."""
    keep = []
    for line in (body or "").splitlines():
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith(("---------- forwarded", "from:", "date:", "sent:", "subject:", "to:", "cc:")):
            continue
        if low.startswith("this email and any attachments"):
            break
        keep.append(s)
    return "\n".join(keep)


def _fmt(y, m, d):
    try:
        return dt.date(y, m, d).isoformat()
    except ValueError:
        return None


def _month_num(name):
    return MONTHS.get(name[:3].lower())


def _last_day_prev_month(sent):
    first = dt.date.fromisoformat(sent).replace(day=1)
    return (first - dt.timedelta(days=1)).isoformat()


def _parse_date(text, sent):
    """Return (iso_date, found) for the position date in a cleaned email body.
    iso_date is None when a date phrase was found but could not be read."""
    t = text.lower()
    # relative phrases
    if re.search(r"\byesterday\b", t):
        return (dt.date.fromisoformat(sent) - dt.timedelta(days=1)).isoformat(), True
    if re.search(r"\b(last day of last month|end of last month|last month'?s? (?:end|close))\b", t):
        return _last_day_prev_month(sent), True
    if re.search(r"\b(month[- ]end|end of (the )?month)\b", t):
        return _last_day_prev_month(sent), True
    if re.search(r"\btoday\b", t):
        return sent, True

    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if m:
        return _fmt(int(m.group(1)), int(m.group(2)), int(m.group(3))), True
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        iso = _fmt(y, a, b)           # US order, month first
        if iso is None:
            iso = _fmt(y, b, a)
        return iso, True
    m = re.search(r"\b(\d{1,2})[- ]([A-Za-z]{3,9})[- ](\d{4})\b", text)
    if m and _month_num(m.group(2)):
        return _fmt(int(m.group(3)), _month_num(m.group(2)), int(m.group(1))), True
    m = re.search(r"\b([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", text)
    if m and _month_num(m.group(1)):
        return _fmt(int(m.group(3)), _month_num(m.group(1)), int(m.group(2))), True
    if re.search(r"\b(as of|as at|position date|date of)\b", t):
        # a date is asked for but could not be read
        return None, True
    return None, False


def _figure(text):
    """Quantity the client quotes ('we show 12,500', 'our records show 1.2mm')."""
    t = re.sub(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b|\b\d{1,2}-[A-Za-z]{3,9}-\d{4}\b", " ", text)
    t = re.sub(r"\b(?:19|20)\d{2}\b", " ", t)          # years are never quantities here
    t = re.sub(r"\bUS[0-9A-Z]{10}\b|\bACC-\d+\b|\bSA-\d+\b", " ", t)
    cands = []
    for m in re.finditer(r"(?<![\w.])(-?)(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|mm|m)?(?![\w])", t, re.I):
        raw = m.group(2).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        suf = (m.group(3) or "").lower()
        if suf == "k":
            v *= 1000
        elif suf in ("mm", "m"):
            v *= 1000000
        if m.group(1):
            v = -v
        if v != int(v) or v == 0:
            continue
        ctx = t[m.end():m.end() + 40].lower()
        if re.search(r"\b(show|shows|have|figure|books|records|units|shares)\b", ctx) or \
                re.search(r"\b(show|have|figure)\b", t[max(0, m.start() - 25):m.start()].lower()):
            cands.append(int(v))
    if len(set(cands)) == 1:
        return cands[0]
    return None


def _find_instrument_text(req):
    m = req.get("mentions") or {}
    return (m.get("instrument_text") or "").strip() or None


def _find_account_text(req):
    m = req.get("mentions") or {}
    text = (m.get("account_text") or "").strip()
    if text:
        return text
    # the extractor missed it: look for an account or sub-account id in the body
    ident = re.search(r"\b(ACC-\d+|SA-\d+)\b", _clean_body(req.get("body", "")))
    return ident.group(1) if ident else None


# ---------------------------------------------------------------- resolution

def _resolve_account(req, tools, contact, ents, sent):
    """Return (account_id, status). status is 'ok', 'info' (ask which account) or
    'auth' (the sender cannot be tied to the account at all)."""
    text = _find_account_text(req)
    live = {e["account_id"] for e in ents if e["expires"] >= sent}
    if text:
        hits = tools.search_accounts(text)
        if len(hits) == 1:
            return hits[0]["id"], "ok"
        if not hits:
            return None, "info"
        # several accounts share the name: ask which one only if the sender is linked to one of them
        if any(h["id"] in live for h in hits):
            return None, "info"
        return None, "auth"
    # no account named in the mention: use the sender's single live entitlement
    if len(live) == 1:
        return live.pop(), "ok"
    if not live:
        return None, "auth"
    return None, "info"


def _resolve_instrument(req, tools):
    text = _find_instrument_text(req)
    if not text:
        isin = re.search(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b", _clean_body(req.get("body", "")))
        text = isin.group(0) if isin else None
    if not text:
        return None
    hits = tools.search_instruments(text)
    if len(hits) == 1:
        return hits[0]["id"]
    return None


def _position(tools, account, instrument, as_of):
    splits = tools.get_corporate_actions(instrument)
    total = 0.0
    for t in tools.get_ledger(account, instrument):
        if t["date"] > as_of:
            continue
        q = float(t["qty"])
        for s in splits:
            if s["date"] <= as_of and t["date"] < s["date"]:
                q *= s["ratio"]
        total += q
    return int(round(total))


def _pending(tools, account, instrument, as_of):
    pend = [x for x in tools.get_instructions(account, instrument)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    qty = sum(x["qty"] for x in pend)
    if not pend or qty < PENDING_MIN_QTY:
        return None, None
    return qty, max(x["settle_date"] for x in pend)


# ---------------------------------------------------------------- procedure

def respond(request, tools):
    sent = request["sent"]
    from_addr = (request.get("from") or "").strip().lower()
    body = _clean_body(request.get("body", ""))

    contact = tools.get_contact(from_addr)
    if not contact:
        return _result("REQUEST_AUTHORIZATION")
    ents = tools.get_entitlements(contact["contact_id"])

    account, status = _resolve_account(request, tools, contact, ents, sent)
    if status == "auth":
        return _result("REQUEST_AUTHORIZATION")
    if status != "ok":
        return _result("REQUEST_INFO")

    # the sender must hold a live level-3 entitlement to this account
    live = [e for e in ents if e["account_id"] == account and e["expires"] >= sent
            and e["level"] >= LEVEL_NEEDED]
    if not live:
        return _result("REQUEST_AUTHORIZATION")

    instrument = _resolve_instrument(request, tools)
    if instrument is None:
        return _result("REQUEST_INFO")

    as_of, found = _parse_date(body, sent)
    assumed = False
    if not found:
        as_of, assumed = sent, True
    if as_of is None:
        return _result("REQUEST_INFO")
    if as_of > sent or not tools.get_calendar(as_of)["business_day"]:
        return _result("REQUEST_INFO")

    profile = tools.get_client_profile(account) or {}
    if profile.get("no_email_confirm"):
        return _result("REQUEST_AUTHORIZATION")

    settled = _position(tools, account, instrument, as_of)
    if settled == 0:
        return _result("NOT_HELD", account, instrument, as_of, assumed)

    if profile.get("legal_hold"):
        return _result("ESCALATE", account, instrument)

    quoted = _figure(body)
    if quoted is not None and quoted != settled:
        return _result("ESCALATE", account, instrument)

    pending, pending_date = _pending(tools, account, instrument, as_of)
    return _result("CONFIRMED", account, instrument, as_of, assumed, settled, pending, pending_date)
