"""Holding-confirmation desk procedure (induced from archive + oracle answers).

Order of checks: account -> authorisation -> instrument -> as-of date -> legal hold
-> holdings (NOT_HELD) -> requester figure (ESCALATE on mismatch) -> CONFIRMED.
"""
import re
import datetime as dt

PENDING_MIN = 1000  # pending is reported only when at least this many units are pending


def _strip_forwarded(body):
    out, skipping = [], False
    for line in body.split("\n"):
        if "Forwarded message" in line:
            skipping = True
            continue
        if skipping and re.match(r"\s*(From|Date|Subject|To|Sent|Cc):", line):
            continue
        if skipping and line.strip() == "":
            continue
        skipping = False
        out.append(line)
    return "\n".join(out)


_MON = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun",
                                         "jul", "aug", "sep", "oct", "nov", "dec"])}
_MONRE = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
          r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_ORD = r"(?:st|nd|rd|th)?"


def _mk(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _explicit_dates(text):
    """Explicit calendar dates in order of appearance."""
    found = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        found.append((m.start(), _mk(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        found.append((m.start(), _mk(int(m[3]), int(m[1]), int(m[2]))))
    for m in re.finditer(r"\b(\d{1,2})" + _ORD + r"[- ]" + _MONRE + r"[- ,]+(\d{4})\b", text, re.I):
        found.append((m.start(), _mk(int(m[3]), _MON[m[2][:3].lower()], int(m[1]))))
    for m in re.finditer(r"\b" + _MONRE + r"\.? (\d{1,2})" + _ORD + r",? (\d{4})\b", text, re.I):
        found.append((m.start(), _mk(int(m[3]), _MON[m[1][:3].lower()], int(m[2]))))
    return [d for _, d in sorted(found, key=lambda x: x[0]) if d is not None]


def _roll_back(d, tools):
    """Most recent business day on or before d."""
    cal = tools.get_calendar(d.isoformat())
    if cal["business_day"]:
        return d
    return dt.date.fromisoformat(cal["previous_business_day"])


def _as_of(body, sent, tools):
    """Returns (as_of ISO date, as_of_assumed)."""
    s = dt.date.fromisoformat(sent)
    dates = _explicit_dates(body)
    if dates:
        return _roll_back(dates[0], tools).isoformat(), False
    t = body.lower()
    if re.search(r"\byesterday\b", t):
        return _roll_back(s - dt.timedelta(days=1), tools).isoformat(), False
    if re.search(r"end of last month|last day of last month|month-end|month end", t):
        return _roll_back(s.replace(day=1) - dt.timedelta(days=1), tools).isoformat(), False
    return _roll_back(s, tools).isoformat(), True


def _figure(body):
    """Requester's quoted quantity, or None. Accepts 12,500 / 12500 / 12.5k / 1.2mm / negatives."""
    m = re.search(r"(?:our figure is|we show|records show|we have|figure is)[ \t]+"
                  r"(-?\d[\d,]*(?:\.\d+)?)(k|mm)?(?![A-Za-z])", body, re.I)
    if not m:
        return None
    try:
        v = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = (m.group(2) or "").lower()
    if unit == "k":
        v *= 1000
    elif unit == "mm":
        v *= 1e6
    return int(round(v))


def _split(instrument_id, tools):
    sp = tools.get_corporate_actions(instrument_id)
    return sp[0] if sp else None


def _settled(account_id, instrument_id, as_of, tools):
    """Settled quantity over all custody sub-accounts, split-adjusted for a split after as_of's
    pre-split holdings are restated."""
    sp = _split(instrument_id, tools)
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        if sp and as_of >= sp["date"] and t["date"] < sp["date"]:
            q = q * sp["ratio"]
        total += q
    return total, sp


def _pending(account_id, instrument_id, as_of, tools):
    """Matched instructions settling after as_of: (total qty, latest settle date)."""
    c = [x for x in tools.get_instructions(account_id, instrument_id)
         if x["status"] == "matched" and x["settle_date"] > as_of]
    if not c:
        return 0, None
    return sum(x["qty"] for x in c), max(x["settle_date"] for x in c)


def _empty(outcome, account_id=None, instrument_id=None, as_of=None, assumed=False):
    return {"outcome": outcome, "account_id": account_id, "instrument_id": instrument_id,
            "as_of": as_of, "as_of_assumed": assumed, "settled": None, "pending": None,
            "pending_date": None}


def _authorised(sender, account_id, sent, tools):
    contact = tools.get_contact(sender)
    prof = tools.get_client_profile(account_id) or {}
    if not contact:
        return False
    if sender.split("@")[-1] not in (prof.get("domains") or []):
        return False
    if prof.get("no_email_confirm"):
        return False
    ents = [e for e in tools.get_entitlements(contact["contact_id"]) if e["account_id"] == account_id]
    return any(e["level"] >= 2 and e["expires"] >= sent for e in ents)


def respond(request, tools):
    body = _strip_forwarded(request.get("body") or "")
    sent = request["sent"]
    sender = (request.get("from") or "").strip().lower()
    m = request.get("mentions") or {}

    accs = tools.search_accounts(m["account_text"]) if m.get("account_text") else []
    if len(accs) != 1:
        return _empty("REQUEST_INFO")
    account_id = accs[0]["id"]

    if not _authorised(sender, account_id, sent, tools):
        return _empty("REQUEST_AUTHORIZATION")

    inss = tools.search_instruments(m["instrument_text"]) if m.get("instrument_text") else []
    if len(inss) != 1:
        return _empty("REQUEST_INFO")
    instrument_id = inss[0]["id"]

    as_of, assumed = _as_of(body, sent, tools)
    if as_of > sent:
        return _empty("REQUEST_INFO")

    prof = tools.get_client_profile(account_id) or {}
    if prof.get("legal_hold"):
        return _empty("ESCALATE", account_id, instrument_id)

    settled, sp = _settled(account_id, instrument_id, as_of, tools)
    if settled <= 0:
        return _empty("NOT_HELD", account_id, instrument_id, as_of, assumed)

    pend, pend_date = _pending(account_id, instrument_id, as_of, tools)
    fig = _figure(body)
    if fig is not None:
        matches = fig == settled + pend
        if sp is not None and as_of >= sp["date"]:
            # requester may quote the pre-split quantity
            matches = matches or abs(fig * sp["ratio"] - settled) < sp["ratio"]
        if not matches:
            return _empty("ESCALATE", account_id, instrument_id)

    out = _empty("CONFIRMED", account_id, instrument_id, as_of, assumed)
    out["settled"] = settled
    if pend >= PENDING_MIN:
        out["pending"], out["pending_date"] = pend, pend_date
    return out
