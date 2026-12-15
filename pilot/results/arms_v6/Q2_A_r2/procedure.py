"""Procedure for the operations desk (archive-only arm). Deterministic, stdlib only."""
import datetime as dt
import re

MONTHS = {m: i + 1 for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
MON_RE = (r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?'
          r'|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)')
TOL = 0.5        # absolute tolerance (units) between the client's stated figure and ours
PEND_MIN = 1000  # pending settlements are reported only when material


def _iso(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _strip_forward_headers(body):
    # a forwarded message's "Date:" line is the forwarding date, not the requested date
    return "\n".join(l for l in body.split("\n")
                     if not re.match(r'^\s*Date:\s*\d{4}-\d{2}-\d{2}\s*$', l))


def _prev_bd_or_self(d, tools):
    cal = tools.get_calendar(d.isoformat())
    if cal["business_day"]:
        return d
    return dt.date.fromisoformat(cal["previous_business_day"])


def _parse_date(body, sent):
    """Requested date as a date, or None when absent or ambiguous. Relative phrases use the sent date."""
    b = _strip_forward_headers(body)
    s = dt.date.fromisoformat(sent)
    bl = b.lower()
    if re.search(r'\byesterday\b', bl):
        return s - dt.timedelta(days=1)
    if re.search(r'\btoday\b', bl):
        return s
    if re.search(r'end of (the )?last month|last day of (the )?last month|month-end|month end', bl):
        return s.replace(day=1) - dt.timedelta(days=1)
    found = []
    for m in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b', b):
        found.append(_iso(int(m[1]), int(m[2]), int(m[3])))
    for m in re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', b):
        found.append(_iso(int(m[3]), int(m[1]), int(m[2])))
    for m in re.finditer(r'\b(\d{1,2})[- ]' + MON_RE + r'\.?[- ,]+(\d{4})\b', b, re.I):
        found.append(_iso(int(m[3]), MONTHS[m[2][:3].lower()], int(m[1])))
    for m in re.finditer(r'\b' + MON_RE + r'\.?\s+(\d{1,2}),?\s+(\d{4})\b', b, re.I):
        found.append(_iso(int(m[3]), MONTHS[m[1][:3].lower()], int(m[2])))
    found = sorted(set(d for d in found if d))
    if len(found) == 1:
        return found[0]
    return None


def _stated_figure(body):
    """Client's own figure, if the email gives one ("we show 32,423", "our figure is 6,514")."""
    b = re.sub(r'[A-Z]{2,}-?\d+|\b[A-Z]{2}[A-Z0-9]{9}\d\b|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}'
               r'|\d{1,2}[- ][A-Za-z]{3}[a-z]*[- ]\d{4}', ' ', body)
    m = re.search(r'(show|figure|have|records|books|reference)[^.\n]{0,40}?(\d[\d,\.]*\s?(?:k|mm|m)?)',
                  b, re.I)
    if not m:
        return None
    s = m.group(2).replace(',', '').strip().lower()
    mult = 1.0
    if s.endswith('mm') or s.endswith('m'):
        mult, s = 1e6, s.rstrip('m').strip()
    elif s.endswith('k'):
        mult, s = 1e3, s[:-1].strip()
    try:
        return float(s) * mult
    except ValueError:
        return None


_ACC_CACHE = {}


def _all_accounts(tools):
    if "all" not in _ACC_CACHE:
        found = []
        for n in range(10000, 11000):
            a = tools.get_account("ACC-%05d" % n)
            if a:
                found.append(a)
        _ACC_CACHE["all"] = found
    return _ACC_CACHE["all"]


def _word_in(text, phrase, case_sensitive=False):
    flags = 0 if case_sensitive else re.I
    return re.search(r'(?<![A-Za-z0-9])' + re.escape(phrase) + r'(?![A-Za-z0-9])', text, flags) is not None


def _accounts_in_body(body, tools):
    hits = []
    for a in _all_accounts(tools):
        forms = [(a["id"], True), (a["short_name"], True), (a["name"], False)] + \
                [(s, True) for s in a["sub_accounts"]]
        if any(f and _word_in(body, f, cs) for f, cs in forms):
            hits.append(a["id"])
    return sorted(set(hits))


def _resolve_instrument(req, tools):
    m = req.get("mentions") or {}
    txt = m.get("instrument_text")
    if txt:
        hits = tools.search_instruments(txt)
        if len(hits) == 1:
            return hits[0]["id"]
        return None
    body = req.get("body") or ""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9.&'-]*", body)
    cands = set(words)
    for k in (2, 3):
        for i in range(len(words) - k + 1):
            cands.add(" ".join(words[i:i + k]))
    hits = set()
    for c in cands:
        if len(c) < 2:
            continue
        for h in tools.search_instruments(c):
            hits.add(h["id"])
    if len(hits) == 1:
        return hits.pop()
    return None


def _split_adjusted_qty(tools, account_id, instrument_id, as_of):
    splits = [s for s in tools.get_corporate_actions(instrument_id) if s["date"] <= as_of]
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"]:
                q *= s["ratio"]
        total += q
    return total


def _sender_account(request, tools):
    """Account the request is about: (account_id or None, ambiguous flag)."""
    m = request.get("mentions") or {}
    txt = m.get("account_text")
    if txt:
        hits = tools.search_accounts(txt)
        if len(hits) == 1:
            return hits[0]["id"], False
        if len(hits) > 1:
            return None, True
        return None, False
    body_hits = _accounts_in_body(request.get("body") or "", tools)
    if len(body_hits) == 1:
        return body_hits[0], False
    if len(body_hits) > 1:
        return None, True
    return None, False


def respond(request, tools):
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}
    sent = request["sent"]
    body = request.get("body") or ""
    contact = tools.get_contact(request["from"])
    if contact is None:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out
    ents_all = [e for e in tools.get_entitlements(contact["contact_id"]) if e["expires"] >= sent]
    account_id, _ambiguous = _sender_account(request, tools)
    if account_id is None:
        out["outcome"] = "REQUEST_INFO"
        return out

    # authorization (account level, sender domain, no-email-confirm)
    profile = tools.get_client_profile(account_id) or {}
    domain = request["from"].split("@")[-1].lower()
    ents = [e for e in ents_all if e["account_id"] == account_id]
    level = max([e["level"] for e in ents], default=0)
    authorised = (level >= 2 and domain in profile.get("domains", [])
                  and not profile.get("no_email_confirm"))
    if not authorised:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out
    out["account_id"] = account_id

    instrument_id = _resolve_instrument(request, tools)
    if instrument_id is None:
        out["outcome"] = "REQUEST_INFO"
        return out
    out["instrument_id"] = instrument_id

    d = _parse_date(body, sent)
    if d is not None and d.isoformat() > sent:
        out["outcome"] = "REQUEST_INFO"
        out["account_id"] = out["instrument_id"] = None
        return out
    if d is None:
        as_of = _prev_bd_or_self(dt.date.fromisoformat(sent), tools)
        out["as_of_assumed"] = True
    else:
        as_of = _prev_bd_or_self(d, tools)
    out["as_of"] = as_of.isoformat()

    if profile.get("legal_hold"):
        out["outcome"] = "ESCALATE"
        out["as_of"] = None
        out["as_of_assumed"] = False
        return out

    qty = _split_adjusted_qty(tools, account_id, instrument_id, as_of.isoformat())
    if qty <= 0:
        out["outcome"] = "NOT_HELD"
        return out
    fut = [x for x in tools.get_instructions(account_id, instrument_id)
           if x["status"] == "matched" and x["settle_date"] > as_of.isoformat()]
    pend_all = sum(x["qty"] for x in fut)
    stated = _stated_figure(body)
    if stated is not None:
        tol = TOL
        counts_pending = bool(fut) and abs(stated - (qty + pend_all)) <= tol
        settled_only = abs(stated - qty) <= tol
        if not counts_pending and not (settled_only and not fut):
            out["outcome"] = "ESCALATE"
            out["settled"] = None
            out["as_of"] = None
            out["as_of_assumed"] = False
            return out
    out["outcome"] = "CONFIRMED"
    out["settled"] = int(qty)
    if fut and pend_all >= PEND_MIN:
        out["pending"] = int(pend_all)
        out["pending_date"] = max(x["settle_date"] for x in fut)
    return out
