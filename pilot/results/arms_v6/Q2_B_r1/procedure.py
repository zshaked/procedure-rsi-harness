"""Holding-confirmation desk procedure (induced from archive)."""
import re
import datetime as dt

PENDING_MIN = 1000

_MON = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def _clean(body):
    # drop forwarded-message header lines so their Date/From are not read as the request date
    return "\n".join(
        l for l in body.split("\n")
        if not re.match(r"^\s*(From|Date|Sent|To|Subject|Cc):", l, re.I)
        and "forwarded message" not in l.lower())


def _parse_date(b, sent):
    """Return (iso_date or None, relative_kind)."""
    S = dt.date.fromisoformat(sent)
    m = re.search(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b", b)
    if m:
        return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", b)
    if m:
        return dt.date(int(m[3]), int(m[1]), int(m[2])).isoformat()
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[- ](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?[- ,]+(\d{4})\b", b, re.I)
    if m:
        return dt.date(int(m[3]), _MON[m[2][:3].lower()], int(m[1])).isoformat()
    m = re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", b, re.I)
    if m:
        return dt.date(int(m[3]), _MON[m[1][:3].lower()], int(m[2])).isoformat()
    # year-less dates: take the most recent such date on or before the email date
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[- ](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", b, re.I)
    if m:
        d = dt.date(S.year, _MON[m[2][:3].lower()], int(m[1]))
        return (d if d <= S else d.replace(year=S.year - 1)).isoformat()
    m = re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?\b(?!,? \d)", b, re.I)
    if m:
        d = dt.date(S.year, _MON[m[1][:3].lower()], int(m[2]))
        return (d if d <= S else d.replace(year=S.year - 1)).isoformat()
    low = b.lower()
    if re.search(r"end of last month|last day of last month|month-end|month end|end of (the )?month", low):
        first = S.replace(day=1)
        return (first - dt.timedelta(days=1)).isoformat()
    if re.search(r"yesterday", low):
        return (S - dt.timedelta(days=1)).isoformat()
    if re.search(r"\btoday\b", low):
        return S.isoformat()
    return None


def _as_of(tools, body, sent):
    """Date the figure is given for, and whether it was assumed."""
    d = _parse_date(_clean(body), sent)
    assumed = d is None
    if assumed:
        # no date given: the date of the email, moved back if it is not a business day
        d = sent
    cal = tools.get_calendar(d)
    return (d if cal["business_day"] else cal["previous_business_day"]), assumed


def _figure(body):
    """Quantity the requester quotes, if any."""
    b = _clean(body)
    pat = re.compile(r"(?:figure (?:is|of)|our figure|show|shows|showing|records (?:show|indicate)|books show|"
                     r"we have|we hold|we record|on our books|our position(?: is| of)?|position of|balance of)\s*:?\s*"
                     r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|mm|m|million)?(?![0-9]|[-/])", re.I)
    ms = pat.findall(b)
    if not ms:
        return None
    s, u = ms[-1]
    v = float(s.replace(",", ""))
    v *= {"k": 1e3, "mm": 1e6, "m": 1e6, "million": 1e6}.get((u or "").lower(), 1)
    return round(v)


def _qty(tools, acc, ins, as_of):
    acts = tools.get_corporate_actions(ins)
    tot = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in acts:
            if t["date"] < s["date"] <= as_of:
                q = q * s["ratio"]
        tot += q
    return tot


def _pending_raw(tools, acc, ins, as_of):
    rows = [x for x in tools.get_instructions(acc, ins)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    if not rows:
        return 0, None
    return sum(x["qty"] for x in rows), max(x["settle_date"] for x in rows)


def _pending(tools, acc, ins, as_of):
    total, pdate = _pending_raw(tools, acc, ins, as_of)
    if total < PENDING_MIN:
        # small pending amounts are not reported to the client
        return None, None
    return total, pdate


def _out(outcome, acc=None, ins=None, as_of=None, assumed=False, settled=None, pending=None, pdate=None):
    return {"outcome": outcome, "account_id": acc, "instrument_id": ins, "as_of": as_of,
            "as_of_assumed": bool(assumed) if as_of else False, "settled": settled,
            "pending": pending, "pending_date": pdate}


def _respond(request, tools):
    body = request.get("body", "") or ""
    sent = request["sent"]
    men = request.get("mentions") or {}
    sender = request.get("from", "")
    acc_txt = (men.get("account_text") or "").strip()
    ins_txt = (men.get("instrument_text") or "").strip()

    if not acc_txt:
        ids = re.findall(r"\b(?:ACC|SA)-\d+\b", _clean(body))
        acc_txt = ids[0] if len(set(ids)) == 1 else ""
    if not ins_txt:
        isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b", _clean(body))
        ins_txt = isins[0] if len(set(isins)) == 1 else ""
    accs = tools.search_accounts(acc_txt) if acc_txt else []
    inss = tools.search_instruments(ins_txt) if ins_txt else []
    contact = tools.get_contact(sender)
    ents = tools.get_entitlements(contact["contact_id"]) if contact else []
    as_of, assumed = _as_of(tools, body, sent)

    # authorization is judged on the account first, before any request for missing detail
    if len(accs) == 1:
        acc = accs[0]["id"]
        active = [e for e in ents if e["account_id"] == acc and e["expires"] >= sent and e["level"] >= 2]
        prof = tools.get_client_profile(acc) or {}
        dom = sender.split("@")[-1].lower()
        if (not active or dom not in [d.lower() for d in prof.get("domains", [])]
                or prof.get("no_email_confirm")):
            return _out("REQUEST_AUTHORIZATION")
    else:
        acc, prof = None, {}

    if len(accs) != 1 or len(inss) != 1:
        return _out("REQUEST_INFO")
    ins = inss[0]["id"]
    if prof.get("legal_hold"):
        return _out("ESCALATE", acc, ins)

    q = _qty(tools, acc, ins, as_of)
    if q <= 0:
        return _out("NOT_HELD", acc, ins, as_of, assumed)
    raw_pq, _ = _pending_raw(tools, acc, ins, as_of)
    fig = _figure(body)
    if fig is not None and fig != q + raw_pq:
        return _out("ESCALATE", acc, ins)
    pq, pdate = _pending(tools, acc, ins, as_of)
    return _out("CONFIRMED", acc, ins, as_of, assumed, q, pq, pdate)


def respond(request, tools):
    """Decide the reply for one request. Malformed input is routed to a request for more information."""
    try:
        return _respond(request, tools)
    except (ValueError, KeyError, TypeError, IndexError):
        return _out("REQUEST_INFO")
