"""Desk procedure: confirm a client's holding of a security.

Decision order (inferred from histories and feedback):
  1. Candidate accounts from the account mention (fallback: body ids). Instrument from the
     instrument mention (fallback: body ISIN).
  2. Authorisation, per candidate account: sender is a known contact with a level-3 entitlement
     to the account that is unexpired at the request date, and the sender's domain is on the
     account profile ("valid" candidate).
     - One candidate, valid -> proceed.
     - One candidate, not valid -> REQUEST_AUTHORIZATION.
     - Several candidates: exactly one valid -> REQUEST_INFO (ask which account is meant);
       otherwise REQUEST_AUTHORIZATION.
     - No candidate: REQUEST_INFO if the sender's domain belongs to a client profile of an
       account the sender is entitled to (a known client, account unclear); otherwise
       REQUEST_AUTHORIZATION (a free-mail or unknown sender cannot be tied to any client).
  3. Instrument unresolved or ambiguous -> REQUEST_INFO.
  4. Profile flags (legal hold, no email confirmation) -> ESCALATE.
  5. A single explicit date must be given and must be a business day -> else REQUEST_INFO.
  6. Settled quantity at the date (all sub-accounts, split-adjusted for splits on or before
     the date). No ledger rows, or settled <= 0 -> NOT_HELD. Otherwise CONFIRMED with pending
     matched instructions settling after the date.
"""
import datetime as dt
import re

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_ORD = r"(?:st|nd|rd|th)?"


def _mon(s):
    return _MONTHS[s[:3].lower()]


def _valid(y, m, d):
    try:
        return dt.date(y, m, d).isoformat()
    except ValueError:
        return None


def _body_lines(body):
    """Body lines without forwarded-message headers (Date:/From:/Sent:/To:/Subject:)."""
    out = []
    for line in (body or "").splitlines():
        if re.match(r"\s*(date|from|sent|to|subject|cc)\s*:", line, re.I):
            continue
        out.append(line)
    return "\n".join(out)


