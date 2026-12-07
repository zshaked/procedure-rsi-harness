import re
import datetime as dt

PENDING_MIN = 1000  # operators report pending settlements only when material (observed 880 no, 1350 yes)

_MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}


def _strip_headers(body):
    return "\n".join(l for l in body.split("\n") if not re.match(r"\s*(From|Date|Sent|To):", l))


def _explicit_dates(body):
    b = _strip_headers(body)
    out = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", b):
        out.append((m.start(), m[1], m[2], m[3]))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", b):
        out.append((m.start(), m[3], m[1], m[2]))
    for m in re.finditer(r"\b(\d{1,2})[- ](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[- ,]+(\d{4})\b", b, re.I):
        out.append((m.start(), m[3], _MON[m[2][:3].lower()], m[1]))
    for m in re.finditer(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}),? (\d{4})\b", b, re.I):
        out.append((m.start(), m[3], _MON[m[1][:3].lower()], m[2]))
    res = []
    for pos, y, mo, d in sorted(out):
        try:
            res.append(dt.date(int(y), int(mo), int(d)))
        except ValueError:
            pass
    return res


def _business_day(tools, d):
    cal = tools.get_calendar(d.isoformat())
    return d if cal["business_day"] else dt.date.fromisoformat(cal["previous_business_day"])


def _as_of(tools, body, sent):
    s = dt.date.fromisoformat(sent)
    low = _strip_headers(body).lower()
    ex = _explicit_dates(body)
    if ex:
        d = ex[0]
    elif re.search(r"\btoday\b", low):
        d = s
    elif "yesterday" in low:
        d = s - dt.timedelta(days=1)
    elif re.search(r"month-end|month end|end of last month|last day of (the )?(last|previous) month|end of (the )?(last|previous) month", low):
        d = s.replace(day=1) - dt.timedelta(days=1)
    else:
        return _business_day(tools, s), True
    return _business_day(tools, d), False


def _claimed(body):
    m = re.search(r"(?:figure is|we show|records show|we have|our figure|we hold|shows)\s+([\d][\d,\.]*)\s*(k|mm|m)?\b", body, re.I)
    if not m:
        return None
    try:
        v = float(m[1].replace(",", ""))
    except ValueError:
        return None
    if m[2] and m[2].lower() == "k":
        v *= 1000
    elif m[2] and m[2].lower() in ("mm", "m"):
        v *= 1000000
    return v


def _dom(addr):
    return addr.split("@")[-1].lower()


def _unique_account(tools, req):
    txt = (req.get("mentions") or {}).get("account_text")
    cands = tools.search_accounts(txt) if txt else []
    return cands[0]["id"] if len(cands) == 1 else None


def _unique_instrument(tools, req):
    txt = (req.get("mentions") or {}).get("instrument_text")
    cands = tools.search_instruments(txt) if txt else []
    return cands[0]["id"] if len(cands) == 1 else None


def respond(request, tools):
    sent = request["sent"]
    sent_d = dt.date.fromisoformat(sent)
    out = {"outcome": None, "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    # 1. account must resolve uniquely
    acc = _unique_account(tools, request)
    if acc is None:
        out["outcome"] = "REQUEST_INFO"
        return out

    # 2. authorization for that account comes before instrument resolution
    contact = tools.get_contact(request["from"])
    prof = tools.get_client_profile(acc) or {}
    ents = [e for e in tools.get_entitlements(contact["contact_id"]) if e["account_id"] == acc] if contact else []
    live = [e for e in ents if (e["expires"] is None or e["expires"] >= sent) and e["level"] >= 2]
    if not contact or not live or _dom(request["from"]) not in (prof.get("domains") or []):
        out["outcome"] = "REQUEST_AUTHORIZATION"
        out["account_id"] = None
        return out

    # 3. instrument must resolve uniquely
    ins = _unique_instrument(tools, request)
    if ins is None:
        out["outcome"] = "REQUEST_INFO"
        return out
    out["account_id"], out["instrument_id"] = acc, ins

    # 4. date
    as_of, assumed = _as_of(tools, request["body"], sent)
    if as_of > sent_d:
        out["outcome"] = "REQUEST_INFO"
        out["account_id"], out["instrument_id"] = None, None
        return out
    out["as_of"], out["as_of_assumed"] = as_of.isoformat(), assumed
    iso = as_of.isoformat()

    if prof.get("legal_hold"):
        out["outcome"] = "ESCALATE"
        return out

    # 5. figure: ledger across all sub-accounts, split-adjusted
    total = 0
    splits = tools.get_corporate_actions(ins)
    for t in tools.get_ledger(acc, ins):
        if t["date"] > iso:
            continue
        q = t["qty"]
        for sp in splits:
            if sp["date"] <= iso and t["date"] < sp["date"]:
                q = q * sp["ratio"]
        total += q
    instr = tools.get_instructions(acc, ins)
    pend = [x for x in instr if x["status"] == "matched" and x["settle_date"] > iso]

    if total <= 0:
        out["outcome"] = "NOT_HELD"
        return out

    claim = _claimed(request["body"])
    pend_total = sum(x["qty"] for x in pend)
    raw_total = sum(t["qty"] for t in tools.get_ledger(acc, ins) if t["date"] <= iso)
    matches = [total, total + pend_total, raw_total, raw_total + pend_total]
    if claim is not None and all(abs(claim - m) >= 0.5 for m in matches):
        out["outcome"] = "ESCALATE"
        return out

    out["outcome"] = "CONFIRMED"
    out["settled"] = total
    if pend and pend_total >= PENDING_MIN:
        out["pending"] = pend_total
        out["pending_date"] = max(x["settle_date"] for x in pend)
    return out
