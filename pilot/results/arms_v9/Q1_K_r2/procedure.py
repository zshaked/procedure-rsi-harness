"""Desk procedure: confirm a client's holding of a security.

Decision order (revised after feedback review):
  1. Candidate accounts from the account mention (fallback: account ids in body text).
     Instrument from the instrument mention (fallback: ISIN/ids in body text).
  2. Authorisation comes first. A qualifying entitlement is: a known sender contact, a level-3
     entitlement unexpired at the sent date, to an account whose client profile lists the sender's
     domain. If the mention resolves to exactly one account, that account must be qualifying, else
     REQUEST_AUTHORIZATION. If it is missing or ambiguous, REQUEST_INFO only when the sender holds a
     qualifying entitlement to one of the candidates (or to any account, when none were named);
     otherwise REQUEST_AUTHORIZATION.
  3. Unresolved instrument -> REQUEST_INFO.
  4. Legal hold on the profile -> ESCALATE.
  5. A single explicit date must be given and must be a business day -> else REQUEST_INFO.
  6. Settled quantity at the date (all sub-accounts, split-adjusted for splits on or before the
     date). Zero or less, including no ledger record at all -> NOT_HELD.
  7. Otherwise CONFIRMED. Pending = matched instructions settling after the date, reported only
     when at least 1% of the settled quantity.
"""
import datetime as dt
import re

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_ORD = r"(?:st|nd|rd|th)?"
PENDING_MATERIALITY = 0.01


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
    """Sorted account ids matching the account mention; body ids only when the mention gives none."""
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


def _qualifying_accounts(req, tools):
    """Accounts the sender may act for: known contact, level-3 entitlement unexpired at the sent
    date, and the sender's domain on that account's client profile."""
    sender = (req.get("from") or "").strip().lower()
    if "@" not in sender:
        return set()
    domain = sender.split("@", 1)[1]
    contact = tools.get_contact(sender)
    if not contact:
        return set()
    ref = req.get("sent") or dt.date.today().isoformat()
    out = set()
    for e in tools.get_entitlements(contact["contact_id"]):
        if e["level"] < 3 or e["expires"] < ref:
            continue
        prof = tools.get_client_profile(e["account_id"])
        if prof and domain in [d.lower() for d in prof.get("domains", [])]:
            out.add(e["account_id"])
    return out


def _decide_account(req, tools):
    """Return (account_id or None, needs_info). Raises a flag via return value for authorisation."""
    cands = _account_candidates(req, tools)
    qual = _qualifying_accounts(req, tools)
    if len(cands) == 1:
        return (cands[0], False) if cands[0] in qual else (None, "AUTH")
    # Missing or ambiguous account: clarify only if the sender may act for one of the candidates
    # (or, when nothing was named, for any account at all).
    if (cands and set(cands) & qual) or (not cands and qual):
        return None, "INFO"
    return None, "AUTH"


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

    account_id, flag = _decide_account(req, tools)
    if flag == "AUTH":
        return {**base, "outcome": "REQUEST_AUTHORIZATION"}
    if flag == "INFO":
        return {**base, "outcome": "REQUEST_INFO"}

    instrument_id = _resolve_instrument(req, tools)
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

    # Splits on or before the as-of date scale holdings recorded before the split date.
    rows = tools.get_ledger(account_id, instrument_id)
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
    pending = sum(x["qty"] for x in pend_rows)
    pending_date = max(x["settle_date"] for x in pend_rows) if pend_rows else None
    if pending <= 0 or pending < PENDING_MATERIALITY * settled:
        pending, pending_date = None, None
    return {**base, "outcome": "CONFIRMED", "settled": settled,
            "pending": pending, "pending_date": pending_date}
