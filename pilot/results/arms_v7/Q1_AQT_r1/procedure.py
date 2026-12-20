"""Operations desk procedure (induced). Standard library only; state read via `tools` only."""
import re
import datetime as dt

MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                       'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
TOL = 0.05  # requester figure may differ from desk figure by up to this fraction


def _blank(outcome, **kw):
    r = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
         "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    r.update(kw)
    return r


def _body(text):
    # forwarded-message header lines carry the forwarder's date, not the requested date
    return re.sub(r'^(From|Date|To|Subject):.*$', '', text or '', flags=re.M)


def _parse_date(body, sent):
    """Return (iso, kind) for the first date the requester asks about, or (None, None)."""
    b = _body(body)
    cands = []
    for m in re.finditer(r'\b(20\d\d)-(\d{1,2})-(\d{1,2})\b', b):
        cands.append((m.start(), (int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(20\d\d)\b', b):
        cands.append((m.start(), (int(m[3]), int(m[1]), int(m[2]))))
    for m in re.finditer(r'\b(\d{1,2})[-\s]([A-Za-z]{3,9})[-\s,]+(20\d\d)\b', b):
        if m[2][:3].lower() in MON:
            cands.append((m.start(), (int(m[3]), MON[m[2][:3].lower()], int(m[1]))))
    for m in re.finditer(r'\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b', b):
        if m[1][:3].lower() in MON:
            cands.append((m.start(), (int(m[3]), MON[m[1][:3].lower()], int(m[2]))))
    if cands:
        cands.sort()
        y, mo, d = cands[0][1]
        try:
            return dt.date(y, mo, d).isoformat(), "explicit"
        except ValueError:
            return None, None
    s = dt.date.fromisoformat(sent)
    t = b.lower()
    if re.search(r'\btoday\b', t) and "yesterday" not in t:
        return sent, "relative"
    if "yesterday" in t:
        return (s - dt.timedelta(days=1)).isoformat(), "relative"
    if re.search(r'(end of last month|last day of last month)', t):
        return (s.replace(day=1) - dt.timedelta(days=1)).isoformat(), "monthend"
    if re.search(r'month[- ]end', t):
        return (s.replace(day=1) - dt.timedelta(days=1)).isoformat(), "monthend"
    return None, None


def _respond(request, tools):
    sender = (request.get("from") or "").strip()
    sent = request["sent"]
    m = request.get("mentions") or {}
    contact = tools.get_contact(sender)
    if contact is None:
        return _blank("REQUEST_AUTHORIZATION")

    sender_dom = sender.split("@")[-1].lower()
    acc_hits = tools.search_accounts(m["account_text"]) if m.get("account_text") else []
    if not acc_hits:
        return _blank("REQUEST_INFO")
    if len(acc_hits) > 1:
        # ambiguous account name: the desk asks which account is meant
        return _blank("REQUEST_INFO")
    acc_id = acc_hits[0]["id"]

    ins_hits = tools.search_instruments(m["instrument_text"]) if m.get("instrument_text") else []
    ins_id = ins_hits[0]["id"] if len(ins_hits) == 1 else None

    # authorisation: live level-3 entitlement to this account, and sender on the client's domains
    ent = [e for e in tools.get_entitlements(contact["contact_id"]) if e["account_id"] == acc_id]
    profile = tools.get_client_profile(acc_id) or {"domains": []}
    live3 = any(e["level"] == 3 and e["expires"] >= sent for e in ent)
    if not live3 or sender_dom not in [d.lower() for d in profile.get("domains", [])]:
        return _blank("REQUEST_AUTHORIZATION", account_id=acc_id, instrument_id=ins_id)

    if ins_id is None:
        return _blank("REQUEST_INFO", account_id=acc_id)

    base = dict(account_id=acc_id, instrument_id=ins_id)
    as_of, kind = _parse_date(request.get("body"), sent)
    if as_of is None or as_of > sent or not tools.get_calendar(as_of)["business_day"]:
        return _blank("REQUEST_INFO", **base)

    settled = 0
    split = tools.get_corporate_actions(ins_id)
    for t in tools.get_ledger(acc_id, ins_id):
        if t["date"] <= as_of:
            q = t["qty"]
            if split and as_of >= split[0]["date"] and t["date"] < split[0]["date"]:
                q = q * split[0]["ratio"]
            settled += q

    if profile.get("legal_hold"):
        # accounts under legal hold are never confirmed by the desk; they go to escalation
        return _blank("ESCALATE", **base)

    if settled <= 0:
        return _blank("NOT_HELD", as_of=as_of, as_of_assumed=False, **base)

    pend_rows = [x for x in tools.get_instructions(acc_id, ins_id)
                 if x["status"] == "matched" and x["settle_date"] > as_of]
    pending = sum(x["qty"] for x in pend_rows) or None
    pending_date = max((x["settle_date"] for x in pend_rows), default=None) if pending else None

    fig = _figure(request.get("body"))
    if fig is not None and abs(fig - settled) > TOL * max(abs(settled), 1):
        return _blank("ESCALATE", **base)

    return _blank("CONFIRMED", as_of=as_of, as_of_assumed=False, settled=settled,
                  pending=pending, pending_date=pending_date, **base)


def respond(request, tools):
    """Entry point. Account and instrument are reported only where the desk fills them."""
    try:
        out = _respond(request, tools)
    except Exception:  # malformed input: ask the requester rather than guess
        return _blank("REQUEST_INFO")
    if out["outcome"] in ("REQUEST_INFO", "REQUEST_AUTHORIZATION"):
        out["account_id"] = None
        out["instrument_id"] = None
    return out


_FIG = re.compile(r'(?:We show|our figure is|records show|We have|we hold)\s*([\d,]*\.?\d+)\s*(k|mm|m)?\b', re.I)


def _figure(body):
    m = _FIG.search(body or "")
    if not m:
        return None
    try:
        v = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = (m.group(2) or "").lower()
    if unit == "k":
        v *= 1000
    elif unit in ("mm", "m"):
        v *= 1000000
    return v
