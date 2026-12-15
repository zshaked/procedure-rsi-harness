import re
import datetime as dt

_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_NUM = r"(\d[\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b"
_FIG_RE = re.compile(r"(?:figure is|we show|our records show|records show|we have|you have|shows?|on our books|our books)[^.\n]*?" + _NUM, re.I)
_TOL = 0.05
_LIMIT = 1000000


def _mk(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _strip_headers(body):
    """Drop forwarded-message header lines so their Date: line is not read as the as-of date."""
    keep = []
    for line in body.splitlines():
        if re.match(r"\s*(-+\s*Forwarded message|From:|Date:|Subject:|To:|Cc:|Sent:)", line, re.I):
            continue
        keep.append(line)
    return "\n".join(keep)


def _parse_date(body, sent):
    """Return (iso_date or None, relative_flag)."""
    body = _strip_headers(body)
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", body)
    if m:
        return _mk(m.group(1), m.group(2), m.group(3)), False
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", body)
    if m:
        return _mk(m.group(3), m.group(1), m.group(2)), False
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[- ]" + _MON_RE + r"\.?[- ,]+(\d{4})\b", body, re.I)
    if m:
        return _mk(m.group(3), _MONTHS[m.group(2)[:3].lower()], m.group(1)), False
    m = re.search(r"\b" + _MON_RE + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", body, re.I)
    if m:
        return _mk(m.group(3), _MONTHS[m.group(1)[:3].lower()], m.group(2)), False
    s = dt.date.fromisoformat(sent)
    if re.search(r"\btoday\b", body, re.I):
        return s.isoformat(), True
    if re.search(r"\byesterday\b", body, re.I):
        return (s - dt.timedelta(days=1)).isoformat(), True
    if re.search(r"(last day of last month|end of last month|month-end|month end)", body, re.I):
        return (s.replace(day=1) - dt.timedelta(days=1)).isoformat(), True
    return None, False


def _resolve_account(req, tools):
    m = req.get("mentions") or {}
    cands = []
    if m.get("account_text"):
        cands = tools.search_accounts(m["account_text"])
    if len(cands) == 1:
        return cands[0]["id"]
    for tok in re.findall(r"\b(?:ACC|SA)-\d+\b", req.get("body", "")):
        c = tools.search_accounts(tok)
        if len(c) == 1:
            return c[0]["id"]
    return None


def _resolve_instrument(req, tools):
    m = req.get("mentions") or {}
    cands = []
    if m.get("instrument_text"):
        cands = tools.search_instruments(m["instrument_text"])
    if len(cands) == 1:
        return cands[0]["id"]
    for tok in re.findall(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b", req.get("body", "")):
        if tools.get_instrument(tok):
            return tok
    return None


def _domain_is_known(dom, tools):
    """True if the sender's domain is listed in some client profile (enumerated via the public tools)."""
    for a in tools.search_accounts(""):
        p = tools.get_client_profile(a["id"]) or {}
        if dom in [d.lower() for d in p.get("domains", [])]:
            return True
    return False


def _stated_figure(body):
    m = _FIG_RE.search(body)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    u = (m.group(2) or "").lower()
    if u == "k":
        v *= 1000
    elif u in ("mm", "m"):
        v *= 1000000
    return v


def _settled(tools, acc, ins, as_of):
    splits = tools.get_corporate_actions(ins)
    total = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] <= as_of:
            q = t["qty"]
            for sp in splits:
                if t["date"] < sp["date"] <= as_of:
                    q *= sp["ratio"]
            total += q
    return total


def respond(request, tools):
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    sent = request["sent"]
    body = request.get("body", "")
    frm = request["from"].lower()
    dom = frm.split("@")[-1]
    acc = _resolve_account(request, tools)
    ins = _resolve_instrument(request, tools)
    out.update(account_id=acc, instrument_id=ins)

    # authorization
    if acc is None:
        known = _domain_is_known(dom, tools)
        if not known:
            out["outcome"] = "REQUEST_AUTHORIZATION"
            out.update(account_id=None, instrument_id=None)
            return out
        return out  # REQUEST_INFO
    prof = tools.get_client_profile(acc) or {}
    contact = tools.get_contact(frm)
    as_of, rel = _parse_date(body, sent)
    ok = False
    if contact:
        for e in tools.get_entitlements(contact["contact_id"]):
            if e["account_id"] == acc and e["level"] >= 3 and e["expires"] >= sent:
                ok = True
    if ok and dom not in [d.lower() for d in prof.get("domains", [])]:
        ok = False
    if not ok:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        out.update(account_id=None, instrument_id=None)
        return out
    if ins is None:
        return out  # REQUEST_INFO
    if as_of is None or as_of > sent or not tools.get_calendar(as_of)["business_day"]:
        return out  # REQUEST_INFO: no usable date (missing, future-dated or not a business day)
    if prof.get("legal_hold"):
        out.update(outcome="ESCALATE", as_of=as_of, as_of_assumed=False)
        return out
    settled = _settled(tools, acc, ins, as_of)
    out.update(as_of=as_of, as_of_assumed=False)
    if settled <= 0:
        out["outcome"] = "NOT_HELD"
        return out
    stated = _stated_figure(body)
    if settled >= _LIMIT or (stated is not None and abs(stated - settled) / settled > _TOL):
        out["outcome"] = "ESCALATE"
        return out
    out.update(outcome="CONFIRMED", settled=settled)
    pend = [x for x in tools.get_instructions(acc, ins) if x["status"] == "matched" and x["settle_date"] > as_of]
    if pend:
        out.update(pending=sum(x["qty"] for x in pend), pending_date=max(x["settle_date"] for x in pend))
    return out
