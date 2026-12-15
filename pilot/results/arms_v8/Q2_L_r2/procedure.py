"""Position-confirmation procedure for the operations desk (induced from histories)."""
import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
MON_RE = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
HEADER_RE = re.compile(r"^\s*(From|Date|Subject|To|Sent|Cc):.*$", re.I | re.M)
FWD_RE = re.compile(r"-{3,}\s*Forwarded message\s*-{3,}", re.I)
FOOTER_RE = re.compile(r"This email and any attachments.*", re.I | re.S)
ISIN_RE = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b")
ID_RE = re.compile(r"\b(ACC|SA)-\d+\b", re.I)


def _clean(body):
    body = FWD_RE.sub(" ", body or "")
    body = HEADER_RE.sub(" ", body)
    body = FOOTER_RE.sub(" ", body)
    return body


def _month_end_prev(sent):
    first = sent.replace(day=1)
    return first - dt.timedelta(days=1)


def _find_date(text, sent):
    """Return (date, span) of the first date phrase in text, or (None, None)."""
    cands = []
    low = text.lower()
    for mt in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        try:
            cands.append((mt.start(), mt.end(), dt.date(int(mt.group(1)), int(mt.group(2)), int(mt.group(3)))))
        except ValueError:
            pass
    for mt in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        try:
            cands.append((mt.start(), mt.end(), dt.date(int(mt.group(3)), int(mt.group(1)), int(mt.group(2)))))
        except ValueError:
            pass
    for mt in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?[ \-]" + MON_RE + r"(?:[ \-,]+(\d{4}))?\b", text, re.I):
        mon = MONTHS[mt.group(2)[:3].lower()]
        cands.append((mt.start(), mt.end(), _year_fix(int(mt.group(3)) if mt.group(3) else None, mon,
                                                     int(mt.group(1)), sent)))
    for mt in re.finditer(r"\b" + MON_RE + r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", text, re.I):
        mon = MONTHS[mt.group(1)[:3].lower()]
        cands.append((mt.start(), mt.end(), _year_fix(int(mt.group(3)) if mt.group(3) else None, mon,
                                                     int(mt.group(2)), sent)))
    for word, delta in (("yesterday", -1), ("today", 0)):
        for mt in re.finditer(r"\b" + word + r"\b", low):
            cands.append((mt.start(), mt.end(), sent + dt.timedelta(days=delta)))
    if re.search(r"(end|last day) of (the )?(last )?month|month[- ]end", low):
        mt = re.search(r"(end|last day) of (the )?(last )?month|month[- ]end", low)
        cands.append((mt.start(), mt.end(), _month_end_prev(sent)))
    ok = [c for c in cands if c[2] is not None]
    if not ok:
        return None, None
    ok.sort(key=lambda c: c[0])
    return ok[0][2], (ok[0][0], ok[0][1])


def _year_fix(year, mon, day, sent):
    if year is not None:
        try:
            return dt.date(year, mon, day)
        except ValueError:
            return None
    try:
        d = dt.date(sent.year, mon, day)
    except ValueError:
        return None
    if d > sent + dt.timedelta(days=31):
        d = dt.date(sent.year - 1, mon, day)
    return d


def _business(tools, d):
    """Business day on or before d (weekends and market holidays roll back)."""
    cal = tools.get_calendar(d.isoformat())
    if cal["business_day"]:
        return d
    return dt.date.fromisoformat(cal["previous_business_day"])


def _requested_figure(text, span_list):
    """Quantity the sender quotes, ignoring dates and identifiers; None if none is quoted."""
    t = text
    for a, b in sorted(span_list, reverse=True):
        t = t[:a] + " " * (b - a) + t[b:]
    t = ISIN_RE.sub(" ", t)
    t = ID_RE.sub(" ", t)
    found = []
    for mt in re.finditer(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(k|mm|m)?(?![\w])", t, re.I):
        num = float(mt.group(1).replace(",", "") + (mt.group(2) or ""))
        suf = (mt.group(3) or "").lower()
        if suf == "k":
            num *= 1000
        elif suf in ("m", "mm"):
            num *= 1000000
        if 1900 <= num <= 2100 and not mt.group(2) and not mt.group(3) and "," not in mt.group(1):
            continue  # bare years
        before = t[max(0, mt.start() - 40):mt.start()].lower()
        kw = bool(re.search(r"figure|show|records|books|have|hold|of|is", before))
        found.append((0 if kw else 1, mt.start(), num))
    if not found:
        return None
    found.sort()
    val = found[0][2]
    return int(round(val))


def _entitled(tools, contact_id, acc, sent):
    for e in tools.get_entitlements(contact_id):
        if e["account_id"] == acc and e["level"] >= 2 and e["expires"] >= sent.isoformat():
            return True
    return False


def _position(tools, acc, instr, as_of):
    """Desk figure: all custody sub-accounts, ledger dated on or before as_of. A split dated on or
    before as_of multiplies the quantities recorded before its date."""
    total = 0
    splits = [s for s in tools.get_corporate_actions(instr) if s["date"] <= as_of.isoformat()]
    for t in tools.get_ledger(acc, instr):
        if t["date"] > as_of.isoformat():
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"]:
                q = q * s["ratio"]
        total += q
    return total


def _split_basis_match(tools, instr, asked, desk, as_of):
    """True if the sender quotes a figure on a basis before one or more splits dated on or before
    as_of: the desk reports the post-split figure, so asked x (product of later split ratios) == desk.
    Checks the most recent split alone, then the two most recent together, and so on."""
    splits = sorted((s for s in tools.get_corporate_actions(instr) if s["date"] <= as_of.isoformat()),
                    key=lambda s: s["date"])
    prod = 1
    for s in reversed(splits):
        prod *= s["ratio"]
        if asked * prod == desk:
            return True
    return False


def _pending(tools, acc, instr, as_of):
    """Matched instructions settling after as_of: total quantity and earliest settle date."""
    qty, dates = 0, []
    for x in tools.get_instructions(acc, instr):
        if x["status"] == "matched" and x["settle_date"] > as_of.isoformat():
            qty += x["qty"]
            dates.append(x["settle_date"])
    if not dates:
        return None, None
    return qty, min(dates)


def _result(outcome, **kw):
    base = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    base.update(kw)
    return base


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    m = request.get("mentions") or {}
    raw = request.get("body") or ""
    body = _clean(raw)

    # 1. account and instrument must resolve to exactly one record
    acc_hits = tools.search_accounts(m["account_text"]) if m.get("account_text") else []
    ins_hits = tools.search_instruments(m["instrument_text"]) if m.get("instrument_text") else []
    if len(acc_hits) != 1 or len(ins_hits) != 1:
        return _result("REQUEST_INFO")  # unknown or ambiguous account or instrument
    acc = acc_hits[0]["id"]
    instr = ins_hits[0]["id"]

    # 2. as-of date
    d, span = _find_date(body, sent)
    assumed = False
    if d is None:
        d = sent
        assumed = True
        span = None
    if d > sent:  # cannot confirm a position dated after the email
        return _result("REQUEST_INFO")
    as_of = _business(tools, d)

    # 3. sender must be authorised for the account
    contact = tools.get_contact(request["from"])
    profile = tools.get_client_profile(acc) or {}
    domain = request["from"].split("@")[-1].lower()
    domains = [x.lower() for x in profile.get("domains", [])]
    if not contact or domain not in domains or not _entitled(tools, contact["contact_id"], acc, sent):
        return _result("REQUEST_AUTHORIZATION")
    if profile.get("no_email_confirm"):
        return _result("REQUEST_AUTHORIZATION")
    if profile.get("legal_hold"):
        return _result("ESCALATE", account_id=acc, instrument_id=instr)

    # 4. compare the desk's settled figure with the figure the sender quotes
    spans = [span] if span else []
    desk = _position(tools, acc, instr, as_of)
    asked = _requested_figure(body, spans)
    pend_q, pend_d = _pending(tools, acc, instr, as_of)
    if asked is not None and asked != desk and not _split_basis_match(tools, instr, asked, desk, as_of):
        return _result("ESCALATE", account_id=acc, instrument_id=instr)
    if desk == 0 and pend_q is None:
        return _result("NOT_HELD", account_id=acc, instrument_id=instr, as_of=as_of.isoformat(),
                       as_of_assumed=assumed)
    return _result("CONFIRMED", account_id=acc, instrument_id=instr, as_of=as_of.isoformat(),
                   as_of_assumed=assumed, settled=desk, pending=pend_q, pending_date=pend_d)
