"""Operations desk procedure: confirm a client's holding of a security.

Rules inferred from histories (see NOTES.md):
  1. Resolve the account and instrument from the mention text (unique match or REQUEST_INFO).
  1b. A sub-account the client names (SA-...) that holds no lines in the instrument -> REQUEST_INFO
     (position cannot be located), checked before authorization.
  2. Authorization: sender must be a known contact, with an unexpired level>=2 entitlement on the
     account, and the sender's email domain must be one of the client's profile domains. Otherwise
     REQUEST_AUTHORIZATION.
  3. Legal hold or no-email-confirm flags on the client profile go to ESCALATE.
  4. As-of date from the body (first date mentioned, forwarded headers ignored); relative phrases
     resolved against the sent date; non-business days roll back to the previous business day.
     No date given: sent date (rolled back if non-business), as_of_assumed=True.
  5. Settled quantity = sum of ledger lines dated on/before as_of across all sub-accounts, with
     pre-split lines multiplied by the ratio of every split dated on/before as_of.
  6. Pending = matched instructions settling after as_of.
  7. Client figure present and different from settled -> ESCALATE, unless it is the same holding
     on another split basis (figure x split ratio = settled, or settled x ratio = figure), in which
     case the desk confirms the split-adjusted settled figure. Zero settled -> NOT_HELD.
     Otherwise CONFIRMED.
"""
import datetime as _dt
import re as _re

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_FULL = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "sept": 9,
}
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4,
             "saturday": 5, "sunday": 6}
_HEADER_RE = _re.compile(r"^\s*(from|date|to|subject|sent|cc)\s*:", _re.I)


def _month_num(word):
    w = word.lower().rstrip(".")
    if w in _MONTH_FULL:
        return _MONTH_FULL[w]
    if len(w) >= 3 and w[:3] in _MONTHS and _MONTH_FULL.get(w, _MONTHS.get(w[:3])) is not None:
        # accept full names or 3-letter abbreviations only
        full = [k for k in _MONTH_FULL if k.startswith(w[:3]) and k.startswith(w)]
        if w == w[:3] or full:
            return _MONTHS[w[:3]]
    return None


def _valid(y, m, d):
    try:
        return _dt.date(y, m, d)
    except ValueError:
        return None


def _clean_body(body):
    """Drop forwarded-message headers and other header-like lines so their dates are ignored."""
    keep = []
    for line in (body or "").splitlines():
        if _HEADER_RE.match(line):
            continue
        if line.strip().startswith("---") or "forwarded message" in line.lower():
            continue
        keep.append(line)
    return "\n".join(keep)


