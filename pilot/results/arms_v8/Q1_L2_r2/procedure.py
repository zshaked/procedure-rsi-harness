"""Desk procedure: confirm a client's holding of a security.

Decision order (revised after feedback review):
  1. Resolve account and instrument from the mentions (fallback: body text).
  2. Authorisation, before any request-detail check. If the account resolves: the sender must be
     a known contact with a level-3 entitlement to that account, unexpired at the request date,
     and the sender's domain on the account profile; otherwise -> REQUEST_AUTHORIZATION (this
     includes a sender with no relationship to the account at all). If the account does not
     resolve: a sender with no valid level-3 relationship to any account -> REQUEST_AUTHORIZATION;
     otherwise -> REQUEST_INFO.
  3. Account resolved but instrument not -> REQUEST_INFO.
  4. Legal hold on the profile -> ESCALATE. (No-email-confirm does not block confirmation.)
  5. A single explicit date must be given and must be a business day -> else REQUEST_INFO.
  6. Settled quantity at the date (all sub-accounts, split-adjusted for splits on or before
     the date) > 0 -> CONFIRMED. No ledger rows, or settled <= 0 -> NOT_HELD.
  7. CONFIRMED reports matched pending instructions settling after the date, only when they are
     material (about 1% of settled or more).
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


def _resolve_account(req, tools):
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
        candidates = sorted(set(candidates))
    return candidates[0] if len(candidates) == 1 else None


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


def _authorised(req, account_id, tools):
    sender = (req.get("from") or "").strip().lower()
    if "@" not in sender:
        return False
    domain = sender.split("@", 1)[1]
    contact = tools.get_contact(sender)
    if not contact:
        return False
    sent = req.get("sent")
    ref = sent or dt.date.today().isoformat()
    ok_ent = False
    for e in tools.get_entitlements(contact["contact_id"]):
        if e["account_id"] == account_id and e["level"] >= 3 and e["expires"] >= ref:
            ok_ent = True
    if not ok_ent:
        return False
    prof = tools.get_client_profile(account_id)
    if not prof:
        return False
    return domain in [d.lower() for d in prof.get("domains", [])]


def _authorised_somewhere(req, tools):
    """Unidentified account: sender holds a valid level-3 entitlement, unexpired at the request
    date, to at least one account whose profile lists the sender's domain."""
    sender = (req.get("from") or "").strip().lower()
    if "@" not in sender:
        return False
    domain = sender.split("@", 1)[1]
    contact = tools.get_contact(sender)
    if not contact:
        return False
    ref = req.get("sent") or dt.date.today().isoformat()
    for e in tools.get_entitlements(contact["contact_id"]):
        if e["level"] >= 3 and e["expires"] >= ref and _authorised(req, e["account_id"], tools):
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
    base ={"outcome": None, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    account_id = _resolve_account(req, tools)
    instrument_id = _resolve_instrument(req, tools)

    # Authorisation comes before any request-detail check. Sender with no valid level-3
    # relationship to the named account (none at all, expired, or wrong domain) -> authorisation.
    if account_id:
        if not _authorised(req, account_id, tools):
            return {**base, "outcome": "REQUEST_AUTHORIZATION"}
    else:
        # Account not identifiable: only a sender with a valid, domain-matched level-3 relationship
        # to some account may be asked to clarify; anyone else needs authorisation.
        if not _authorised_somewhere(req, tools):
            return {**base, "outcome": "REQUEST_AUTHORIZATION"}
        return {**base, "outcome": "REQUEST_INFO"}
    if not instrument_id:
        return {**base, "outcome": "REQUEST_INFO"}

    prof = tools.get_client_profile(account_id) or {}
    if prof.get("legal_hold"):
        return {**base, "outcome": "ESCALATE", "account_id": account_id, "instrument_id": instrument_id}

    body = _body_lines(req.get("body"))
    sent = req.get("sent")
    dates = _extract_dates(body, sent) | _relative_dates(body, sent)
    if len(dates) != 1:
        return {**base, "outcome": "REQUEST_INFO"}
    as_of = dates.pop()
    if not tools.get_calendar(as_of)["business_day"]:
        return {**base, "outcome": "REQUEST_INFO"}

    # No ledger rows means no position at all: an answer of NOT_HELD, not a clarification request.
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

    base.update({"account_id": account_id, "instrument_id": instrument_id, "as_of": as_of})
    if settled <= 0:
        return {**base, "outcome": "NOT_HELD"}

    pend_rows = [x for x in tools.get_instructions(account_id, instrument_id)
                 if x["status"] == "matched" and x["settle_date"] > as_of]
    pending_qty = sum(x["qty"] for x in pend_rows)
    # The desk reports pending settlement only when it is material (about 1% of settled or more);
    # a token amount such as 51 units against 18,162 is not reported.
    if pend_rows and pending_qty >= 0.01 * settled:
        pending = pending_qty
        pending_date = max(x["settle_date"] for x in pend_rows)
    else:
        pending, pending_date = None, None
    return {**base, "outcome": "CONFIRMED", "settled": settled,
            "pending": pending, "pending_date": pending_date}
