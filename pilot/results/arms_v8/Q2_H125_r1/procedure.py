"""Position-confirmation procedure induced from the desk's histories.

Rules (see NOTES.md):
1. Resolve account and instrument from the mentions (fallback: ids in the body).
   Missing or ambiguous -> REQUEST_INFO.
2. Authorization: sender must be a known contact with a non-expired entitlement of
   level >= 2 on the account, and the sender's domain must be on the client profile.
   Otherwise -> REQUEST_AUTHORIZATION.
3. Legal hold, or no-email-confirm, on the client profile -> ESCALATE.
4. Date: explicit date in the body (or relative: yesterday, end of last month, month-end).
   No date -> the sent date, as_of_assumed=True. Non-business day -> previous business day.
5. Settled quantity = ledger summed over all custody sub-accounts up to as_of, with splits
   (dated on or before as_of) applied to earlier transactions. Zero -> NOT_HELD.
   Negative -> ESCALATE.
6. A figure quoted by the client that matches the settled quantity (directly or after a
   split factor) -> CONFIRMED; a mismatch -> ESCALATE.
7. Pending = matched settlement instructions settling after as_of; reported only when
   material (at least 1% of settled).
"""
import datetime as _dt
import re as _re

_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
           "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
_PENDING_MATERIALITY = 0.01


def _clean_body(body):
    out = []
    for line in (body or "").splitlines():
        s = line.strip()
        if not s:
            out.append("")
            continue
        if s.startswith("-----") or _re.match(r"^(From|Date|To|Subject|Cc)\s*:", s, _re.I):
            continue
        if _re.search(r"confidential and intended solely", s, _re.I):
            continue
        out.append(line)
    return "\n".join(out)


def _parse_date(body, sent):
    """Return (date, found_explicitly) for the position date, or (None, False)."""
    text = _clean_body(body)
    low = text.lower()
    hits = []
    for m in _re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text):
        hits.append((m.start(), (int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    for m in _re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        hits.append((m.start(), (int(m.group(3)), int(m.group(1)), int(m.group(2)))))
    for m in _re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-]+" + _MON + r"[a-z]*\.?[\s\-,]+(\d{4})\b", text, _re.I):
        hits.append((m.start(), (int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1)))))
    for m in _re.finditer(r"\b" + _MON + r"[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", text, _re.I):
        hits.append((m.start(), (int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2)))))
    if hits:
        hits.sort(key=lambda h: h[0])
        y, mo, d = hits[0][1]
        try:
            return _dt.date(y, mo, d), True
        except ValueError:
            pass
    # Named month without a year: take the sent year.
    for m in _re.finditer(r"\b" + _MON + r"[a-z]*\.?\s+(\d{1,2})\b(?!\s*,?\s*\d{4})", text, _re.I):
        try:
            return _dt.date(sent.year, _MONTHS[m.group(1).lower()[:3]], int(m.group(2))), True
        except ValueError:
            pass
    for m in _re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-]+" + _MON + r"[a-z]*\b(?![\s\-,]+\d{4})", text, _re.I):
        try:
            return _dt.date(sent.year, _MONTHS[m.group(2).lower()[:3]], int(m.group(1))), True
        except ValueError:
            pass
    if _re.search(r"\byesterday\b", low):
        return sent - _dt.timedelta(days=1), True
    if _re.search(r"\btoday\b", low):
        return sent, True
    if _re.search(r"(end of last month|last day of last month|month[- ]end)", low):
        first = sent.replace(day=1)
        return first - _dt.timedelta(days=1), True
    return None, False


def _to_business_day(tools, d):
    cal = tools.get_calendar(d.isoformat())
    if cal["business_day"]:
        return d
    return _dt.date.fromisoformat(cal["previous_business_day"])


def _parse_claim(body):
    """The figure the client quotes, or None."""
    text = _clean_body(body)
    m = _re.search(r"(?:figure is|we show|records show|shows|show|we have|have)\s+"
                   r"(-?\d[\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b", text, _re.I)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    suffix = (m.group(2) or "").lower()
    if suffix == "k":
        num *= 1000
    elif suffix in ("mm", "m"):
        num *= 1000000
    return int(round(num))


def _one(items):
    return items[0] if len(items) == 1 else None


def _resolve_account(tools, req):
    text = (req.get("mentions") or {}).get("account_text")
    if text:
        return _one(tools.search_accounts(text))
    ids = _re.findall(r"\b(ACC-\d{5}|SA-\d{6})\b", req.get("body") or "")
    for token in ids:
        hit = _one(tools.search_accounts(token))
        if hit:
            return hit
    return None


def _resolve_instrument(tools, req):
    text = (req.get("mentions") or {}).get("instrument_text")
    if not text:
        m = _re.search(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b", req.get("body") or "")
        text = m.group(1) if m else None
    if not text:
        return None
    hit = _one(tools.search_instruments(text))
    return hit["id"] if hit else None


def _info():
    return {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}


def respond(request, tools):
    sent = _dt.date.fromisoformat(request["sent"])
    acc = _resolve_account(tools, request)
    ins_id = _resolve_instrument(tools, request)
    if acc is None or ins_id is None:
        return _info()
    account_id = acc["id"]
    base = {"account_id": account_id, "instrument_id": ins_id}

    def out(outcome, **kw):
        r = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
             "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
        r.update(base)
        r.update(kw)
        return r

    # Authorization
    sender = (request.get("from") or "").strip().lower()
    contact = tools.get_contact(sender)
    if not contact:
        return out("REQUEST_AUTHORIZATION", account_id=None, instrument_id=None)
    ents = tools.get_entitlements(contact["contact_id"])
    entitled = any(e["account_id"] == account_id and e["level"] >= 2 and e["expires"] >= request["sent"]
                   for e in ents)
    profile = tools.get_client_profile(account_id)
    domain = sender.split("@")[-1] if "@" in sender else ""
    domain_ok = bool(profile) and domain in [d.lower() for d in profile.get("domains", [])]
    if not entitled or not domain_ok:
        return out("REQUEST_AUTHORIZATION", account_id=None, instrument_id=None)

    if profile.get("legal_hold") or profile.get("no_email_confirm"):
        return out("ESCALATE")

    # Position date
    d, explicit = _parse_date(request.get("body"), sent)
    if d is None:
        d, explicit = sent, False
    as_of = _to_business_day(tools, d).isoformat()
    assumed = not explicit

    settled = 0
    for t in tools.get_ledger(account_id, ins_id):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for c in tools.get_corporate_actions(ins_id):
            if c["date"] <= as_of and t["date"] < c["date"]:
                q *= c["ratio"]
        settled += q

    if settled == 0:
        return out("NOT_HELD", as_of=as_of, as_of_assumed=assumed)
    if settled < 0:
        return out("ESCALATE")

    claim = _parse_claim(request.get("body"))
    if claim is not None:
        candidates = {claim}
        for c in tools.get_corporate_actions(ins_id):
            if c["date"] <= as_of:
                candidates.add(claim * c["ratio"])
        if settled not in candidates:
            return out("ESCALATE")

    pend_qty, pend_date = 0, None
    for x in tools.get_instructions(account_id, ins_id):
        if x["status"] == "matched" and x["settle_date"] > as_of:
            pend_qty += x["qty"]
            if pend_date is None or x["settle_date"] > pend_date:
                pend_date = x["settle_date"]
    pending = pend_qty if pend_qty and pend_qty / settled >= _PENDING_MATERIALITY else None
    return out("CONFIRMED", as_of=as_of, as_of_assumed=assumed, settled=settled,
               pending=pending, pending_date=pend_date if pending else None)
