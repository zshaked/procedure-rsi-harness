import re
import datetime as dt

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
MONTH_RE = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"


def _mon(s):
    return MONTHS[s[:3].lower()]


def _iso(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _strip_headers(body):
    keep = []
    for line in body.splitlines():
        if re.match(r"^\s*(From|Date|Subject|To|Cc):", line):
            continue
        if line.strip().startswith("---------- Forwarded"):
            continue
        keep.append(line)
    return "\n".join(keep)


def _explicit_dates(text):
    found = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        found.append((m.start(), _iso(m.group(1), m.group(2), m.group(3))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        found.append((m.start(), _iso(m.group(3), m.group(1), m.group(2))))
    for m in re.finditer(r"\b(\d{1,2})[- ](%s)[a-z]*[- ,]+(\d{4})\b" % MONTH_RE, text, re.I):
        found.append((m.start(), _iso(m.group(3), _mon(m.group(2)), m.group(1))))
    for m in re.finditer(r"\b(%s)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b" % MONTH_RE, text, re.I):
        found.append((m.start(), _iso(m.group(3), _mon(m.group(1)), m.group(2))))
    found = [f for f in found if f[1]]
    found.sort()
    return [d for _, d in found]


def _prev_month_end(sent):
    first = sent.replace(day=1)
    return first - dt.timedelta(days=1)


def _as_of(text, sent, tools):
    low = text.lower()
    dates = _explicit_dates(text)
    if dates:
        return dates[0], False
    if re.search(r"\byesterday\b", low):
        return (sent - dt.timedelta(days=1)).isoformat(), False
    if re.search(r"(month-end|month end|end of (the )?(last )?month|last day of (the )?(last )?month|end of last month)", low):
        return _prev_month_end(sent).isoformat(), False
    return None, False


FIG_RE = re.compile(r"(?:figure is|records show|we show|shows?|we have|on our books|we hold|our figure)\s*(?:of\s+|about\s+)?([\d][\d,]*(?:\.\d+)?\s*(?:k|mm)?)(?![\w-])", re.I)


def _requester_figure(body):
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b", " ", body)
    text = re.sub(r"\b\d{1,2}\s+%s\s+\d{4}\b|\b%s\s+\d{1,2},?\s+\d{4}\b|\b\d{1,2}-%s-\d{4}\b" % (MONTH_RE, MONTH_RE, MONTH_RE), " ", text, flags=re.I)
    m = FIG_RE.search(text)
    if not m:
        return None
    s = m.group(1).replace(",", "").strip().lower()
    mult = 1
    if s.endswith("mm"):
        mult, s = 1000000, s[:-2]
    elif s.endswith("k"):
        mult, s = 1000, s[:-1]
    try:
        return float(s.strip()) * mult
    except ValueError:
        return None


TOLERANCE = 0.05


def _business(d, tools):
    return tools.get_calendar(d)["business_day"]


def respond(request, tools):
    body = _strip_headers(request.get("body") or "")
    sent = dt.date.fromisoformat(request["sent"])
    m = request.get("mentions") or {}
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    contact = tools.get_contact(request["from"].lower())
    if not contact:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    acct_txt = (m.get("account_text") or "").strip()
    ins_txt = (m.get("instrument_text") or "").strip()
    if not acct_txt or not ins_txt:
        return out
    accts = tools.search_accounts(acct_txt)
    if len(accts) != 1:
        return out
    acc = accts[0]["id"]
    insts = tools.search_instruments(ins_txt)
    if len(insts) != 1:
        return out
    ins = insts[0]["id"]
    out["account_id"], out["instrument_id"] = acc, ins

    # authorization: entitled at level 3 or above, not expired, sender domain on the client profile
    prof = tools.get_client_profile(acc) or {}
    dom = request["from"].lower().split("@")[-1]
    ents = [e for e in tools.get_entitlements(contact["contact_id"])
            if e["account_id"] == acc and e["level"] >= 3 and e["expires"] >= request["sent"]]
    if not ents or dom not in [d.lower() for d in prof.get("domains", [])]:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        out["account_id"] = out["instrument_id"] = None
        return out

    as_of, assumed = _as_of(body, sent, tools)
    if not as_of or not _business(as_of, tools):
        out["outcome"] = "REQUEST_INFO"
        out["account_id"] = out["instrument_id"] = None
        return out
    out["as_of"], out["as_of_assumed"] = as_of, assumed

    if prof.get("legal_hold") or prof.get("no_email_confirm"):
        out["outcome"] = "ESCALATE"
        out["as_of"], out["as_of_assumed"] = None, False
        return out

    # settled: ledger across all sub-accounts up to as_of, adjusted for splits effective on or before as_of
    splits = [s for s in tools.get_corporate_actions(ins) if s["date"] <= as_of]
    settled = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] <= as_of:
            q = t["qty"]
            for s in splits:
                if t["date"] < s["date"]:
                    q *= s["ratio"]
            settled += q
    pend = [x for x in tools.get_instructions(acc, ins)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    pending = sum(x["qty"] for x in pend) if pend else None
    pending_date = max(x["settle_date"] for x in pend) if pend else None

    fig = _requester_figure(body)
    if fig is not None and settled:
        if abs(fig - settled) / abs(settled) > TOLERANCE:
            out["outcome"] = "ESCALATE"
            out["as_of"], out["as_of_assumed"] = None, False
            return out
    if settled == 0 and not pend:
        out["outcome"] = "NOT_HELD"
        return out
    out["outcome"] = "CONFIRMED"
    out["settled"] = int(settled)
    out["pending"] = pending
    out["pending_date"] = pending_date
    return out
