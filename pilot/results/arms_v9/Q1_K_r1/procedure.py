"""Holding-confirmation desk procedure (revised after feedback review).

Order of checks:
  1. sender's email domain must belong to a registered client account, and the sender must be
     a known contact (else REQUEST_AUTHORIZATION).
  2. account named (text or ID in body):
       - resolves uniquely to X: sender needs an unexpired level-3 entitlement on X and the
         sender domain must be one of X's client domains (else REQUEST_AUTHORIZATION);
       - does not resolve (none or ambiguous): sender needs an unexpired level-3 entitlement on
         some account whose client domains include the sender domain (else AUTHORIZATION),
         then REQUEST_INFO because the account cannot be identified.
     No account named: REQUEST_INFO (domain already checked).
  3. legal hold on X -> ESCALATE. (no_email_confirm does not escalate.)
  4. instrument resolved uniquely (else REQUEST_INFO).
  5. as-of date present and a business day (else REQUEST_INFO).
  6. no ledger records for the pair, or quantity at as-of <= 0 -> NOT_HELD.
  7. otherwise CONFIRMED: split-adjusted settled quantity; pending = matched instructions
     settling after the as-of date, reported only when at least PENDING_MIN_QTY shares.
"""
import datetime as dt
import re

PENDING_MIN_QTY = 1000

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


def _all_client_domains(tools):
    doms = set()
    for a in tools.search_accounts(""):
        prof = tools.get_client_profile(a["id"]) or {}
        doms.update(d.lower() for d in prof.get("domains", []))
    return doms


def _account_mention(req, tools):
    """Return (named, resolved_id). named is True when the request names an account at all."""
    m = req.get("mentions") or {}
    text = (m.get("account_text") or "").strip()
    cands = tools.search_accounts(text) if text else []
    named = bool(text)
    if not cands:
        ids = list(dict.fromkeys(_ID_RE.findall(_clean_body(req.get("body") or ""))))
        if ids:
            named = True
        if len(ids) == 1:
            cands = tools.search_accounts(ids[0])
    if len(cands) == 1:
        return True, cands[0]["id"]
    return named, None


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


def _holds_level3(contact, account_id, sent, tools):
    for e in tools.get_entitlements(contact["contact_id"]):
        if e["account_id"] != account_id or int(e["level"]) < 3:
            continue
        try:
            if dt.date.fromisoformat(e["expires"]) >= sent:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _domain_of_account(account_id, domain, tools):
    prof = tools.get_client_profile(account_id) or {}
    return domain in [d.lower() for d in prof.get("domains", [])]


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
    if qty < PENDING_MIN_QTY:
        return None, None
    return qty, max(x["settle_date"] for x in rows)


def respond(request, tools):
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    try:
        sent = dt.date.fromisoformat(request.get("sent"))
    except (TypeError, ValueError):
        return out

    email = (request.get("from") or "").strip().lower()
    domain = email.split("@")[-1] if "@" in email else ""
    contact = tools.get_contact(email) if email else None

    # 1. sender domain must belong to a client, and the sender must be a known contact
    if not contact or not domain or domain not in _all_client_domains(tools):
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    # 2. account authorisation
    named, account_id = _account_mention(request, tools)
    if account_id is not None:
        if not _holds_level3(contact, account_id, sent, tools) or \
                not _domain_of_account(account_id, domain, tools):
            out.update(outcome="REQUEST_AUTHORIZATION")
            return out
        out["account_id"] = account_id
    elif named:
        entitled = [e["account_id"] for e in tools.get_entitlements(contact["contact_id"])]
        ok = any(_holds_level3(contact, a, sent, tools) and _domain_of_account(a, domain, tools)
                 for a in set(entitled))
        if not ok:
            out.update(outcome="REQUEST_AUTHORIZATION")
        return out  # account named but not identifiable: ask for it
    else:
        return out  # no account named: ask for it

    # 3. legal hold escalates
    profile = tools.get_client_profile(account_id) or {}
    instrument_id = _resolve_instrument(request, tools)
    out["instrument_id"] = instrument_id
    if profile.get("legal_hold"):
        out.update(outcome="ESCALATE")
        return out
    if instrument_id is None:
        return out

    # 5. as-of date must be present and a business day
    as_of_d = _as_of(request.get("body") or "", sent)
    if as_of_d is None:
        return out
    as_of = as_of_d.isoformat()
    if not tools.get_calendar(as_of)["business_day"]:
        return out

    # 6. no records, or no quantity at the as-of date, means not held
    qty, ledger = _position(account_id, instrument_id, as_of, tools)
    if not ledger or qty <= 0:
        out.update(outcome="NOT_HELD", as_of=as_of, as_of_assumed=False)
        return out

    # 7. confirmed
    p_qty, p_date = _pending(account_id, instrument_id, as_of, tools)
    out.update(outcome="CONFIRMED", as_of=as_of, as_of_assumed=False, settled=qty,
               pending=p_qty, pending_date=p_date)
    return out
