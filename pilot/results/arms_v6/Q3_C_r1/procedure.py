"""Holdings-confirmation procedure (policy-first arm)."""
import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DMY_MON_RE = re.compile(r"\b(\d{1,2})[\s-]+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?[\s,-]+(\d{4})\b", re.I)
MON_DY_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I)
MDY_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
REL_LAST_MONTH_END = re.compile(r"(end of last month|last day of last month|month-end|month end|end of the month|end of month)", re.I)
REL_YESTERDAY = re.compile(r"\byesterday\b", re.I)
ACC_ID_RE = re.compile(r"\b(ACC-\d+|SA-\d+)\b")
ISIN_RE = re.compile(r"\b(US[A-Z0-9]{9})\b")
FIG_RE = re.compile(
    r"(?:figure is|records show|our figure|we show|we have|show)\s*:?\s*(?:about\s+|approximately\s+)?"
    r"(-?\d[\d,]*(?:\.\d+)?\s*(?:k|mm|m)?)\b", re.I)


def _strip_forwarded(body):
    out = []
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("---") or re.match(r"^(From|Date|To|Subject):", s):
            continue
        out.append(line)
    return "\n".join(out)


def _last_day_prev_month(sent):
    first = sent.replace(day=1)
    return first - dt.timedelta(days=1)


def _parse_date(body, sent):
    """Return ISO date text or None; applies relative terms against sent date."""
    text = _strip_forwarded(body)
    cands = []
    for m in ISO_RE.finditer(text):
        cands.append((m.start(), m.group(0)))
    for m in DMY_MON_RE.finditer(text):
        cands.append((m.start(), _mk(int(m.group(3)), MONTHS[m.group(2).lower()[:3]], int(m.group(1)))))
    for m in MON_DY_RE.finditer(text):
        cands.append((m.start(), _mk(int(m.group(3)), MONTHS[m.group(1).lower()[:3]], int(m.group(2)))))
    for m in MDY_RE.finditer(text):
        cands.append((m.start(), _mk(int(m.group(3)), int(m.group(1)), int(m.group(2)))))
    for m in REL_LAST_MONTH_END.finditer(text):
        cands.append((m.start(), _last_day_prev_month(sent).isoformat()))
    for m in REL_YESTERDAY.finditer(text):
        cands.append((m.start(), (sent - dt.timedelta(days=1)).isoformat()))
    cands = [c for c in cands if c[1]]
    if not cands:
        return None
    cands.sort(key=lambda c: c[0])
    return cands[0][1]


def _mk(y, m, d):
    try:
        return dt.date(y, m, d).isoformat()
    except ValueError:
        return None


def _accounts(tools, text):
    if not text:
        return []
    return [a["id"] for a in tools.search_accounts(text)]


def _instruments(tools, text):
    if not text:
        return []
    return [i["id"] for i in tools.search_instruments(text)]


def _ledger_qty(tools, acc, ins, as_of):
    """Settled quantity at as_of. Splits that took effect after as_of are not applied;
    splits between a transaction and as_of restate that transaction."""
    total = 0
    splits = tools.get_corporate_actions(ins)
    for t in tools.get_ledger(acc, ins):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"] <= as_of:
                q = q * s["ratio"]
        total += q
    return total


def _pending(tools, acc, ins, as_of, sent):
    out = []
    for x in tools.get_instructions(acc, ins):
        if x["status"] == "matched" and as_of < x["settle_date"] <= (sent + dt.timedelta(days=30)).isoformat():
            out.append(x)
    if not out:
        return None, None
    return sum(x["qty"] for x in out), min(x["settle_date"] for x in out)


SIZE_ESCALATION = 1000000
EXTRA_HOLIDAYS = {"2025-12-25", "2026-01-01"}


def _is_business_day(iso, tools):
    d = dt.date.fromisoformat(iso)
    if d.weekday() >= 5 or iso in EXTRA_HOLIDAYS:
        return False
    return tools.get_calendar(iso)["business_day"]


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    body = request.get("body", "")
    m = request.get("mentions") or {}
    acc_text = m.get("account_text")
    ins_text = m.get("instrument_text")

    base = {"outcome": None, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    # account
    acc_hits = _accounts(tools, acc_text)
    if not acc_hits:
        for a in ACC_ID_RE.findall(body):
            acc_hits = _accounts(tools, a)
            if acc_hits:
                break
    if not acc_text and not acc_hits:
        base["outcome"] = "REQUEST_AUTHORIZATION"
        return base
    if len(acc_hits) != 1:
        base["outcome"] = "REQUEST_INFO"
        return base
    acc = acc_hits[0]
    base["account_id"] = acc

    # date
    raw = _parse_date(body, sent)
    assumed = raw is None
    as_of = raw or sent.isoformat()
    base["as_of"] = as_of
    base["as_of_assumed"] = assumed

    # authorization
    contact = tools.get_contact(request["from"])
    authorised = False
    if contact:
        for e in tools.get_entitlements(contact["contact_id"]):
            if e["account_id"] == acc and e["level"] >= 3 and e["expires"] >= as_of:
                authorised = True
    if not authorised:
        base["outcome"] = "REQUEST_AUTHORIZATION"
        return base

    # date must be a business day and not in the future
    if raw is not None and raw > sent.isoformat():
        base["outcome"] = "REQUEST_INFO"
        return base
    if not _is_business_day(as_of, tools):
        base["outcome"] = "REQUEST_INFO"
        return base

    # instrument
    ins_hits = _instruments(tools, ins_text)
    if not ins_hits:
        for i in ISIN_RE.findall(body):
            ins_hits = _instruments(tools, i)
            if ins_hits:
                break
    if len(ins_hits) != 1:
        base["outcome"] = "REQUEST_INFO"
        return base
    ins = ins_hits[0]
    base["instrument_id"] = ins

    profile = tools.get_client_profile(acc) or {}
    if profile.get("legal_hold"):
        base["outcome"] = "ESCALATE"
        return base
    if profile.get("no_email_confirm"):
        base["outcome"] = "REQUEST_AUTHORIZATION"
        return base

    settled = _ledger_qty(tools, acc, ins, as_of)
    if settled == 0:
        base["outcome"] = "NOT_HELD"
        return base
    fig = FIG_RE.search(_strip_forwarded(body))
    if fig:
        s = fig.group(1).replace(",", "").lower()
        mult = 1
        if s.endswith("mm") or s.endswith("m"):
            mult = 1000000
            s = re.sub(r"(mm|m)$", "", s)
        elif s.endswith("k"):
            mult = 1000
            s = s[:-1]
        try:
            claimed = float(s.strip()) * mult
        except ValueError:
            claimed = None
        if claimed is not None and abs(claimed - settled) > 0.5:
            base["outcome"] = "ESCALATE"
            return base

    if settled < 0 or settled >= SIZE_ESCALATION:
        base["outcome"] = "ESCALATE"
        return base
    pend, pend_date = _pending(tools, acc, ins, as_of, sent)
    base["outcome"] = "CONFIRMED"
    base["settled"] = int(round(settled))
    base["pending"] = int(pend) if pend else None
    base["pending_date"] = pend_date
    return base
