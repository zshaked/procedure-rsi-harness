import re
import datetime as dt

# Desk rules recovered from the archive and the oracle:
#  - the account must resolve to exactly one account, else REQUEST_INFO
#  - the sender must hold an unexpired level 2+ entitlement on that account and write from a
#    domain on the client profile, and the profile must not require no-email confirmation,
#    else REQUEST_AUTHORIZATION (checked before the instrument)
#  - the instrument must resolve to exactly one instrument, else REQUEST_INFO
#  - a legal hold gives ESCALATE
#  - a date given in the future gives REQUEST_INFO
#  - the as-of date is the given date, or yesterday / last month end, or the send date when none is
#    given; a non-business day moves back to the previous business day; no date means as_of_assumed
#  - settled quantity is the ledger at as-of with splits applied to splits effective by as-of
#  - zero or negative settled quantity gives NOT_HELD
#  - pending is matched instructions settling after as-of, reported only when the total is 1,000+
#  - a requester figure that matches neither settled+pending nor the unadjusted total gives ESCALATE

PENDING_MIN = 1000

NUM_RE = re.compile(
    r'(?:we have|we show|we hold|our records show|records show|figure is|our figure is|figure of'
    r'|our figure|figure|shows|show|have|holds|hold)\s*:?\s*'
    r'(-?\d[\d,]*(?:\.\d+)?(?:\s?(?:k|mm))?)(?![\d/\-:])',
    re.I,
)

MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']


def _strip_forward_headers(body):
    out = []
    for line in (body or "").split("\n"):
        s = line.strip()
        if re.match(r'^(From|Date|Sent|To|Subject|Cc):', s):
            continue
        out.append(line)
    return "\n".join(out)


def _mk(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _month_num(s):
    k = s[:3].lower()
    return MONTHS.index(k) + 1 if k in MONTHS else None


def _explicit_dates(text):
    found = []
    for m in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', text):
        found.append((m.start(), _mk(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', text):
        found.append((m.start(), _mk(int(m[3]), int(m[1]), int(m[2]))))
    for m in re.finditer(r'\b(\d{1,2})-([A-Za-z]{3})-(\d{4})\b', text):
        mo = _month_num(m[2])
        if mo:
            found.append((m.start(), _mk(int(m[3]), mo, int(m[1]))))
    for m in re.finditer(r'\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b', text):
        mo = _month_num(m[2])
        if mo:
            found.append((m.start(), _mk(int(m[3]), mo, int(m[1]))))
    for m in re.finditer(r'\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\b', text):
        mo = _month_num(m[1])
        if mo:
            found.append((m.start(), _mk(int(m[3]), mo, int(m[2]))))
    return [d for _, d in sorted(found, key=lambda x: x[0]) if d is not None]


def _business_day_on_or_before(tools, d):
    cal = tools.get_calendar(d.isoformat())
    if cal["business_day"]:
        return d
    return dt.date.fromisoformat(cal["previous_business_day"])


def _as_of(tools, body, sent):
    """Return (as_of date, assumed flag, future flag)."""
    text = _strip_forward_headers(body)
    s = dt.date.fromisoformat(sent)
    ex = _explicit_dates(text)
    if ex:
        d = ex[0]
    elif re.search(r'yesterday', text, re.I):
        d = s - dt.timedelta(days=1)
    elif re.search(r'end of last month|last day of last month|month[- ]end|last month', text, re.I):
        d = s.replace(day=1) - dt.timedelta(days=1)
    else:
        return _business_day_on_or_before(tools, s), True, False
    return _business_day_on_or_before(tools, d), False, d > s


def _figure(body):
    text = _strip_forward_headers(body)
    m = NUM_RE.search(text)
    if not m:
        return None
    s = m.group(1).replace(',', '').replace(' ', '').strip().lower()
    try:
        if s.endswith('mm'):
            return float(s[:-2]) * 1e6
        if s.endswith('k'):
            return float(s[:-1]) * 1e3
        return float(s)
    except ValueError:
        return None


def _settled(ledger_rows, splits, as_of_s):
    total = 0.0
    for t in ledger_rows:
        if t["date"] > as_of_s:
            continue
        q = t["qty"]
        for sp in splits:
            if sp["date"] <= as_of_s and t["date"] < sp["date"]:
                q = q * sp["ratio"]
        total += q
    return total


def _resp(outcome, **kw):
    base = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": None, "settled": None, "pending": None, "pending_date": None}
    base.update(kw)
    return base


def respond(request, tools):
    sent = request["sent"]
    body = request.get("body", "") or ""
    men = request.get("mentions") or {}

    contact = tools.get_contact(request["from"])
    accs = tools.search_accounts(men["account_text"]) if men.get("account_text") else []
    if not contact or len(accs) != 1:
        return _resp("REQUEST_INFO")
    acc = accs[0]["id"]

    ents = [e for e in tools.get_entitlements(contact["contact_id"]) if e["account_id"] == acc]
    prof = tools.get_client_profile(acc) or {"domains": [], "legal_hold": False, "no_email_confirm": False}
    dom = request["from"].split("@")[-1].lower()
    entitled = any(e["level"] >= 2 and e["expires"] >= sent for e in ents)
    if (not entitled or dom not in [d.lower() for d in prof.get("domains", [])]
            or prof.get("no_email_confirm")):
        return _resp("REQUEST_AUTHORIZATION")

    inss = tools.search_instruments(men["instrument_text"]) if men.get("instrument_text") else []
    if len(inss) != 1:
        return _resp("REQUEST_INFO")
    ins = inss[0]["id"]

    if prof.get("legal_hold"):
        return _resp("ESCALATE", account_id=acc, instrument_id=ins)

    as_of, assumed, future = _as_of(tools, body, sent)
    if future:
        return _resp("REQUEST_INFO")
    as_of_s = as_of.isoformat()

    rows = tools.get_ledger(acc, ins)
    splits = tools.get_corporate_actions(ins)
    settled = _settled(rows, splits, as_of_s)
    raw = sum(t["qty"] for t in rows if t["date"] <= as_of_s)

    fut = [x for x in tools.get_instructions(acc, ins)
           if x["status"] == "matched" and x["settle_date"] > as_of_s]
    ptotal = sum(x["qty"] for x in fut)
    pending = ptotal if fut and ptotal >= PENDING_MIN else None
    pdate = max(x["settle_date"] for x in fut) if pending is not None else None

    common = dict(account_id=acc, instrument_id=ins, as_of=as_of_s, as_of_assumed=assumed)
    if settled <= 0:
        return _resp("NOT_HELD", **common)

    fig = _figure(body)
    total = settled + ptotal
    raw_total = raw + ptotal
    if fig is not None and abs(fig - total) > 0.5 and abs(fig - raw_total) > 0.5:
        return _resp("ESCALATE", account_id=acc, instrument_id=ins)
    return _resp("CONFIRMED", settled=int(round(settled)),
                 pending=int(round(pending)) if pending is not None else None,
                 pending_date=pdate, **common)
