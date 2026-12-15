"""Desk procedure for confirming client holdings (induced from histories and feedback)."""
import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
MON_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
WD_RE = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?"
PENDING_HORIZON_DAYS = 90


def _mon(s):
    return MONTHS[s[:3].lower()]


def _iso(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d))
    except ValueError:
        return None


def _strip_headers(body):
    out = []
    for line in body.splitlines():
        s = line.strip()
        if re.match(r"(?i)^(from|date|sent|to|cc|subject):", s):
            continue
        if re.search(r"(?i)forwarded message", s):
            continue
        out.append(line)
    return "\n".join(out)


# (pattern, builder) pairs; builder returns a date or None
DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
     lambda m: _iso(m.group(1), m.group(2), m.group(3))),
    (re.compile(r"(?i)\b(\d{1,2})-" + MON_RE + r"-(\d{4})\b"),
     lambda m: _iso(m.group(3), _mon(m.group(2)), m.group(1))),
    (re.compile(r"(?i)\b" + WD_RE + MON_RE + r"\.?\s+(\d{1,2}),?\s+(\d{4})\b"),
     lambda m: _iso(m.group(3), _mon(m.group(1)), m.group(2))),
    (re.compile(r"(?i)\b" + WD_RE + r"(\d{1,2})(?:st|nd|rd|th)?\s+" + MON_RE + r"\.?,?\s+(\d{4})\b"),
     lambda m: _iso(m.group(3), _mon(m.group(2)), m.group(1))),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"),
     lambda m: _iso(m.group(3), m.group(1), m.group(2))),
]
REL_PATTERNS = [
    (re.compile(r"(?i)\byesterday\b"), "yesterday"),
    (re.compile(r"(?i)\b(?:the\s+)?(?:end|last day)\s+of\s+last\s+month\b|\bmonth[- ]end\b|\bend of (?:the )?month\b"), "month_end"),
    (re.compile(r"(?i)\btoday\b"), "today"),
]


def _find_date(body, sent):
    """Earliest date mention in the body, or None if the body names no date."""
    hits = []
    for pat, fn in DATE_PATTERNS:
        for m in pat.finditer(body):
            d = fn(m)
            if d:
                hits.append((m.start(), d))
    for pat, kind in REL_PATTERNS:
        for m in pat.finditer(body):
            if kind == "yesterday":
                d = sent - dt.timedelta(days=1)
            elif kind == "today":
                d = sent
            else:
                d = sent.replace(day=1) - dt.timedelta(days=1)
            hits.append((m.start(), d))
    if not hits:
        return None
    hits.sort(key=lambda h: h[0])
    return hits[0][1]


