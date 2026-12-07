import datetime as dt
import re

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MON_RE = (r"(January|February|March|April|May|June|July|August|September|October|November|December"
          r"|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)")
MATERIAL_PENDING = 1000     # pending is reported only when at least this many units are pending
FIGURE_TOLERANCE = 0.01     # relative tolerance between a stated plain figure and ours
STATED_RE = re.compile(
    r"(?:figure is|we show|records show|we have|show|have)[ \t]+(\d[\d,]*(?:\.\d+)?)(?:[ \t]*(k|mm|m))?(?![A-Za-z])",
    re.I)


def _mnum(s):
    return MONTHS[s[:3].lower()]


def _strip_forward_headers(text):
    # header lines of a forwarded message carry the forwarder's send date, which is not the as-of date
    out = []
    for line in text.split("\n"):
        if re.match(r"\s*(From|Date|Sent|To|Subject|Cc):", line):
            continue
        out.append(line)
    return "\n".join(out)


def _explicit_date(text):
    t = _strip_forward_headers(text)
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t)          # US month/day/year
    if m:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    m = re.search(r"\b(\d{1,2})-([A-Za-z]{3})-(\d{4})\b", t)
    if m:
        return dt.date(int(m.group(3)), _mnum(m.group(2)), int(m.group(1)))
    m = re.search(r"\b" + MON_RE + r"\.?\s+(\d{1,2}),?\s+(\d{4})\b", t, re.I)
    if m:
        return dt.date(int(m.group(3)), _mnum(m.group(1)), int(m.group(2)))
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+" + MON_RE + r"\.?,?\s+(\d{4})\b", t, re.I)
    if m:
        return dt.date(int(m.group(3)), _mnum(m.group(2)), int(m.group(1)))
    return None


def _relative_date(text, sent):
    t = _strip_forward_headers(text).lower()
    if re.search(r"end of last month|last day of last month|month-end|month end|end of the month", t):
        return sent.replace(day=1) - dt.timedelta(days=1)
    if re.search(r"\byesterday\b", t):
        return sent - dt.timedelta(days=1)
    if re.search(r"\btoday\b", t):
        return sent
    return None


def _stated_figure(text):
    """Return (value, absolute_tolerance) for the figure the requester states, or None.
    A figure written with k or mm is rounded to its last written digit, so half a unit either way is allowed."""
    m = STATED_RE.search(text)
    if not m:
        return None
    try:
        v = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    u = (m.group(2) or "").lower()
    if not u:
        return v, 0.0
    mult = 1000.0 if u == "k" else 1e6
    decimals = len(m.group(1).split(".")[1]) if "." in m.group(1) else 0
    return v * mult, 0.5 * mult / (10 ** decimals)


def _close(a, b, abs_tol=0.0):
    if b == 0:
        return a == 0
    return abs(a - b) <= max(FIGURE_TOLERANCE * abs(b), abs_tol)


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    men = request.get("mentions") or {}
    body = request.get("body") or ""
    frm = (request.get("from") or "").strip()
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    # 1. the sender must be a known contact
    contact = tools.get_contact(frm)
    if contact is None:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    # 2. the account must resolve to exactly one account
    acc_txt = (men.get("account_text") or "").strip()
    accs = tools.search_accounts(acc_txt) if acc_txt else []
    if len(accs) != 1:
        return out
    acc = accs[0]["id"]
    out["account_id"] = acc

    # 3. authorization: an unexpired level 2 or 3 entitlement (at the send date) and the sender's
    #    domain on the client profile; accounts flagged no-email-confirm always need authorization
    ents = [e for e in tools.get_entitlements(contact["contact_id"]) if e["account_id"] == acc]
    valid = [e for e in ents if e["level"] >= 2 and e["expires"] >= sent.isoformat()]
    prof = tools.get_client_profile(acc) or {}
    dom = frm.split("@")[-1].lower()
    if (prof.get("no_email_confirm") or not valid
            or dom not in [x.lower() for x in prof.get("domains", [])]):
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    # 4. the instrument must resolve to exactly one instrument
    ins_txt = (men.get("instrument_text") or "").strip()
    inss = tools.search_instruments(ins_txt) if ins_txt else []
    if len(inss) != 1:
        return out
    ins = inss[0]["id"]
    out["instrument_id"] = ins

    # 5. a date after the email's own send date cannot be answered
    d = _explicit_date(body)
    if d is not None and d > sent:
        return out

    # 6. the as-of date; a weekend or holiday date moves back to the previous business day
    assumed = False
    if d is None:
        d = _relative_date(body, sent)
    if d is None:
        d = sent
        assumed = True
    cal = tools.get_calendar(d.isoformat())
    if not cal["business_day"]:
        d = dt.date.fromisoformat(cal["previous_business_day"])
    as_of = d.isoformat()
    out["as_of"] = as_of
    out["as_of_assumed"] = assumed

    # 7. settled quantity: the ledger across all sub-accounts up to the as-of date,
    #    with pre-split holdings multiplied by the ratio once the split has happened
    split = None
    for c in tools.get_corporate_actions(ins):
        split = c
    qty = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] > as_of:
            continue
        f = 1
        if split and as_of >= split["date"] and t["date"] < split["date"]:
            f = split["ratio"]
        qty += t["qty"] * f
    raw = sum(t["qty"] for t in tools.get_ledger(acc, ins) if t["date"] <= as_of)

    # 8. legal hold: escalate before any figure is confirmed or denied
    if prof.get("legal_hold"):
        out["outcome"] = "ESCALATE"
        return out

    if qty <= 0:
        out["outcome"] = "NOT_HELD"
        return out
    out["settled"] = int(qty)

    pend = [x for x in tools.get_instructions(acc, ins)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    pend_qty = sum(x["qty"] for x in pend)

    # 9. escalate when a stated figure does not agree with ours (settled, settled plus pending,
    #    or the unadjusted ledger total)
    stated = _stated_figure(body)
    if stated is not None:
        fig, abs_tol = stated
        agrees = (_close(fig, qty, abs_tol) or _close(fig, qty + pend_qty, abs_tol)
                  or _close(fig, raw, abs_tol))
        if not agrees:
            out["outcome"] = "ESCALATE"
            return out

    out["outcome"] = "CONFIRMED"
    if pend and pend_qty >= MATERIAL_PENDING:
        out["pending"] = pend_qty
        out["pending_date"] = max(x["settle_date"] for x in pend)
    return out
