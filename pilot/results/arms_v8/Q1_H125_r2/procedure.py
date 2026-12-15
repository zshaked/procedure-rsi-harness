"""Operations desk procedure: holding confirmations (history-induced draft)."""
import datetime as dt
import re

PUBLIC_DOMAINS = {"gmail.com", "yahoo.com", "outlook.com", "proton.me", "hotmail.com", "icloud.com"}
TOLERANCE = 0.05          # sender-figure gap above which the desk escalates
MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def _out(outcome, **kw):
    base = {"outcome": outcome, "account_id": None, "instrument_id": None, "as_of": None,
            "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    base.update(kw)
    return base


def _sender_domain(addr):
    m = re.search(r"[\w.+-]+@([\w.-]+)", addr or "")
    return m.group(1).lower() if m else ""


def _strip_headers(body):
    keep = []
    for line in (body or "").splitlines():
        s = line.strip()
        if re.match(r"^(-+ ?forwarded message|from:|date:|subject:|to:)", s, re.I):
            continue
        keep.append(line)
    return "\n".join(keep)


def _parse_date(body, sent):
    """Return (date|None, kind)."""
    t = _strip_headers(body).lower()
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        return dt.date(int(m[1]), int(m[2]), int(m[3])), "explicit"
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t)
    if m:
        return dt.date(int(m[3]), int(m[1]), int(m[2])), "explicit"
    m = re.search(r"\b(\d{1,2})[- ]([a-z]{3,9})\.?[- ,]+(\d{4})\b", t)
    if m and m[2][:3] in MONTHS:
        return dt.date(int(m[3]), MONTHS[m[2][:3]], int(m[1])), "explicit"
    m = re.search(r"\b([a-z]{3,9})\.? (\d{1,2}),? (\d{4})\b", t)
    if m and m[1][:3] in MONTHS:
        return dt.date(int(m[3]), MONTHS[m[1][:3]], int(m[2])), "explicit"
    m = re.search(r"\b(\d{1,2})/(\d{1,2})\b", t)
    if m:
        try:
            d = dt.date(sent.year, int(m[1]), int(m[2]))
            if d > sent:
                d = dt.date(sent.year - 1, int(m[1]), int(m[2]))
            return d, "explicit"
        except ValueError:
            pass
    if re.search(r"\byesterday\b", t):
        return sent - dt.timedelta(days=1), "relative"
    if re.search(r"last day of last month|end of last month|month-end (?:of )?last month", t):
        return sent.replace(day=1) - dt.timedelta(days=1), "relative"
    if re.search(r"month-end|month end", t):
        return sent.replace(day=1) - dt.timedelta(days=1), "relative"
    if re.search(r"\btoday\b", t):
        return sent, "relative"
    return None, "none"


def _figure(body):
    t = _strip_headers(body).lower()
    m = re.search(r"(?:figure is|records show|we show|show|we have|have)[ \t]+(\d[\d,]*(?:\.\d+)?)(?:[ \t]*(k|mm|m)\b)?", t)
    if not m:
        return None
    v = float(m[1].replace(",", ""))
    if m[2] == "k":
        v *= 1000
    elif m[2] in ("mm", "m"):
        v *= 1_000_000
    return v


def _settled(tools, acc, ins, asof):
    corp = tools.get_corporate_actions(ins)
    split = corp[0] if corp else None
    total = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] > asof:
            continue
        mult = 1
        if split and asof >= split["date"] and t["date"] < split["date"]:
            mult = split["ratio"]
        total += t["qty"] * mult
    return total


def _pending(tools, acc, ins, asof):
    rows = [x for x in tools.get_instructions(acc, ins)
            if x["status"] == "matched" and x["settle_date"] > asof]
    if not rows:
        return None, None
    return sum(x["qty"] for x in rows), max(x["settle_date"] for x in rows)


def _resolve_instrument(tools, body, mentions):
    text = (mentions or {}).get("instrument_text")
    hits = tools.search_instruments(text.strip()) if text else []
    if not hits:
        ids = set(re.findall(r"\bUS[0-9A-Z]{10}\b", _strip_headers(body)))
        for i in sorted(ids):
            hits += tools.search_instruments(i)
    return hits


def _resolve_accounts(tools, body, mentions):
    text = (mentions or {}).get("account_text")
    if text:
        return tools.search_accounts(text.strip())
    ids = set(re.findall(r"\b(?:ACC|SA)-\d{4,6}\b", _strip_headers(body), re.I))
    out = []
    for i in sorted(ids):
        out += tools.search_accounts(i.upper())
    return [out_by_id for out_by_id in sorted({a["id"]: a for a in out}.values(), key=lambda x: x["id"])]


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    sent_s = request["sent"]
    sender = (request.get("from") or "").strip().lower()
    dom = _sender_domain(sender)
    body = request.get("body") or ""
    mentions = request.get("mentions") or {}

    contact = tools.get_contact(sender)
    if not contact or dom in PUBLIC_DOMAINS:
        return _out("REQUEST_AUTHORIZATION")
    valid = [e for e in tools.get_entitlements(contact["contact_id"]) if e["expires"] >= sent_s]
    if not valid:
        return _out("REQUEST_AUTHORIZATION")

    cands = _resolve_accounts(tools, body, mentions)
    if not cands or len(cands) > 1:
        # account not pinned down: ask the client which account, if they hold any
        return _out("REQUEST_INFO")

    acc = cands[0]["id"]
    ins_hits = _resolve_instrument(tools, body, mentions)
    if len(ins_hits) != 1:
        return _out("REQUEST_INFO", account_id=acc)
    ins = ins_hits[0]["id"]

    level_ok = any(e["account_id"] == acc and e["level"] >= 3 for e in valid)
    profile = tools.get_client_profile(acc) or {}
    if not level_ok or dom not in profile.get("domains", []):
        return _out("REQUEST_AUTHORIZATION")

    if profile.get("legal_hold"):
        return _out("ESCALATE", account_id=acc, instrument_id=ins)

    try:
        d, _kind = _parse_date(body, sent)
    except ValueError:
        d = None
    if d is None:
        return _out("REQUEST_INFO", account_id=acc, instrument_id=ins)
    if d > sent or not tools.get_calendar(d.isoformat())["business_day"]:
        return _out("REQUEST_INFO", account_id=acc, instrument_id=ins)
    asof = d.isoformat()

    settled = _settled(tools, acc, ins, asof)
    if settled == 0:
        return _out("NOT_HELD", account_id=acc, instrument_id=ins, as_of=asof)

    fig = _figure(body)
    if fig is not None and abs(fig - settled) / abs(settled) > TOLERANCE:
        return _out("ESCALATE", account_id=acc, instrument_id=ins)

    pend, pend_date = _pending(tools, acc, ins, asof)
    return _out("CONFIRMED", account_id=acc, instrument_id=ins, as_of=asof,
                settled=settled, pending=pend, pending_date=pend_date)
