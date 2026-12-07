import datetime as _dt
import re as _re

TOL = 0.05  # client figures within 5% of our settled position are confirmed on our figure

_OUT_KEYS = ["outcome", "account_id", "instrument_id", "as_of", "as_of_assumed",
             "settled", "pending", "pending_date"]


def _blank(outcome):
    return {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}


_MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun",
                                    "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _month(s):
    return _MON.get(s[:3].lower())


def _strip_forwards(text):
    return _re.sub(r"-{3,}\s*Forwarded message\s*-{3,}\s*From:\s*\S+\s*Date:\s*\S+", " ", text)


def _find_dates(text, sent, prev_bd):
    """(iso, span) for explicit and relative dates in the body, in order of appearance."""
    sent_d = _dt.date.fromisoformat(sent)
    t = _strip_forwards(text or "")
    found = []
    taken = []
    pats = [
        (r"\b(\d{4})-(\d{2})-(\d{2})\b", lambda m: _dt.date(int(m[1]), int(m[2]), int(m[3]))),
        (r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", lambda m: _dt.date(int(m[3]), int(m[1]), int(m[2]))),
        (r"\b(\d{1,2})-([A-Za-z]{3})-(\d{4})\b", lambda m: _dt.date(int(m[3]), _month(m[2]), int(m[1]))),
        (r"\b(\d{1,2})(?:st|nd|rd|th)? ([A-Za-z]{3,9})\.? (\d{4})\b",
         lambda m: _dt.date(int(m[3]), _month(m[2]), int(m[1]))),
        (r"\b([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b",
         lambda m: _dt.date(int(m[3]), _month(m[1]), int(m[2]))),
    ]
    for p, f in pats:
        for m in _re.finditer(p, t):
            if any(a <= m.start() < b for a, b in taken):
                continue
            try:
                d = f(m)
            except Exception:
                continue
            if d is None:
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), d.isoformat()))
    yearless = [
        (r"\b(\d{1,2})(?:st|nd|rd|th)? ([A-Za-z]{3,9})\b(?![,.]?\s*\d)",
         lambda m: (int(m[1]), _month(m[2]))),
        (r"\b([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?\b(?![,.]?\s*\d)",
         lambda m: (int(m[2]), _month(m[1]))),
    ]
    for p, f in yearless:
        for m in _re.finditer(p, t):
            if any(a <= m.start() < b for a, b in taken):
                continue
            try:
                day, mon = f(m)
                if not mon:
                    continue
                d = _dt.date(sent_d.year, mon, day)
                if d > sent_d:
                    d = _dt.date(sent_d.year - 1, mon, day)
            except Exception:
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), d.isoformat()))
    first_last_month = sent_d.replace(day=1) - _dt.timedelta(days=1)
    rel = [(r"\byesterday\b", sent_d - _dt.timedelta(days=1)),
           (r"\b(?:the )?(?:end of|last day of) last month\b", first_last_month),
           (r"\bmonth[- ]end\b", first_last_month),
           (r"\b(?:previous|prior|last) business day\b", _dt.date.fromisoformat(prev_bd)),
           (r"\btoday\b", sent_d)]
    for p, d in rel:
        for m in _re.finditer(p, t, _re.I):
            if any(a <= m.start() < b for a, b in taken):
                continue
            found.append((m.start(), d.isoformat()))
    found.sort()
    return [iso for _, iso in found]


def _claimed_qty(text):
    m = _re.search(r"(?:show|have|figure is|figure of|books|records show|our figure is|we show|we have)"
                   r"\s+(?:a total of\s+)?(-?\d[\d,]*(?:\.\d+)?)([kK]|mm|M)?(?![\w])", text or "", _re.I)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    suf = (m.group(2) or "").lower()
    if suf == "k":
        v *= 1000
    elif suf in ("mm", "m"):
        v *= 1_000_000
    return v


def _is_business_day(iso, holidays):
    d = _dt.date.fromisoformat(iso)
    return d.weekday() < 5 and iso not in holidays


def _split_adjusted(tools, acc, ins, as_of):
    splits = tools.get_corporate_actions(ins)
    total = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"] <= as_of:
                q = q * s["ratio"]
        total += q
    return total


def _pending(tools, acc, ins, as_of):
    m = [x for x in tools.get_instructions(acc, ins)
         if x.get("status") == "matched" and x.get("settle_date") and x["settle_date"] > as_of]
    if not m:
        return None, None
    return sum(x["qty"] for x in m), max(x["settle_date"] for x in m)


def _respond(request, tools):
    sent = request["sent"]
    body = request.get("body") or ""
    men = request.get("mentions") or {}
    out = _blank("REQUEST_INFO")

    # --- identify the account and instrument
    acc_hits = tools.search_accounts(men["account_text"]) if men.get("account_text") else []
    ins_hits = tools.search_instruments(men["instrument_text"]) if men.get("instrument_text") else []

    # --- authorisation: sender must hold a current level-3 entitlement and a client domain
    if len(acc_hits) == 1:
        acc = acc_hits[0]["id"]
        contact = tools.get_contact(request["from"])
        profile = tools.get_client_profile(acc) or {}
        dom = request["from"].split("@")[-1].lower()
        ents = tools.get_entitlements(contact["contact_id"]) if contact else []
        ent = [e for e in ents if e["account_id"] == acc]
        authorised = (bool(ent) and ent[0]["level"] >= 3 and ent[0]["expires"] >= sent
                      and dom in [d.lower() for d in profile.get("domains", [])])
        if not authorised:
            return _blank("REQUEST_AUTHORIZATION")
    else:
        return out
    if len(ins_hits) != 1:
        return out
    ins = ins_hits[0]["id"]

    # --- date
    dates = _find_dates(body, sent, tools.get_calendar(sent)["previous_business_day"])
    if not dates:
        return out
    as_of = dates[0]
    if as_of > sent:
        return out
    if not tools.get_calendar(as_of)["business_day"]:
        return out
    out["account_id"], out["instrument_id"], out["as_of"] = acc, ins, as_of

    # --- legal hold goes to escalation once the date itself is usable
    if profile.get("legal_hold"):
        out["outcome"] = "ESCALATE"
        return out

    # --- figure
    settled = _split_adjusted(tools, acc, ins, as_of)
    if settled <= 0:
        out["outcome"] = "NOT_HELD"
        return out
    # large positions and any figure the client quotes that differs from ours go to escalation
    claim = _claimed_qty(body)
    if settled >= 1_000_000 or (claim is not None and abs(claim - settled) > TOL * settled):
        out["outcome"] = "ESCALATE"
        return out
    out["outcome"] = "CONFIRMED"
    out["settled"] = settled
    pend, pend_date = _pending(tools, acc, ins, as_of)
    out["pending"], out["pending_date"] = pend, pend_date
    return out


def respond(request, tools):
    """Deterministic entry point; any unexpected input falls back to a request for information."""
    try:
        return _respond(request, tools)
    except Exception:
        return _blank("REQUEST_INFO")
