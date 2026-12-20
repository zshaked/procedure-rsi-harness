"""Desk procedure: confirm a client's holding of a security (revised after feedback review).

Decision order (inferred from histories and feedback):
  1. Sender must be a known contact. Unknown sender -> REQUEST_AUTHORIZATION.
  2. Account gate, tested before anything else about the request:
     - Account named and it resolves to candidate accounts: the sender needs a live level-3
       entitlement to one of them AND a sender domain on that account's profile. Otherwise
       -> REQUEST_AUTHORIZATION (this includes a sender entitled only to a sibling account).
       If several candidates pass (ambiguous name) -> REQUEST_INFO.
     - No account identified (not named, or not resolvable): a sender with a live entitlement
       whose domain is registered on that account -> REQUEST_INFO (ask which account);
       otherwise -> REQUEST_AUTHORIZATION.
  3. Security must resolve to exactly one instrument -> else REQUEST_INFO.
  4. Legal hold on the account -> ESCALATE. (no_email_confirm is not an escalation trigger.)
  5. A single explicit date must be given and must be a business day -> else REQUEST_INFO.
  6. Settled quantity at the date (all sub-accounts, split-adjusted for splits on or before
     the date) > 0 -> CONFIRMED with matched instructions settling after the date.
     Otherwise, including no ledger rows at all -> NOT_HELD.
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


def _named_candidates(req, tools):
    """Accounts the request names (sorted ids). Empty if none can be identified."""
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
    return candidates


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


def _domain_ok(tools, account_id, dom):
    prof = tools.get_client_profile(account_id)
    if not prof:
        return False
    return dom in [d.lower() for d in prof.get("domains", [])]


def _entitled(tools, contact_id, account_id, sent):
    """Live level-3 entitlement to the account at the request date."""
    return any(e["account_id"] == account_id and e["level"] >= 3 and e["expires"] >= sent
               for e in tools.get_entitlements(contact_id))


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
    sent = req.get("sent") or dt.date.today().isoformat()

    sender = (req.get("from") or "").strip().lower()
    if "@" not in sender:
        return {**base, "outcome": "REQUEST_AUTHORIZATION"}
    dom = sender.split("@", 1)[1]
    contact = tools.get_contact(sender)
    if not contact:
        return {**base, "outcome": "REQUEST_AUTHORIZATION"}

    # Account gate. A sender entitled only to a sibling or other account is not authorised
    # for the named account, whatever the domain: authorization is needed.
    cands = _named_candidates(req, tools)
    if cands:
        passing = [a for a in cands
                   if _entitled(tools, contact["contact_id"], a, sent) and _domain_ok(tools, a, dom)]
        if not passing:
            return {**base, "outcome": "REQUEST_AUTHORIZATION"}
        if len(cands) > 1:
            return {**base, "outcome": "REQUEST_INFO"}
        account_id = cands[0]
    else:
        # No account identified: ask which account if the sender is a registered client contact
        # (live entitlement with a registered domain); otherwise authorization is needed.
        live = [e["account_id"] for e in tools.get_entitlements(contact["contact_id"])
                if e["expires"] >= sent]
        if any(_domain_ok(tools, a, dom) for a in live):
            return {**base, "outcome": "REQUEST_INFO"}
        return {**base, "outcome": "REQUEST_AUTHORIZATION"}

    iid = _resolve_instrument(req, tools)
    if not iid:
        return {**base, "outcome": "REQUEST_INFO", "account_id": account_id}

    prof = tools.get_client_profile(account_id) or {}
    if prof.get("legal_hold"):
        return {**base, "outcome": "ESCALATE", "account_id": account_id, "instrument_id": iid}

    body = _body_lines(req.get("body"))
    dates = _extract_dates(body, sent) | _relative_dates(body, sent)
    if len(dates) != 1:
        return {**base, "outcome": "REQUEST_INFO"}
    as_of = dates.pop()
    if not tools.get_calendar(as_of)["business_day"]:
        return {**base, "outcome": "REQUEST_INFO"}

    rows = tools.get_ledger(account_id, iid)

    # Splits on or before the as-of date scale holdings recorded before the split date.
    splits = [s for s in tools.get_corporate_actions(iid) if s["date"] <= as_of]
    settled = 0
    for r in rows:
        if r["date"] > as_of:
            continue
        q = r["qty"]
        for s in splits:
            if r["date"] < s["date"]:
                q *= s["ratio"]
        settled += q

    base.update({"account_id": account_id, "instrument_id": iid, "as_of": as_of})
    if settled <= 0:
        return {**base, "outcome": "NOT_HELD"}

    pend_rows = [x for x in tools.get_instructions(account_id, iid)
                 if x["status"] == "matched" and x["settle_date"] > as_of]
    pending = sum(x["qty"] for x in pend_rows) or None
    pending_date = max(x["settle_date"] for x in pend_rows) if pend_rows else None
    return {**base, "outcome": "CONFIRMED", "settled": settled,
            "pending": pending, "pending_date": pending_date}