_DATE_PATTERNS = [
    # ISO 2026-01-28
    ("iso", _re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")),
    # US numeric 1/7/2026 or 12/17/2025
    ("us", _re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")),
    # 27-Jan-2026, 28 Jan 2026, Wed 28 January 2026, 5 January 2026
    ("dmy", _re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[-\s]+([A-Za-z]{3,9})\.?[-\s,]+(\d{4})\b")),
    # January 8, 2026 / Jan 8 2026
    ("mdy", _re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")),
]
_REL_PATTERNS = [
    ("yesterday", _re.compile(r"\byesterday\b", _re.I)),
    ("today", _re.compile(r"\btoday\b", _re.I)),
    ("eom_last", _re.compile(
        r"\b(?:the )?(?:end of (?:the )?last month|last day of (?:the )?last month|last month[\s-]*end"
        r"|end of (?:the )?month|last day of (?:the )?month|month[\s-]*end)\b", _re.I)),
    ("last_weekday", _re.compile(r"\blast (monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", _re.I)),
]


def _find_dates(text, sent):
    """Return list of (position, date, kind) in text order."""
    found = []
    span_spans = []
    for kind, pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            d = None
            try:
                if kind == "iso":
                    d = _valid(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                elif kind == "us":
                    d = _valid(int(m.group(3)), int(m.group(1)), int(m.group(2)))
                elif kind == "dmy":
                    mo = _month_num(m.group(2))
                    d = _valid(int(m.group(3)), mo, int(m.group(1))) if mo else None
                elif kind == "mdy":
                    mo = _month_num(m.group(1))
                    d = _valid(int(m.group(3)), mo, int(m.group(2))) if mo else None
            except (TypeError, ValueError):
                d = None
            if d:
                found.append((m.start(), d, "explicit"))
                span_spans.append(m.span())
    for kind, pat in _REL_PATTERNS:
        for m in pat.finditer(text):
            if kind == "yesterday":
                d = sent - _dt.timedelta(days=1)
            elif kind == "today":
                d = sent
            elif kind == "eom_last":
                d = sent.replace(day=1) - _dt.timedelta(days=1)
            else:
                target = _WEEKDAYS[m.group(1).lower()]
                d = sent - _dt.timedelta(days=1)
                while d.weekday() != target:
                    d -= _dt.timedelta(days=1)
            found.append((m.start(), d, "relative"))
    found.sort(key=lambda x: x[0])
    return found


def _business_day(tools, d):
    cal = tools.get_calendar(d.isoformat())
    if cal["business_day"]:
        return d
    return _dt.date.fromisoformat(cal["previous_business_day"])


def _parse_quantity(tok, suffix):
    v = float(tok.replace(",", ""))
    s = (suffix or "").lower()
    if s in ("k", "thousand"):
        v *= 1000
    elif s in ("m", "mm", "million"):
        v *= 1_000_000
    return int(round(v))


_NUM_RE = _re.compile(
    r"(?<![A-Za-z0-9\-.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(mm|million|thousand|k|m)?(?![A-Za-z0-9\-])",
    _re.I)
_CTX_BEFORE = _re.compile(r"(show|shows|figure|figures|have|records?|books?|holds?|holding|position|of|is|at|=|:)\s*$", _re.I)
_CTX_AFTER = _re.compile(r"^\s*(units?|shares?|qty|quantity|nominal|pieces|securities|lots?|\b)", _re.I)


def _client_figure(text, date_spans):
    """Quantity the client quotes, ignoring numbers inside date phrases and identifiers."""
    masked = list(text)
    for a, b in date_spans:
        for i in range(a, b):
            masked[i] = " "
    masked = "".join(masked)
    cands = []
    for m in _NUM_RE.finditer(masked):
        tok = m.group(1) + (m.group(2) or "")
        try:
            q = _parse_quantity(tok, m.group(3))
        except ValueError:
            continue
        before = masked[max(0, m.start() - 25):m.start()]
        after = masked[m.end():m.end() + 12]
        strong = bool(_CTX_BEFORE.search(before)) or bool(_re.match(r"^\s*(units?|shares?)\b", after, _re.I))
        cands.append((strong, q))
    if not cands:
        return None
    strong = [q for s, q in cands if s]
    if len(strong) == 1:
        return strong[0]
    if not strong and len(cands) == 1:
        return cands[0][1]
    return None


def _date_spans(text):
    spans = []
    for _, pat in _DATE_PATTERNS:
        spans += [m.span() for m in pat.finditer(text)]
    for _, pat in _REL_PATTERNS:
        spans += [m.span() for m in pat.finditer(text)]
    return spans


def _resolve_account(tools, mention, body):
    cands = []
    if mention:
        cands = tools.search_accounts(mention)
    if not cands:
        ids = set(_re.findall(r"\b(ACC-\d{3,})\b", body)) | set(_re.findall(r"\b(SA-\d{3,})\b", body))
        if len(ids) == 1:
            cands = tools.search_accounts(next(iter(ids)))
    if len(cands) == 1:
        return cands[0]["id"]
    return None


def _resolve_instrument(tools, mention, body):
    cands = []
    if mention:
        cands = tools.search_instruments(mention)
    if not cands:
        isins = set(_re.findall(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b", body))
        if len(isins) == 1:
            cands = tools.search_instruments(next(iter(isins)))
    if len(cands) > 1 and mention:
        exact = [c for c in cands if c["ticker"].lower() == mention.strip().lower()
                 or c["id"].lower() == mention.strip().lower()]
        if len(exact) == 1:
            cands = exact
    if len(cands) == 1:
        return cands[0]["id"]
    return None


def _named_subaccount_lacks_position(tools, mention, body, account_id, instrument_id):
    """True when the sub-account the client names (SA-...) holds no lines in the instrument.

    The desk locates the position in the sub-account the client names; if that sub-account has
    never held the security, the position cannot be located and the desk asks for clarification
    (the account may still hold it in another sub-account).
    """
    sas = set(_re.findall(r"\bSA-\d{3,}\b", (mention or "").upper()))
    if not sas:
        sas = set(_re.findall(r"\bSA-\d{3,}\b", (body or "").upper()))
    acc = tools.get_account(account_id) or {}
    named = [s for s in sas if s in set(acc.get("sub_accounts", []))]
    if not named:
        return False
    held = {t["sub_account"] for t in tools.get_ledger(account_id, instrument_id)}
    return any(s not in held for s in named)


def _authorized(tools, sender, account_id, sent):
    contact = tools.get_contact(sender)
    if not contact:
        return False
    ok = False
    for e in tools.get_entitlements(contact["contact_id"]):
        if e["account_id"] == account_id and e["level"] >= 2 and e["expires"] >= sent.isoformat():
            ok = True
            break
    if not ok:
        return False
    profile = tools.get_client_profile(account_id)
    if not profile:
        return False
    domain = sender.rsplit("@", 1)[-1].strip().lower()
    return domain in [d.lower() for d in profile.get("domains", [])]


def _settled(tools, account_id, instrument_id, as_of):
    splits = tools.get_corporate_actions(instrument_id)
    total = 0.0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] > as_of:
            continue
        q = float(t["qty"])
        for s in splits:
            if s["date"] <= as_of and t["date"] < s["date"]:
                q *= s["ratio"]
        total += q
    return int(round(total))


def _same_quantity_on_split_basis(tools, instrument_id, figure, settled, as_of):
    """True when the client's figure is the same holding quoted on a different split basis.

    The desk reports settled quantity on the post-split basis as at the as_of date. A client who
    quotes the pre-split share count (settled / ratio) or a post-split count (settled * ratio) has
    the same position, so the figure is not a mismatch. Only exact integer multiples count.
    """
    if figure is None or settled is None:
        return False
    ratios = []
    for s in tools.get_corporate_actions(instrument_id):
        try:
            r = float(s["ratio"])
        except (TypeError, ValueError, KeyError):
            continue
        if r and r != 1:
            ratios.append(r)
    if not ratios:
        return False
    total = 1.0
    for r in ratios:
        total *= r
    for f in ratios + [total]:
        if abs(figure * f - settled) < 1e-6 or abs(settled * f - figure) < 1e-6:
            return True
    return False


def _pending(tools, account_id, instrument_id, as_of):
    rows = [x for x in tools.get_instructions(account_id, instrument_id)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    if not rows:
        return None, None
    return sum(int(x["qty"]) for x in rows), min(x["settle_date"] for x in rows)


def _blank(outcome):
    return {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}


def respond(request: dict, tools) -> dict:
    try:
        return _respond(request, tools)
    except Exception:
        return _blank("REQUEST_INFO")


def _respond(request, tools):
    sender = (request.get("from") or "").strip()
    sent = _dt.date.fromisoformat(request["sent"])
    raw_body = request.get("body") or ""
    body = _clean_body(raw_body)
    mentions = request.get("mentions") or {}

    account_id = _resolve_account(tools, mentions.get("account_text"), body)
    instrument_id = _resolve_instrument(tools, mentions.get("instrument_text"), body)
    if account_id is None or instrument_id is None:
        return _blank("REQUEST_INFO")

    if _named_subaccount_lacks_position(tools, mentions.get("account_text"), body,
                                        account_id, instrument_id):
        return _blank("REQUEST_INFO")

    out = _blank("CONFIRMED")
    out["account_id"], out["instrument_id"] = account_id, instrument_id

    if not _authorized(tools, sender, account_id, sent):
        return _blank("REQUEST_AUTHORIZATION")

    profile = tools.get_client_profile(account_id) or {}
    if profile.get("legal_hold") or profile.get("no_email_confirm"):
        out = _blank("ESCALATE")
        out["account_id"], out["instrument_id"] = account_id, instrument_id
        return out

    dates = _find_dates(body, sent)
    if dates:
        raw_date = dates[0][1]
        assumed = False
    else:
        raw_date = sent
        assumed = True
    as_of_d = _business_day(tools, raw_date)
    as_of = as_of_d.isoformat()

    figure = _client_figure(body, _date_spans(body))
    settled = _settled(tools, account_id, instrument_id, as_of)
    pending, pending_date = _pending(tools, account_id, instrument_id, as_of)

    if (figure is not None and figure != settled
            and not _same_quantity_on_split_basis(tools, instrument_id, figure, settled, as_of)):
        out = _blank("ESCALATE")
        out["account_id"], out["instrument_id"] = account_id, instrument_id
        return out

    if settled == 0 and (figure is None or figure == 0):
        out = _blank("NOT_HELD")
        out.update({"account_id": account_id, "instrument_id": instrument_id,
                    "as_of": as_of, "as_of_assumed": assumed})
        return out

    if settled < 0:
        out = _blank("ESCALATE")
        out["account_id"], out["instrument_id"] = account_id, instrument_id
        return out

    out.update({"account_id": account_id, "instrument_id": instrument_id, "as_of": as_of,
                "as_of_assumed": assumed, "settled": settled,
                "pending": pending, "pending_date": pending_date})
    return out
