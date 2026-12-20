"""Holding-confirmation desk procedure (induced from histories).

Order of checks:
  1. sender authorisation gate. Authorised means an unexpired level-3 entitlement, with the
     sender's domain in that client's domains. If the account is resolved, the gate is applied
     to that account; if not, it is applied to any account (else REQUEST_AUTHORIZATION).
  2. account resolved uniquely (else REQUEST_INFO)
  3. legal hold / no-email-confirm accounts -> ESCALATE
  4. instrument resolved uniquely (else REQUEST_INFO)
  5. as-of date present and a business day (else REQUEST_INFO)
  6. quantity at as-of <= 0, including no ledger rows for the pair (no record = no holding)
     -> NOT_HELD
  7. otherwise CONFIRMED: split-adjusted settled quantity, pending = matched instructions
     settling after the as-of date.
"""
import datetime as dt
import re

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_HEADER_RE = re.compile(r"^\s*(From|Date|Subject|To|Sent|Cc):", re.I)
_ISIN_RE = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b")
_ID_RE = re.compile(r"\b(ACC-\d{5}|SA-\d{6})\b")


def _mon(s):
    return _MONTHS[s.lower()[:3]]


def _safe(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _clean_body(text):
    lines = []
    for ln in text.splitlines():
        if _HEADER_RE.match(ln):
            continue
        lines.append(ln)
    return "\n".join(lines)


def _explicit_dates(text, sent):
    """Return the list of explicit calendar dates in order of appearance."""
    found = []
    pats = [
        (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
        (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy"),
        (re.compile(r"\b" + _MON_RE + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I), "mdy_name"),
        (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-]+" + _MON_RE + r"[\s\-,]+(\d{4})\b", re.I), "dmy_name"),
        (re.compile(r"\b" + _MON_RE + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!\s*,?\s*\d{4})", re.I), "md_noyear"),
        (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-]+" + _MON_RE + r"\b(?![\s\-,]+\d{4})", re.I), "dm_noyear"),
    ]
    for rx, kind in pats:
        for m in rx.finditer(text):
            pos = m.start()
            try:
                if kind == "ymd":
                    d = _safe(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                elif kind == "mdy":
                    d = _safe(int(m.group(3)), int(m.group(1)), int(m.group(2)))
                elif kind == "mdy_name":
                    d = _safe(int(m.group(3)), _mon(m.group(1)), int(m.group(2)))
                elif kind == "dmy_name":
                    d = _safe(int(m.group(3)), _mon(m.group(2)), int(m.group(1)))
                elif kind == "md_noyear":
                    d = _safe(sent.year, _mon(m.group(1)), int(m.group(2)))
                else:
                    d = _safe(sent.year, _mon(m.group(2)), int(m.group(1)))
            except (ValueError, KeyError):
                d = None
            if d:
                found.append((pos, d))
    found.sort(key=lambda x: x[0])
    return [d for _, d in found]


def _relative_date(text, sent):
    low = text.lower()
    if re.search(r"\byesterday\b", low):
        return sent - dt.timedelta(days=1), low.find("yesterday")
    if re.search(r"\b(end of last month|last day of last month|last day of the previous month|end of the previous month)\b", low):
        first_this = sent.replace(day=1)
        return first_this - dt.timedelta(days=1), 0
    if re.search(r"\b(month[- ]end|end of (the )?month)\b", low):
        first_this = sent.replace(day=1)
        return first_this - dt.timedelta(days=1), 0
    return None, None


def _as_of(body, sent):
    text = _clean_body(body)
    explicit = _explicit_dates(text, sent)
    if explicit:
        return explicit[0]
    rel, _ = _relative_date(text, sent)
    return rel


def _resolve_account(req, tools):
    m = req.get("mentions") or {}
    text = (m.get("account_text") or "").strip()
    cands = []
    if text:
        cands = tools.search_accounts(text)
    if not cands:
        ids = _ID_RE.findall(_clean_body(req.get("body") or ""))
        ids = list(dict.fromkeys(ids))
        if len(ids) == 1:
            cands = tools.search_accounts(ids[0])
    if len(cands) == 1:
        return cands[0]["id"]
    return None


def _resolve_instrument(req, tools):
    m = req.get("mentions") or {}
    text = (m.get("instrument_text") or "").strip()
    cands = tools.search_instruments(text) if text else []
    if not cands:
        isins = list(dict.fromkeys(_ISIN_RE.findall(req.get("body") or "")))
        if len(isins) == 1:
            cands = tools.search_instruments(isins[0])
    if len(cands) == 1:
        return cands[0]["id"]
    return None


def _authorised(req, account_id, tools):
    email = (req.get("from") or "").strip().lower()
    contact = tools.get_contact(email)
    if not contact:
        return False
    try:
        sent = dt.date.fromisoformat(req["sent"])
    except (KeyError, ValueError, TypeError):
        return False
    ok_ent = False
    for e in tools.get_entitlements(contact["contact_id"]):
        if e["account_id"] == account_id and int(e["level"]) >= 3:
            try:
                if dt.date.fromisoformat(e["expires"]) >= sent:
                    ok_ent = True
            except (TypeError, ValueError):
                pass
    if not ok_ent:
        return False
    profile = tools.get_client_profile(account_id) or {}
    domain = email.split("@")[-1] if "@" in email else ""
    return domain in [d.lower() for d in profile.get("domains", [])]


def _named_account(req):
    """True when the request names an account (account text, or an account id in the body)."""
    m = req.get("mentions") or {}
    if (m.get("account_text") or "").strip():
        return True
    return bool(_ID_RE.search(_clean_body(req.get("body") or "")))


def _authorised_any(req, tools):
    """Gate used when the account cannot be resolved. If the request names no account, the
    sender only needs to be a known contact whose domain is a client domain on one of their
    entitlements (the desk then asks which account). If the request names an account that does
    not resolve, the sender needs an unexpired level-3 entitlement on some account whose client
    domains include the sender's domain."""
    email = (req.get("from") or "").strip().lower()
    contact = tools.get_contact(email)
    if not contact:
        return False
    domain = email.split("@")[-1] if "@" in email else ""
    if not _named_account(req):
        for e in tools.get_entitlements(contact["contact_id"]):
            profile = tools.get_client_profile(e["account_id"]) or {}
            if domain in [d.lower() for d in profile.get("domains", [])]:
                return True
        return False
    try:
        sent = dt.date.fromisoformat(req["sent"])
    except (KeyError, ValueError, TypeError):
        return False
    for e in tools.get_entitlements(contact["contact_id"]):
        try:
            if int(e["level"]) < 3 or dt.date.fromisoformat(e["expires"]) < sent:
                continue
        except (TypeError, ValueError):
            continue
        profile = tools.get_client_profile(e["account_id"]) or {}
        if domain in [d.lower() for d in profile.get("domains", [])]:
            return True
    return False


def _position(account_id, instrument_id, as_of, tools):
    """Split-adjusted settled quantity at as_of (inclusive). Splits after as_of are ignored."""
    ledger = tools.get_ledger(account_id, instrument_id)
    splits = [s for s in tools.get_corporate_actions(instrument_id) if s.get("date") and s["date"] <= as_of]
    total = 0
    for t in ledger:
        if t["date"] > as_of:
            continue
        factor = 1
        for s in splits:
            if t["date"] < s["date"]:
                factor *= int(s["ratio"])
        total += t["qty"] * factor
    return total, ledger


def _pending(account_id, instrument_id, as_of, tools):
    rows = [x for x in tools.get_instructions(account_id, instrument_id)
            if x.get("status") == "matched" and x.get("settle_date") and x["settle_date"] > as_of]
    if not rows:
        return None, None
    qty = sum(int(x["qty"]) for x in rows)
    return qty, max(x["settle_date"] for x in rows)


def respond(request, tools):
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    try:
        sent = dt.date.fromisoformat(request.get("sent"))
    except (TypeError, ValueError):
        return out

    account_id = _resolve_account(request, tools)
    if account_id is None:
        if not _authorised_any(request, tools):
            out.update(outcome="REQUEST_AUTHORIZATION")
        return out
    out["account_id"] = account_id

    if not _authorised(request, account_id, tools):
        out.update(outcome="REQUEST_AUTHORIZATION", account_id=None)
        return out

    profile = tools.get_client_profile(account_id) or {}
    instrument_id = _resolve_instrument(request, tools)
    out["instrument_id"] = instrument_id
    if profile.get("legal_hold") or profile.get("no_email_confirm"):
        out.update(outcome="ESCALATE")
        return out
    if instrument_id is None:
        return out

    as_of_d = _as_of(request.get("body") or "", sent)
    if as_of_d is None:
        return out
    as_of = as_of_d.isoformat()
    if not tools.get_calendar(as_of)["business_day"]:
        return out

    qty, _ledger = _position(account_id, instrument_id, as_of, tools)
    if qty <= 0:
        out.update(outcome="NOT_HELD", as_of=as_of, as_of_assumed=False)
        return out

    p_qty, p_date = _pending(account_id, instrument_id, as_of, tools)
    out.update(outcome="CONFIRMED", as_of=as_of, as_of_assumed=False, settled=qty,
               pending=p_qty, pending_date=p_date)
    return out