def _strip_dates_ids(text):
    t = text
    for pat, _ in DATE_PATTERNS:
        t = pat.sub(" ", t)
    t = re.sub(r"\b(?:ACC|SA)-\d+\b", " ", t, flags=re.I)
    t = re.sub(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b", " ", t)
    return t


def _client_figure(body):
    """Quantity the client states for their own books: (value, rounding tolerance) or None."""
    t = _strip_dates_ids(_strip_headers(body))
    pat = re.compile(r"(?<![\w.,])(-?)(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|mm|m)?(?!\w|\.\d|,\d)", re.I)
    for m in pat.finditer(t):
        after = t[m.end():m.end() + 25].lower()
        before = t[max(0, m.start() - 30):m.start()].lower()
        ctx = (re.match(r"\s*(shares|share|units|unit|lots)\b", after) is not None or
               re.search(r"(figure|records|record|show|shows|have|we hold|holding|holds|books|our figure|is|of)\s*(is|of|:)?\s*$", before) is not None)
        if not ctx:
            continue
        num = m.group(2).replace(",", "")
        try:
            v = float(num)
        except ValueError:
            continue
        if m.group(1) == "-":
            v = -v
        suf = (m.group(3) or "").lower()
        mult = {"k": 1000.0, "mm": 1e6, "m": 1e6}.get(suf, 1.0)
        dec = len(m.group(2).split(".")[1]) if "." in m.group(2) else 0
        tol = 0.5 * mult / (10 ** dec) if (suf or dec) else 0.0
        return v * mult, tol
    return None


def _settled_and_pending(tools, acc, ins, as_of):
    """Settled quantity at as_of (corporate actions applied), plus matched instructions
    that settle after as_of within the pending horizon."""
    led = tools.get_ledger(acc, ins)
    splits = tools.get_corporate_actions(ins)
    asof_s = as_of.isoformat()
    total = 0
    for t in led:
        if t["date"] > asof_s:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"] <= asof_s:
                q = q * s["ratio"]
        total += q
    pending, pdate = 0, None
    lim = as_of + dt.timedelta(days=PENDING_HORIZON_DAYS)
    for x in tools.get_instructions(acc, ins):
        if x["status"] != "matched":
            continue
        sd = dt.date.fromisoformat(x["settle_date"])
        if as_of < sd <= lim:
            pending += x["qty"]
            # the date by which the reported pending quantity has all settled
            pdate = x["settle_date"] if pdate is None or x["settle_date"] > pdate else pdate
    return int(round(total)), (pending or None), pdate


def _settlement_break(tools, acc, ins, as_of):
    """An unmatched or cancelled instruction that was due on or before as_of means the
    position at as_of cannot be relied on without review."""
    for x in tools.get_instructions(acc, ins):
        if x["status"] in ("unmatched", "cancelled"):
            if dt.date.fromisoformat(x["settle_date"]) <= as_of:
                return True
    return False


def _base(outcome, acc=None, ins=None, as_of=None, assumed=False):
    if outcome in ("REQUEST_INFO", "REQUEST_AUTHORIZATION"):
        acc, ins, as_of, assumed = None, None, None, False
    if outcome not in ("CONFIRMED", "NOT_HELD"):
        as_of = as_of if outcome == "ESCALATE" else None
        assumed = assumed if outcome == "ESCALATE" else False
    return {"outcome": outcome, "account_id": acc, "instrument_id": ins,
            "as_of": as_of.isoformat() if as_of else None, "as_of_assumed": bool(assumed),
            "settled": None, "pending": None, "pending_date": None}


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    body = _strip_headers(request.get("body") or "")
    mentions = request.get("mentions") or {}
    sender = (request.get("from") or "").strip().lower()

    # date the figure is asked for (no date named: the date of the email)
    d = _find_date(body, sent)
    assumed = d is None
    if d is None:
        d = sent

    # sender's entitlements: all on file, and those not yet expired
    contact = tools.get_contact(sender)
    on_file = tools.get_entitlements(contact["contact_id"]) if contact else []
    current = [e for e in on_file if e["expires"] >= sent.isoformat()]
    authorised = {e["account_id"] for e in current if e["level"] >= 3}

    # 1. account
    acc = None
    acc_text = mentions.get("account_text")
    if acc_text:
        hits = tools.search_accounts(acc_text)
        if len(hits) > 1:
            # an ambiguous name only goes to the desk's question if the sender has some
            # current standing on one of the candidates; otherwise they are not authorised
            cands = {h["id"] for h in hits}
            if not any(e["account_id"] in cands for e in current):
                return _base("REQUEST_AUTHORIZATION")
            return _base("REQUEST_INFO")
        if len(hits) != 1:
            return _base("REQUEST_INFO")
        acc = hits[0]["id"]
    else:
        m = re.search(r"\b(ACC-\d+)\b", body, re.I)
        if m and tools.get_account(m.group(1).upper()):
            acc = m.group(1).upper()
        elif len(on_file) == 1:
            acc = on_file[0]["account_id"]
        else:
            return _base("REQUEST_INFO")

    # 2. authorisation: a current level-3 entitlement to this account, checked before the date
    if acc not in authorised:
        return _base("REQUEST_AUTHORIZATION")

    # 3. the as-of date must be a business day and not in the future
    if d > sent:
        return _base("REQUEST_INFO")
    if not tools.get_calendar(d.isoformat())["business_day"]:
        return _base("REQUEST_INFO")
    as_of = d

    # 4. instrument
    ins = None
    ins_text = mentions.get("instrument_text")
    if ins_text:
        hits = tools.search_instruments(ins_text)
        if len(hits) == 1:
            ins = hits[0]["id"]
    if ins is None:
        m = re.search(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b", body)
        if m and tools.get_instrument(m.group(1)):
            ins = m.group(1)
    if ins is None:
        return _base("REQUEST_INFO", acc=acc, as_of=as_of, assumed=assumed)

    # 5. client-level flags
    prof = tools.get_client_profile(acc) or {}
    if prof.get("no_email_confirm"):
        return _base("REQUEST_AUTHORIZATION")
    if prof.get("legal_hold"):
        return _base("ESCALATE", acc=acc, ins=ins, as_of=as_of, assumed=assumed)

    # 6. figures
    settled, pending, pdate = _settled_and_pending(tools, acc, ins, as_of)
    if settled < 0:
        # a negative balance is a books break, not a confirmable position
        return _base("ESCALATE", acc=acc, ins=ins, as_of=as_of, assumed=assumed)
    if _settlement_break(tools, acc, ins, as_of):
        return _base("ESCALATE", acc=acc, ins=ins, as_of=as_of, assumed=assumed)
    fig = _client_figure(body)
    if fig is not None:
        v, tol = fig
        if abs(v - settled) > tol + 1e-9:
            return _base("ESCALATE", acc=acc, ins=ins, as_of=as_of, assumed=assumed)

    if settled == 0:
        return _base("NOT_HELD", acc=acc, ins=ins, as_of=as_of, assumed=assumed)
    out = _base("CONFIRMED", acc=acc, ins=ins, as_of=as_of, assumed=assumed)
    out["settled"] = settled
    out["pending"] = pending
    out["pending_date"] = pdate if pending else None
    return out
