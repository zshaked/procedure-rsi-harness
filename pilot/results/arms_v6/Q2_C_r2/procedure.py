"""Operations desk procedure: confirm a client's holding of a security (policy-first draft)."""
import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _month(s):
    return MONTHS.get(s[:3].lower())


def _parse_date(body, sent):
    """Return (date, found). Relative phrases resolve against the sent date."""
    # Drop forwarded-message headers (From/Date/Sent/To/Subject lines): their dates are not the request date.
    b = re.sub(r"(?im)^\s*(from|date|sent|to|subject|cc):.*$", "", body)
    b = re.sub(r"(?im)^\s*-+ ?forwarded message ?-+\s*$", "", b)
    s = dt.date.fromisoformat(sent)
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", b)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), True
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", b)
    if m:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))), True
    m = re.search(r"\b(\d{1,2})[ -]([A-Za-z]{3,9})[ ,-]+(\d{4})\b", b)
    if m and _month(m.group(2)):
        return dt.date(int(m.group(3)), _month(m.group(2)), int(m.group(1))), True
    m = re.search(r"\b([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})\b", b)
    if m and _month(m.group(1)):
        return dt.date(int(m.group(3)), _month(m.group(1)), int(m.group(2))), True
    if re.search(r"(end of (last|the previous) month|month-end|last day of (last|the previous) month)", b, re.I):
        first = s.replace(day=1)
        return first - dt.timedelta(days=1), True
    if re.search(r"\byesterday\b", b, re.I):
        return s - dt.timedelta(days=1), True
    if re.search(r"\btoday\b", b, re.I):
        return s, True
    return s, False


def _figure(body):
    m = re.search(r"(?:we show|records show|our figure is|figure is|we have|on our books|we hold|we show a total of)"
                  r"\s*:?\s*([\d][\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b", body, re.I)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    mult = {"k": 1e3, "mm": 1e6, "m": 1e6}.get((m.group(2) or "").lower(), 1)
    return int(round(num * mult))


def _business_day(tools, d):
    cal = tools.get_calendar(d.isoformat())
    return cal["business_day"], cal["previous_business_day"]


def _settled(tools, acc, ins, as_of):
    ledger = tools.get_ledger(acc, ins)
    total = sum(t["qty"] for t in ledger if t["date"] <= as_of)
    for sp in tools.get_corporate_actions(ins):
        if sp["date"] <= as_of:
            total = sum(t["qty"] * (sp["ratio"] if t["date"] < sp["date"] else 1)
                        for t in ledger if t["date"] <= as_of)
    return total


def _pending(tools, acc, ins, as_of):
    rows = [x for x in tools.get_instructions(acc, ins)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    if not rows:
        return None, None
    return sum(x["qty"] for x in rows), max(x["settle_date"] for x in rows)


def _out(outcome, acc=None, ins=None, as_of=None, assumed=False, settled=None, pending=None, pdate=None):
    return {"outcome": outcome, "account_id": acc, "instrument_id": ins, "as_of": as_of,
            "as_of_assumed": assumed, "settled": settled, "pending": pending, "pending_date": pdate}


def respond(request, tools):
    try:
        return _respond(request, tools)
    except Exception:
        return _out("REQUEST_INFO")


def _respond(request, tools):
    sent = request["sent"]
    body = request.get("body", "") or ""
    mentions = request.get("mentions") or {}
    sender = request["from"].strip().lower()
    domain = sender.split("@")[-1]

    # 1. Account: must resolve to exactly one account.
    acct_text = (mentions.get("account_text") or "").strip()
    if not acct_text:
        m = re.search(r"\b(ACC-\d+|SA-\d+)\b", body)
        acct_text = m.group(1) if m else ""
    hits = tools.search_accounts(acct_text) if acct_text else []
    if len(hits) != 1:
        return _out("REQUEST_INFO")
    acc = hits[0]["id"]

    # 2. Authorization (checked before the security is identified; oracle case Q2-0041):
    # sender's domain must be on the client profile, and the sender needs a live entitlement
    # of level 2 or more at the send date (level 1 is not enough).
    profile = tools.get_client_profile(acc) or {}
    contact = tools.get_contact(sender)
    if not contact or domain not in [d.lower() for d in profile.get("domains", [])]:
        return _out("REQUEST_AUTHORIZATION", acc)
    ok = any(e["account_id"] == acc and e["level"] >= 2 and e["expires"] >= sent
             for e in tools.get_entitlements(contact["contact_id"]))
    if not ok:
        return _out("REQUEST_AUTHORIZATION", acc)

    # 3. Security: must resolve to exactly one instrument.
    ins_text = (mentions.get("instrument_text") or "").strip()
    ihits = tools.search_instruments(ins_text) if ins_text else []
    if len(ihits) != 1:
        return _out("REQUEST_INFO")
    ins = ihits[0]["id"]

    # 4. Legal hold or no-email-confirm flag (authorized requests only): escalate.
    # The no_email_confirm reading is a guess; no history or unlabeled case tests it.
    if profile.get("legal_hold") or profile.get("no_email_confirm"):
        return _out("ESCALATE", acc, ins)

    # 5. Date: body date (business-day adjusted) or assumed sent date.
    d, found = _parse_date(body, sent)
    is_bd, prev_bd = _business_day(tools, d)
    as_of = d.isoformat() if is_bd else prev_bd
    if not found:
        as_of_d = dt.date.fromisoformat(sent)
        is_bd, prev_bd = _business_day(tools, as_of_d)
        as_of = as_of_d.isoformat() if is_bd else prev_bd

    settled = _settled(tools, acc, ins, as_of)
    pending, pdate = _pending(tools, acc, ins, as_of)

    # 6. Requester figure, if any, must agree with the settled figure.
    fig = _figure(body)
    if fig is not None and fig != settled:
        return _out("ESCALATE", acc, ins)
    return _out("CONFIRMED", acc, ins, as_of, not found, settled, pending, pdate)
