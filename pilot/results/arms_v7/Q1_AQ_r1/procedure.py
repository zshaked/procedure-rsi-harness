import datetime as dt
import re

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
FREE_MAIL = {"gmail.com", "yahoo.com", "proton.me", "outlook.com", "hotmail.com"}
TOL = 0.05
SIZE_ESC = 1_000_000


def _mon(s):
    return MONTHS.get(s[:3].lower())


def _strip_headers(body):
    # drop forwarded-message header lines such as "Date: 2026-04-07" and "From: ..."
    return re.sub(r"(?m)^(Date|From):.*$", "", body)


def _explicit_dates(body):
    out = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", body):
        out.append((m.start(), _safe(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", body):
        out.append((m.start(), _safe(int(m[3]), int(m[1]), int(m[2]))))
    for m in re.finditer(r"\b(\d{1,2})[- ]([A-Za-z]{3,9})[- ,]+(\d{4})\b", body):
        mo = _mon(m[2])
        if mo:
            out.append((m.start(), _safe(int(m[3]), mo, int(m[1]))))
    for m in re.finditer(r"\b([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})\b", body):
        mo = _mon(m[1])
        if mo:
            out.append((m.start(), _safe(int(m[3]), mo, int(m[2]))))
    return [d for _, d in sorted(out, key=lambda t: t[0]) if d]


def _safe(y, m, d):
    try:
        return dt.date(y, m, d).isoformat()
    except ValueError:
        return None


def _month_end_prev(sent):
    first = sent.replace(day=1)
    return first - dt.timedelta(days=1)


def _as_of(body, sent_s):
    """Return (as_of ISO or None, assumed bool)."""
    sent = dt.date.fromisoformat(sent_s)
    b = _strip_headers(body)
    ex = _explicit_dates(b)
    if ex:
        return ex[0], False
    low = b.lower()
    if re.search(r"last day of last month|end of last month|month-end|month end", low):
        return _month_end_prev(sent).isoformat(), False
    if re.search(r"\byesterday\b", low):
        return (sent - dt.timedelta(days=1)).isoformat(), False
    return None, False


def _claimed_qty(body):
    b = _strip_headers(body)
    b = re.sub(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b", " ", b)
    b = re.sub(r"(ACC|SA)-\d+", " ", b)
    b = re.sub(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}[- ][A-Za-z]{3,9}[- ]\d{4}"
               r"|[A-Za-z]{3,9}\.? \d{1,2},? \d{4}", " ", b)
    for m in re.finditer(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?\s*(?:k|mm|m)\b|\d{3,})(?!\w)",
                         b, re.I):
        s = m[1].replace(",", "").strip().lower()
        mult = 1
        if s.endswith("mm"):
            mult, s = 1_000_000, s[:-2]
        elif s.endswith("m"):
            mult, s = 1_000_000, s[:-1]
        elif s.endswith("k"):
            mult, s = 1000, s[:-1]
        try:
            return round(float(s) * mult)
        except ValueError:
            continue
    return None


def _resolve_account(tools, text, contact_id, ents_all):
    if not text:
        return None
    hits = tools.search_accounts(text)
    if len(hits) == 1:
        return hits[0]["id"]
    return None


def _ledger_qty(tools, aid, iid, as_of):
    sp = tools.get_corporate_actions(iid)
    tot = 0
    for t in tools.get_ledger(aid, iid):
        if t["date"] <= as_of:
            q = t["qty"]
            for s in sp:
                if t["date"] < s["date"] and as_of >= s["date"]:
                    q = q * s["ratio"]
            tot += q
    return tot


def _pending(tools, aid, iid, as_of):
    rows = [x for x in tools.get_instructions(aid, iid)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    if not rows:
        return None, None
    return sum(x["qty"] for x in rows), max(x["settle_date"] for x in rows)


def _business_day(tools, d):
    return bool(tools.get_calendar(d)["business_day"])


def _blank(outcome):
    return {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}


def respond(request, tools):
    sent = request["sent"]
    frm = request["from"].strip().lower()
    mentions = request.get("mentions") or {}
    body = request.get("body") or ""

    contact = tools.get_contact(frm)
    ents_all = tools.get_entitlements(contact["contact_id"]) if contact else []

    aid = _resolve_account(tools, mentions.get("account_text"),
                           contact["contact_id"] if contact else None, ents_all)
    if aid is None:
        return _blank("REQUEST_INFO")

    # authorization: level-3 entitlement not expired, sender domain on the client profile
    prof = tools.get_client_profile(aid) or {"domains": [], "legal_hold": False}
    dom = frm.split("@")[-1] in [d.lower() for d in prof.get("domains", [])]
    valid = any(e["account_id"] == aid and e["level"] == 3 and e["expires"] >= sent
                for e in ents_all)
    if not (contact and valid and dom):
        out = _blank("REQUEST_AUTHORIZATION")
        return out

    iid = None
    it = mentions.get("instrument_text")
    if it:
        ins = tools.search_instruments(it)
        if len(ins) == 1:
            iid = ins[0]["id"]
    if iid is None:
        return _blank("REQUEST_INFO")

    as_of, _ = _as_of(body, sent)
    if as_of is None or as_of > sent or not _business_day(tools, as_of):
        return _blank("REQUEST_INFO")

    res = _blank("CONFIRMED")
    res.update(account_id=aid, instrument_id=iid, as_of=as_of, as_of_assumed=False)
    qty = _ledger_qty(tools, aid, iid, as_of)
    if prof.get("legal_hold") or qty >= SIZE_ESC:
        res.update(outcome="ESCALATE", as_of=None)
        return res
    if qty <= 0:
        res["outcome"] = "NOT_HELD"
        return res
    claim = _claimed_qty(body)
    if claim is not None and abs(claim - qty) / qty > TOL:
        res.update(outcome="ESCALATE", as_of=None)
        return res
    p, pd = _pending(tools, aid, iid, as_of)
    res.update(settled=qty, pending=p, pending_date=pd)
    return res
