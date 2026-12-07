import datetime as dt
import re

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH_RE = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"


def _ymd(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _strip_headers(body):
    keep = []
    for line in body.splitlines():
        if line.strip().lower().startswith(("date:", "from:", "to:", "sent:", "subject:")):
            continue
        keep.append(line)
    return "\n".join(keep)


def _find_dates(text):
    """Dates in the body (forwarding headers already removed), in order of appearance."""
    found = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        found.append((m.start(), _ymd(m.group(1), m.group(2), m.group(3))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):  # US month/day/year
        found.append((m.start(), _ymd(m.group(3), m.group(1), m.group(2))))
    for m in re.finditer(r"\b(\d{1,2})[-\s]" + _MONTH_RE + r"[-\s,]+(\d{4})\b", text, re.I):
        found.append((m.start(), _ymd(m.group(3), _MONTHS[m.group(2)[:3].lower()], m.group(1))))
    for m in re.finditer(r"\b" + _MONTH_RE + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", text, re.I):
        found.append((m.start(), _ymd(m.group(3), _MONTHS[m.group(1)[:3].lower()], m.group(2))))
    for m in re.finditer(r"\b(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\s+(\d{1,2})\s+" + _MONTH_RE + r"\s+(\d{4})\b",
                         text, re.I):
        found.append((m.start(), _ymd(m.group(3), _MONTHS[m.group(2)[:3].lower()], m.group(1))))
    return sorted((p, d) for p, d in found if d)


def _relative_date(text, sent):
    t = text.lower()
    s = dt.date.fromisoformat(sent)
    if re.search(r"end of last month|last month end|last day of last month|month[- ]end", t):
        return (s.replace(day=1) - dt.timedelta(days=1)).isoformat()
    if "yesterday" in t:
        return (s - dt.timedelta(days=1)).isoformat()
    if re.search(r"\btoday\b", t):
        return s.isoformat()
    return None


def _figure(text):
    """The client's own quoted figure, if one is stated."""
    t = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text)
    t = re.sub(r"\b\d{1,2}/\d{1,2}/\d{4}\b", " ", t)
    m = re.search(
        r"(?:figure(?: is|:| of)?|records show|we show|we have|show|have)\s+"
        r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|mm|m)?\b",
        t, re.I)
    if not m:
        return None
    mult = {"k": 1e3, "mm": 1e6, "m": 1e6}.get((m.group(2) or "").lower(), 1)
    return int(round(float(m.group(1).replace(",", "")) * mult))


def _out(outcome, **kw):
    base = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    base.update(kw)
    return base


def respond(request, tools):
    sender = (request.get("from") or "").strip().lower()
    sent = request.get("sent")
    body = _strip_headers(request.get("body") or "")
    mentions = request.get("mentions") or {}

    # 1. account and instrument must each resolve to exactly one record
    if not mentions.get("account_text"):
        return _out("REQUEST_INFO")
    accs = tools.search_accounts(mentions["account_text"])
    if len(accs) != 1:
        return _out("REQUEST_INFO")
    acc = accs[0]["id"]
    if not mentions.get("instrument_text"):
        return _out("REQUEST_INFO")
    inss = tools.search_instruments(mentions["instrument_text"])
    if len(inss) != 1:
        return _out("REQUEST_INFO")
    ins = inss[0]["id"]

    # 2. the date the figure is for; a non-business day moves back to the previous business day
    rel = _relative_date(body, sent)
    dates = _find_dates(body)
    assumed = False
    if rel:
        req_day = rel
    elif dates:
        req_day = dates[0][1]
    else:
        req_day = sent
        assumed = True
    cal = tools.get_calendar(req_day)
    as_of = req_day if cal["business_day"] else cal["previous_business_day"]

    # 3. authorization: sender domain must be a client domain, and the contact needs an
    #    unexpired entitlement of level 2 or more to this account
    prof = tools.get_client_profile(acc) or {}
    contact = tools.get_contact(sender)
    dom = sender.split("@")[-1] if "@" in sender else ""
    authorized = False
    if contact and dom in prof.get("domains", []):
        for e in tools.get_entitlements(contact["contact_id"]):
            if e["account_id"] == acc and e["level"] >= 2 and e["expires"] >= sent:
                authorized = True
    if not authorized:
        return _out("REQUEST_AUTHORIZATION")

    # 4. account flags: anything on a legal-hold account escalates; no_email_confirm is an untested guess
    if prof.get("legal_hold") or prof.get("no_email_confirm"):
        return _out("ESCALATE", account_id=acc, instrument_id=ins)

    # 5. desk figure: all sub-accounts; a split on or before as_of restates earlier holdings
    splits = tools.get_corporate_actions(ins)
    raw = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if s["date"] <= as_of and t["date"] < s["date"]:
                q = q * s["ratio"]
        raw += q

    # 6. pending: matched instructions settling after as_of (unmatched and cancelled are ignored)
    pend = 0
    pend_date = None
    for row in tools.get_instructions(acc, ins):
        if row["status"] == "matched" and row["settle_date"] > as_of:
            pend += row["qty"]
            pend_date = row["settle_date"] if pend_date is None else max(pend_date, row["settle_date"])

    # 7. client's figure is compared with the total position (settled + matched pending)
    fig = _figure(body)
    if fig is not None and fig != raw + pend:
        return _out("ESCALATE", account_id=acc, instrument_id=ins)

    if raw == 0 and not pend:
        return _out("NOT_HELD", account_id=acc, instrument_id=ins, as_of=as_of, as_of_assumed=assumed)
    return _out("CONFIRMED", account_id=acc, instrument_id=ins, as_of=as_of, as_of_assumed=assumed,
                settled=raw, pending=(pend or None), pending_date=(pend_date if pend else None))