def _extract_dates(text, sent):
    """Return the set of explicit ISO dates found in text."""
    found = set()
    sy = int(sent[:4]) if sent else dt.date.today().year
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        v = _valid(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if v:
            found.add(v)
    for m in re.finditer(r"\b" + _MONTH_RE + r"\.?\s+(\d{1,2})" + _ORD + r"(?:,?\s+(\d{4}))?\b", text, re.I):
        y = int(m.group(3)) if m.group(3) else sy
        v = _valid(y, _mon(m.group(1)), int(m.group(2)))
        if v:
            found.add(v)
    for m in re.finditer(r"\b(\d{1,2})" + _ORD + r"[\s\-/]+" + _MONTH_RE + r"\.?(?:[\s\-/,]+(\d{4}))?\b", text, re.I):
        y = int(m.group(3)) if m.group(3) else sy
        v = _valid(y, _mon(m.group(2)), int(m.group(1)))
        if v:
            found.add(v)
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        v = _valid(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        if v:
            found.add(v)
    return found


def _relative_dates(text, sent):
    """Relative date phrases resolved against the sent date. Returns set of ISO dates."""
    out = set()
    if not sent:
        return out
    s = dt.date.fromisoformat(sent)
    low = text.lower()
    if re.search(r"\byesterday\b", low):
        out.add((s - dt.timedelta(days=1)).isoformat())
    if re.search(r"\btoday\b", low):
        out.add(s.isoformat())
    if re.search(r"\b(end of|last day of) last month\b", low):
        first_this = s.replace(day=1)
        out.add((first_this - dt.timedelta(days=1)).isoformat())
    if re.search(r"\bmonth[\s-]?end\b", low):
        nxt = (s.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        out.add((nxt - dt.timedelta(days=1)).isoformat())
    return out


def _account_candidates(req, tools):
    m = req.get("mentions") or {}
    txt = (m.get("account_text") or "").strip()
    cleaned = re.sub(r"^(a/c|acct|account|a/c\.|fund)\s+", "", txt, flags=re.I).strip()
    candidates = []
    if cleaned:
        candidates = [a["id"] for a in tools.search_accounts(cleaned)]
    if not candidates:
        body = _body_lines(req.get("body"))
        for tok in set(re.findall(r"\b(?:ACC-\d+|SA-\d+)\b", body)):
            candidates += [a["id"] for a in tools.search_accounts(tok)]
    return sorted(set(candidates))


def _resolve_instrument(req, tools):
    m = req.get("mentions") or {}
    txt = (m.get("instrument_text") or "").strip()
    hits = []
    if txt:
        hits = [i["id"] for i in tools.search_instruments(txt)]
    if not hits:
        body = _body_lines(req.get("body"))
        for tok in set(re.findall(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b", body)):
            hits += [i["id"] for i in tools.search_instruments(tok)]
        hits = sorted(set(hits))
    return hits[0] if len(hits) == 1 else None


def _sender(req):
    return (req.get("from") or "").strip().lower()


def _valid_candidate(req, contact, account_id, tools):
    """Sender holds a level-3, unexpired entitlement to account_id and the sender's domain is
    on that account's profile."""
    if not contact or "@" not in _sender(req):
        return False
    domain = _sender(req).split("@", 1)[1]
    ref = req.get("sent") or dt.date.today().isoformat()
    ok_ent = any(e["account_id"] == account_id and e["level"] >= 3 and e["expires"] >= ref
                 for e in tools.get_entitlements(contact["contact_id"]))
    if not ok_ent:
        return False
    prof = tools.get_client_profile(account_id)
    if not prof:
        return False
    return domain in [d.lower() for d in prof.get("domains", [])]


def _known_client_domain(req, contact, tools):
    """Sender's domain is on the profile of some account the sender is entitled to."""
    if not contact or "@" not in _sender(req):
        return False
    domain = _sender(req).split("@", 1)[1]
    for e in tools.get_entitlements(contact["contact_id"]):
        prof = tools.get_client_profile(e["account_id"])
        if prof and domain in [d.lower() for d in prof.get("domains", [])]:
            return True
    return False


def respond(request, tools):
    try:
        return _respond(request, tools)
    except Exception:
        return {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None,
                "as_of": None, "as_of_assumed": False, "settled": None, "pending": None,
                "pending_date": None}


def _respond(request, tools):
    req = request
    base = {"outcome": None, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    sender = _sender(req)
    contact = tools.get_contact(sender) if "@" in sender else None

    # Step 1-2: account identification and authorisation.
    candidates = _account_candidates(req, tools)
    if not candidates:
        if _known_client_domain(req, contact, tools):
            return {**base, "outcome": "REQUEST_INFO"}
        return {**base, "outcome": "REQUEST_AUTHORIZATION"}
    valid = [a for a in candidates if _valid_candidate(req, contact, a, tools)]
    if len(candidates) == 1:
        if not valid:
            return {**base, "outcome": "REQUEST_AUTHORIZATION"}
        account_id = candidates[0]
    else:
        # Ambiguous mention: exactly one candidate the sender is entitled to -> ask which is meant;
        # otherwise the sender cannot be tied to the account -> authorisation.
        if len(valid) == 1:
            return {**base, "outcome": "REQUEST_INFO"}
        return {**base, "outcome": "REQUEST_AUTHORIZATION"}

    # Step 3: instrument.
    instrument_id = _resolve_instrument(req, tools)
    if not instrument_id:
        return {**base, "outcome": "REQUEST_INFO"}

    # Step 4: profile flags.
    prof = tools.get_client_profile(account_id) or {}
    if prof.get("legal_hold") or prof.get("no_email_confirm"):
        return {**base, "outcome": "ESCALATE", "account_id": account_id, "instrument_id": instrument_id}

    # Step 5: date.
    body = _body_lines(req.get("body"))
    sent = req.get("sent")
    dates = _extract_dates(body, sent) | _relative_dates(body, sent)
    if len(dates) != 1:
        return {**base, "outcome": "REQUEST_INFO"}
    as_of = dates.pop()
    if not tools.get_calendar(as_of)["business_day"]:
        return {**base, "outcome": "REQUEST_INFO"}

    # Step 6: position.
    base.update({"account_id": account_id, "instrument_id": instrument_id, "as_of": as_of})
    rows = tools.get_ledger(account_id, instrument_id)
    # Splits on or before the as-of date scale holdings recorded before the split date.
    splits = [s for s in tools.get_corporate_actions(instrument_id) if s["date"] <= as_of]
    settled = 0
    for r in rows:
        if r["date"] > as_of:
            continue
        q = r["qty"]
        for s in splits:
            if r["date"] < s["date"]:
                q *= s["ratio"]
        settled += q
    if not rows or settled <= 0:
        return {**base, "outcome": "NOT_HELD"}

    pend_rows = [x for x in tools.get_instructions(account_id, instrument_id)
                 if x["status"] == "matched" and x["settle_date"] > as_of]
    pending = sum(x["qty"] for x in pend_rows) or None
    pending_date = max(x["settle_date"] for x in pend_rows) if pend_rows else None
    return {**base, "outcome": "CONFIRMED", "settled": settled,
            "pending": pending, "pending_date": pending_date}
