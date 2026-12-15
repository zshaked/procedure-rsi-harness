"""Operations desk procedure: confirm a client's holding of a security."""
import datetime as dt
import re

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MON_RE = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
          r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
WD_RE = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
CLAIM_TOL = 0.05


def _mon(s):
    return MONTHS.get(s[:3].lower())


def _iso(y, m, d):
    try:
        return dt.date(y, m, d).isoformat()
    except (TypeError, ValueError):
        return None


def _explicit_dates(body):
    """Calendar dates written in the body, in text order, ignoring forwarded 'Date:' headers."""
    found = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", body):
        found.append((m.start(), _iso(int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", body):
        found.append((m.start(), _iso(int(m.group(3)), int(m.group(1)), int(m.group(2)))))
    for m in re.finditer(WD_RE + r"\b(\d{1,2})(?:st|nd|rd|th)?[- ]" + MON_RE + r"[- ,]+(\d{4})\b", body, re.I):
        found.append((m.start(), _iso(int(m.group(3)), _mon(m.group(2)), int(m.group(1)))))
    for m in re.finditer(WD_RE + MON_RE + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", body, re.I):
        found.append((m.start(), _iso(int(m.group(3)), _mon(m.group(1)), int(m.group(2)))))
    out = []
    for pos, iso in sorted(found):
        if iso is None:
            continue
        before = body[max(0, pos - 8):pos]
        if re.search(r"Date:\s*$", before, re.I):
            continue
        out.append(iso)
    return out


def _as_of(body, sent):
    """Return (as_of ISO or None, assumed flag, has_relative_date)."""
    s = dt.date.fromisoformat(sent)
    explicit = _explicit_dates(body)
    if explicit:
        return explicit[0], False
    if re.search(r"\byesterday\b", body, re.I):
        return (s - dt.timedelta(days=1)).isoformat(), False
    if re.search(r"month-end|month end|end of (?:last )?month|last day of (?:last )?month", body, re.I):
        return (s.replace(day=1) - dt.timedelta(days=1)).isoformat(), False
    if re.search(r"\btoday\b", body, re.I):
        return s.isoformat(), False
    return s.isoformat(), True


def _claim(body):
    """Figure the client quotes for the position, or None."""
    pat = (r"(?:show|shows|have|figure is|figure of|records show|our books show|we hold|holds)\s+"
           r"(\d[\d,]*(?:\.\d+)?(?:\s*k|\s*mm)?)\b")
    m = re.search(pat, body, re.I)
    if not m:
        return None
    s = m.group(1).replace(",", "").replace(" ", "").lower()
    mult = 1
    if s.endswith("mm"):
        mult, s = 1_000_000, s[:-2]
    elif s.endswith("k"):
        mult, s = 1_000, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def _resolve_account(req, tools):
    texts = []
    mt = (req.get("mentions") or {}).get("account_text")
    if mt:
        texts.append(mt)
    for m in re.finditer(r"\b(ACC-\d+|SA-\d+)\b", req.get("body", ""), re.I):
        texts.append(m.group(1))
    for t in texts:
        hits = tools.search_accounts(t)
        if len(hits) == 1:
            return hits[0]["id"]
    return None


def _resolve_instrument(req, tools):
    texts = []
    mt = (req.get("mentions") or {}).get("instrument_text")
    if mt:
        texts.append(mt)
    for m in re.finditer(r"\b(US[A-Z0-9]{10})\b", req.get("body", "")):
        texts.append(m.group(1))
    for t in texts:
        hits = tools.search_instruments(t)
        if len(hits) == 1:
            return hits[0]["id"]
    return None


def _ledger_qty(account_id, instrument_id, as_of, tools):
    splits = tools.get_corporate_actions(instrument_id)
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"] <= as_of:
                q = q * s["ratio"]
        total += q
    return total


def respond(request, tools):
    sent = request["sent"]
    body = request.get("body", "")
    # Pending settlements are not emitted: the desk reports them in only ~7% of confirmations and
    # no feature of the archive separates those cases, so pending and pending_date stay None.
    out = {"outcome": None, "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    contact = tools.get_contact(request["from"])
    if contact is None:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    acc = _resolve_account(request, tools)
    if acc is None:
        named = bool((request.get("mentions") or {}).get("account_text"))
        ents_all = tools.get_entitlements(contact["contact_id"])
        if not named and len(ents_all) == 1:
            acc = ents_all[0]["account_id"]
        else:
            out["outcome"] = "REQUEST_INFO"
            return out
    out["account_id"] = acc

    ents = [e for e in tools.get_entitlements(contact["contact_id"]) if e["account_id"] == acc]
    if not ents or ents[0]["level"] != 3 or ents[0]["expires"] < sent:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    profile = tools.get_client_profile(acc) or {}
    if profile.get("no_email_confirm"):
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    inst = _resolve_instrument(request, tools)
    if inst is None:
        out["outcome"] = "REQUEST_INFO"
        return out
    out["instrument_id"] = inst

    as_of, assumed = _as_of(body, sent)
    out["as_of"], out["as_of_assumed"] = as_of, assumed
    cal = tools.get_calendar(as_of)
    if not cal["business_day"] or as_of > sent:
        out["outcome"] = "REQUEST_INFO"
        return out

    qty = _ledger_qty(acc, inst, as_of, tools)
    if qty <= 0:
        out["outcome"] = "NOT_HELD"
        return out
    claim = _claim(body)
    if claim is not None and abs(claim - qty) / qty > CLAIM_TOL:
        out["outcome"] = "ESCALATE"
        return out

    out["outcome"] = "CONFIRMED"
    out["settled"] = int(qty)
    return out
