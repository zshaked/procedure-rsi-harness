"""Operations desk procedure: confirm a client's holding of a security from an emailed request.

Rules inferred from the archived operator replies (see NOTES.md), in order:
- Account: the mention must resolve to exactly one account; an ambiguous or unresolved name needs
  clarification. With no account named, the sender's single entitlement is used.
- Authorization: the sender needs an unexpired level-3 entitlement to the account, and accounts
  with no_email_confirm always need the client's own authorization.
- Instrument: the mention (or an ISIN or name in the body) must resolve to exactly one instrument.
- Date: the first date in the email; if none, the date of the email is assumed.
- Weekend or market-holiday dates need clarification.
- Legal hold escalates.
- Quantity: ledger across all sub-accounts up to as_of, with splits applied only when effective by
  as_of. Zero or negative is NOT_HELD.
- A client figure that differs from the quantity by 5% or more escalates; otherwise CONFIRMED.
"""
import datetime as _dt
import re as _re

_MON = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun",
                                         "jul", "aug", "sep", "oct", "nov", "dec"])}
_MONRE = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
          r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")


def _mon(s):
    return _MON.get(s[:3].lower())


def _extract_dates(text, sent):
    """Return sorted (position, iso_date) for dates written in the text, relative terms resolved to sent."""
    sd = _dt.date.fromisoformat(sent)
    out = []

    def add(pos, y, m, d):
        try:
            out.append((pos, _dt.date(y, m, d).isoformat()))
        except (ValueError, TypeError):
            pass

    for m in _re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text):
        add(m.start(), int(m[1]), int(m[2]), int(m[3]))
    for m in _re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        add(m.start(), int(m[3]), int(m[1]), int(m[2]))
    for m in _re.finditer(r"\b(\d{1,2})-([A-Za-z]{3})-(\d{4})\b", text):
        add(m.start(), int(m[3]), _mon(m[2]), int(m[1]))
    for m in _re.finditer(r"\b" + _MONRE + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", text, _re.I):
        add(m.start(), int(m[3]), _mon(m[1]), int(m[2]))
    for m in _re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONRE + r"\.?,?\s+(\d{4})\b", text, _re.I):
        add(m.start(), int(m[3]), _mon(m[2]), int(m[1]))
    for m in _re.finditer(r"\b(\d{4})/(\d{1,2})/(\d{1,2})\b", text):
        add(m.start(), int(m[1]), int(m[2]), int(m[3]))
    for m in _re.finditer(r"end of " + _MONRE + r"\.?,?\s+(\d{4})\b", text, _re.I):
        y, mo = int(m[2]), _mon(m[1])
        if mo:
            last = (_dt.date(y + (mo == 12), mo % 12 + 1, 1) - _dt.timedelta(days=1)).isoformat()
            out.append((m.start(), last))
    for m in _re.finditer(r"\b" + _MONRE + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!,?\s*\d{4})(?![:\d])", text, _re.I):
        add(m.start(), sd.year, _mon(m[1]), int(m[2]))
    for m in _re.finditer(r"yesterday", text, _re.I):
        out.append((m.start(), (sd - _dt.timedelta(days=1)).isoformat()))
    for m in _re.finditer(r"\btoday\b", text, _re.I):
        out.append((m.start(), sd.isoformat()))
    me = sd.replace(day=1) - _dt.timedelta(days=1)
    for m in _re.finditer(r"(end of last month|last day of last month|month-end|month end|"
                          r"end of (?:the )?previous month)", text, _re.I):
        out.append((m.start(), me.isoformat()))
    return sorted(out)


def _authorized(tools, sender, account_id, sent):
    ct = tools.get_contact(sender)
    if not ct:
        return False
    return any(e["account_id"] == account_id and e["level"] >= 3 and e["expires"] >= sent
               for e in tools.get_entitlements(ct["contact_id"]))


def _quantity(tools, account_id, instrument_id, as_of):
    acct = tools.get_account(account_id)
    subs = set(acct["sub_accounts"])
    splits = [s for s in tools.get_corporate_actions(instrument_id) if s["date"] <= as_of]
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["sub_account"] not in subs or t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"]:
                q *= s["ratio"]
        total += q
    return total


def _result(outcome, account_id=None, instrument_id=None, as_of=None, assumed=False, settled=None):
    return {"outcome": outcome, "account_id": account_id, "instrument_id": instrument_id,
            "as_of": as_of, "as_of_assumed": assumed, "settled": settled,
            "pending": None, "pending_date": None}


_HDR = _re.compile(r"^\s*(From|Date|Sent|To|Cc|Subject):.*$", _re.M)
_FWD = _re.compile(r"^-+\s*Forwarded message\s*-+\s*$", _re.M)


def _clean(text):
    text = _FWD.sub("", text)
    return _HDR.sub("", text)


