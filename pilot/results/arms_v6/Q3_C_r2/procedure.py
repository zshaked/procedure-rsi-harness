"""Operations desk procedure (policy-first arm, v2)."""
import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
SIZE_LIMIT = 1_000_000          # desk escalates positions above this quantity before confirming
PENDING_WINDOW_DAYS = 75        # matched settlements shown as pending settling within this many days of the request
QUOTE_RE = re.compile(
    r"(?:figure is|we have|we show|on our books|our records show)[^0-9]{0,20}([\d][\d,\.]*\s*(?:k|mm|m)?)",
    re.I)


def _d(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def parse_date(text, sent):
    """ISO date named in the text, resolved against the sent date; None if no date is named."""
    s = (text or "").lower()
    ref = dt.date.fromisoformat(sent)
    if re.search(r"\byesterday\b", s):
        return (ref - dt.timedelta(days=1)).isoformat()
    if re.search(r"\btoday\b", s):
        return ref.isoformat()
    if re.search(r"(end|last day) of (the )?last month", s):
        return (ref.replace(day=1) - dt.timedelta(days=1)).isoformat()
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
    if m:
        d = _d(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if d:
            return d.isoformat()
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        d = _d(y, b, a) if a > 12 else (_d(y, a, b) or _d(y, b, a))
        if d:
            return d.isoformat()
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s-]+([a-z]{3})[a-z]*[\s,-]+(\d{4})\b", s)
    if m and m.group(2) in MONTHS:
        d = _d(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
        if d:
            return d.isoformat()
    m = re.search(r"\b([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", s)
    if m and m.group(1) in MONTHS:
        d = _d(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))
        if d:
            return d.isoformat()
    return None


def parse_qty(text):
    m = re.search(r"\b(\d[\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b", text or "", re.I)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    mult = {"k": 1e3, "mm": 1e6, "m": 1e6}.get((m.group(2) or "").lower(), 1)
    return int(round(num * mult))


def _body_without_headers(body):
    return "\n".join(
        ln for ln in body.splitlines()
        if not re.match(r"\s*(from|date|sent|to|subject|cc):", ln, re.I)
        and "forwarded message" not in ln.lower())


def _resolve_account(req, tools, sent):
    """Account id or None. Ambiguous or unknown names give None."""
    text = (req.get("mentions") or {}).get("account_text")
    if text:
        hits = tools.search_accounts(text)
        return hits[0]["id"] if len(hits) == 1 else None
    # no account named: only an unambiguous single live entitlement identifies it
    contact = tools.get_contact(req["from"])
    ents = tools.get_entitlements(contact["contact_id"]) if contact else []
    live = [e for e in ents if e["expires"] >= sent]
    return live[0]["account_id"] if len(live) == 1 else None


def _resolve_instrument(req, tools):
    text = (req.get("mentions") or {}).get("instrument_text")
    if text:
        hits = tools.search_instruments(text)
        if len(hits) == 1:
            return hits[0]["id"]
    return None


def _result(outcome, acc=None, ins=None, as_of=None, assumed=False, settled=None,
            pending=None, pending_date=None):
    return {"outcome": outcome,
            "account_id": acc, "instrument_id": ins,
            "as_of": as_of, "as_of_assumed": bool(assumed),
            "settled": settled, "pending": pending, "pending_date": pending_date}


def respond(request, tools):
    sent = request["sent"]
    body = request.get("body") or ""

    acc = _resolve_account(request, tools, sent)
    if acc is None:
        return _result("REQUEST_INFO")

    contact = tools.get_contact(request["from"])
    ents = tools.get_entitlements(contact["contact_id"]) if contact else []
    authorized = any(e["level"] == 3 and e["account_id"] == acc and e["expires"] >= sent
                     for e in ents)
    if not authorized:
        return _result("REQUEST_AUTHORIZATION")

    ins = _resolve_instrument(request, tools)
    if ins is None:
        return _result("REQUEST_INFO")

    profile = tools.get_client_profile(acc) or {}
    if profile.get("legal_hold"):
        # untested inference: accounts under legal hold are escalated, not confirmed
        return _result("ESCALATE", acc, ins)
    if profile.get("no_email_confirm"):
        return _result("REQUEST_AUTHORIZATION")

    as_of = parse_date(_body_without_headers(body), sent)
    assumed = as_of is None
    if assumed:
        as_of = sent
    if not tools.get_calendar(as_of)["business_day"]:
        # the desk gives no figure for a non-business date; it asks which date is wanted
        return _result("REQUEST_INFO")

    # settled quantity: all sub-accounts, entries up to as_of; splits effective on or before
    # as_of scale the entries recorded before them
    splits = tools.get_corporate_actions(ins)
    settled = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for sp in splits:
            if sp["date"] <= as_of and t["date"] < sp["date"]:
                q *= sp["ratio"]
        settled += q
    settled = int(round(settled))

    limit = (dt.date.fromisoformat(sent) + dt.timedelta(days=PENDING_WINDOW_DAYS)).isoformat()
    pend = [x for x in tools.get_instructions(acc, ins)
            if x["status"] == "matched" and as_of < x["settle_date"] <= limit]
    pend_qty = sum(x["qty"] for x in pend)

    fm = QUOTE_RE.search(body)
    quoted = parse_qty(fm.group(1)) if fm else None
    if quoted is not None and quoted not in (settled, settled + pend_qty):
        return _result("ESCALATE", acc, ins)
    if settled > SIZE_LIMIT:
        return _result("ESCALATE", acc, ins)

    if settled == 0:
        return _result("NOT_HELD", acc, ins, as_of, assumed)

    pending = pending_date = None
    if pend:
        nxt = min(pend, key=lambda x: x["settle_date"])
        pending, pending_date = nxt["qty"], nxt["settle_date"]
    return _result("CONFIRMED", acc, ins, as_of, assumed, settled, pending, pending_date)