def _ngrams(text, maxn=5):
    words = _re.findall(r"[A-Za-z0-9][A-Za-z0-9.&'-]*", text)
    seen = []
    for n in range(1, maxn + 1):
        for i in range(len(words) - n + 1):
            g = " ".join(words[i:i + n])
            if g not in seen:
                seen.append(g)
    return seen


def _find_accounts(tools, text, names=True):
    """Accounts named in the text by id, sub-account id or exact name / short name."""
    found = []
    for tok in _re.findall(r"\b(?:ACC|SA)-\d+\b", text):
        for h in tools.search_accounts(tok):
            if h["id"] not in found:
                found.append(h["id"])
    if not found and names:
        for g in _ngrams(text):
            for h in tools.search_accounts(g):
                if g.lower() in (h["name"].lower(), h["short_name"].lower()) and h["id"] not in found:
                    found.append(h["id"])
    return found


def _find_instruments(tools, text):
    found = []
    for tok in _re.findall(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b", text):
        for h in tools.search_instruments(tok):
            if h["id"] not in found:
                found.append(h["id"])
    if not found:
        for g in _ngrams(text):
            for h in tools.search_instruments(g):
                if g.lower() in (h["ticker"].lower(), (h.get("old_ticker") or "").lower(), h["name"].lower()) \
                        and h["id"] not in found:
                    found.append(h["id"])
    return found


_FIG = _re.compile(r"(?:figure is|we show|records show|our records|we have|on our books|books show|"
                   r"we hold|you show|show)\s*:?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b", _re.I)


def _claimed_figure(text):
    """The quantity the client states, if any (first figure after a claim phrase)."""
    m = _FIG.search(text)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    mult = {"k": 1e3, "m": 1e6, "mm": 1e6}.get((m.group(2) or "").lower(), 1)
    return num * mult


def respond(request, tools):
    sent = request["sent"]
    body = _clean(request.get("body") or "")
    subject = request.get("subject") or ""
    sender = (request.get("from") or "").lower()
    mentions = request.get("mentions") or {}

    # Account: named by the mention; otherwise the sender's own single account.
    at = mentions.get("account_text")
    hits = tools.search_accounts(at) if at else []
    if len(hits) == 1:
        account_id = hits[0]["id"]
    elif len(hits) > 1:
        return _result("REQUEST_INFO")
    else:
        found = _find_accounts(tools, body, names=False)
        if len(found) == 1:
            account_id = found[0]
        elif len(found) > 1 or at:
            return _result("REQUEST_INFO")
        else:
            # "our account" / "the fund": the sender's own account, if there is exactly one.
            ct = tools.get_contact(sender)
            ents = tools.get_entitlements(ct["contact_id"]) if ct else []
            if len(ents) == 1:
                account_id = ents[0]["account_id"]
            elif not ents:
                return _result("REQUEST_AUTHORIZATION")
            else:
                return _result("REQUEST_INFO")

    # Authorization: an unexpired level-3 entitlement is required, and accounts that
    # forbid confirmation by email always need the client's own authorization.
    profile = tools.get_client_profile(account_id) or {}
    if profile.get("no_email_confirm") or not _authorized(tools, sender, account_id, sent):
        return _result("REQUEST_AUTHORIZATION")

    # Instrument: mention, else an ISIN or name found in the body.
    it = mentions.get("instrument_text")
    ihits = tools.search_instruments(it) if it else []
    ids = [h["id"] for h in ihits]
    if len(ids) != 1:
        ids = _find_instruments(tools, body)
    if len(ids) != 1:
        return _result("REQUEST_INFO", account_id=account_id)
    instrument_id = ids[0]

    # Date: first date in the email, otherwise the date of the email.
    dates = _extract_dates(subject + "\n" + body, sent)
    if dates:
        as_of, assumed = dates[0][1], False
    else:
        as_of, assumed = sent, True

    # A figure cannot be given for a weekend or market holiday: the desk asks for a date.
    if not tools.get_calendar(as_of)["business_day"]:
        return _result("REQUEST_INFO", account_id, instrument_id)

    # Accounts on legal hold go to escalation before any figure is given.
    if profile.get("legal_hold"):
        return _result("ESCALATE", account_id, instrument_id)

    qty = _quantity(tools, account_id, instrument_id, as_of)
    if qty <= 0:
        return _result("NOT_HELD", account_id, instrument_id, as_of, assumed)

    # A client figure that differs from the books by 5% or more goes to escalation.
    claimed = _claimed_figure(body)
    if claimed is not None and abs(claimed - qty) / qty >= 0.05:
        return _result("ESCALATE", account_id, instrument_id)
    return _result("CONFIRMED", account_id, instrument_id, as_of, assumed, settled=qty)
