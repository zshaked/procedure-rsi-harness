"""Procedure induced from the desk's history (revised after feedback review).

Order of checks:
  contact -> account
      named & unique: that account
      named & ambiguous: INFO if the requester has a live (unexpired) entitlement to a candidate, else AUTH
      named & no match: AUTH
      not named: the requester's live entitlements: none -> AUTH, one -> that account, several -> INFO
  -> entitlement (level 3, unexpired, to this account) else AUTH
  -> instrument (missing: INFO) -> legal hold: ESCALATE -> no-email-confirm: AUTH
  -> as-of date: sent date if none given (rolled back to previous business day);
     an explicitly given date that is not a business day, or after sent: INFO
  -> cancelled settlement instruction settling on/before as-of: ESCALATE
     (unmatched instructions are not a break; they are simply not reported)
  -> client-quoted figure differs from settled position: ESCALATE
  -> settled == 0: NOT_HELD, else CONFIRMED with pending (matched, settling after as-of, within 30 days of request)
"""
import datetime as dt
import re

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_WD = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
_PENDING_WINDOW_DAYS = 30

# date spellings; the earliest match in the body is the position date
_DATE_PATTERNS = [
    ("iso", re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")),
    ("mdy_slash", re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")),
    ("dmon_dash", re.compile(r"\b(\d{1,2})-" + _MON + r"-(\d{4})\b", re.I)),
    ("mon_d", re.compile(_WD + r"\b" + _MON + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I)),
    ("d_mon", re.compile(_WD + r"\b(\d{1,2})(?:st|nd|rd|th)?\s+" + _MON + r",?\s+(\d{4})\b", re.I)),
    ("last_month_end", re.compile(r"\b(?:the\s+)?(?:last day of last month|end of last month)\b", re.I)),
    ("month_end", re.compile(r"\bmonth[- ]end\b", re.I)),
    ("yesterday", re.compile(r"\byesterday\b", re.I)),
]

_ACC_ID = re.compile(r"\b(?:ACC|SA)-\d+\b", re.I)
_ISIN = re.compile(r"\bUS[A-Z0-9]{10}\b")


def _last_day_prev_month(d):
    return d.replace(day=1) - dt.timedelta(days=1)


def _strip_forwarded_headers(body):
    keep = []
    for line in body.split("\n"):
        if re.match(r"\s*(From|Date|Sent|To|Subject|Cc)\s*:", line, re.I):
            continue
        if re.match(r"\s*-+\s*Forwarded message\s*-+", line, re.I):
            continue
        keep.append(line)
    return "\n".join(keep)


def _find_date(body, sent):
    """First date reference in the body as a date object, or None."""
    best = None
    for name, pat in _DATE_PATTERNS:
        m = pat.search(body)
        if not m or (best is not None and m.start() >= best[0]):
            continue
        try:
            if name == "iso":
                d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            elif name == "mdy_slash":
                d = dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
            elif name == "dmon_dash":
                d = dt.date(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
            elif name == "mon_d":
                d = dt.date(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
            elif name == "d_mon":
                d = dt.date(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
            elif name == "last_month_end":
                d = _last_day_prev_month(sent)
            elif name == "month_end":
                # most recent month end on or before the sent date
                d = sent if (sent + dt.timedelta(days=1)).day == 1 else _last_day_prev_month(sent)
            else:  # yesterday
                d = sent - dt.timedelta(days=1)
        except ValueError:
            continue
        best = (m.start(), d)
    return best[1] if best else None


def _strip_dates_and_ids(body):
    out = body
    for _, pat in _DATE_PATTERNS:
        out = pat.sub(" ", out)
    out = _ACC_ID.sub(" ", out)
    out = _ISIN.sub(" ", out)
    return out


def _client_figure(body):
    """First quantity quoted by the client ('12,500', '12.5k', '1.2mm', '-265548'), or None."""
    text = _strip_dates_and_ids(body)
    m = re.search(r"(?<![\w/.-])(-?\d[\d,]*(?:\.\d+)?)\s*(k|mm)?(?![\w/])", text, re.I)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").lower()
    if unit == "k":
        num *= 1000
    elif unit == "mm":
        num *= 1000000
    return int(round(num))


def _named(text):
    return bool(text) and str(text).strip().lower() not in ("", "none")


def _position(tools, account_id, instrument_id, as_of):
    """Settled quantity at as_of, summed over all custody sub-accounts and split-adjusted.

    A split multiplies quantities recorded before its date, but only once it has happened by
    as_of; before that the figure is still in pre-split units."""
    splits = tools.get_corporate_actions(instrument_id)
    split = splits[0] if splits else None
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        if split and as_of >= split["date"] and t["date"] < split["date"]:
            q = q * split["ratio"]
        total += q
    return total


def _pending(tools, account_id, instrument_id, as_of, sent):
    """Matched, unsettled instructions settling after as_of and within the window after the request.

    Returns (quantity, latest settle date) or (None, None)."""
    horizon = (sent + dt.timedelta(days=_PENDING_WINDOW_DAYS)).isoformat()
    qty, dates = 0, []
    for x in tools.get_instructions(account_id, instrument_id):
        if x["status"] != "matched":
            continue
        if as_of < x["settle_date"] <= horizon:
            qty += x["qty"]
            dates.append(x["settle_date"])
    if not dates:
        return None, None
    return qty, max(dates)


def _resolve_instrument(tools, mentions, body):
    text = mentions.get("instrument_text")
    cands = tools.search_instruments(str(text).strip()) if _named(text) else []
    if len(cands) != 1:
        isins = set(_ISIN.findall(body))
        cands = [i for i in (tools.get_instrument(x) for x in isins) if i]
    return cands[0]["id"] if len(cands) == 1 else None


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    body = _strip_forwarded_headers(request.get("body") or "")
    mentions = request.get("mentions") or {}
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    contact = tools.get_contact(request["from"])
    if not contact:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    # live (unexpired at the request date) entitlements of the requester
    live = [e for e in tools.get_entitlements(contact["contact_id"]) if e["expires"] >= request["sent"]]

    text = mentions.get("account_text")
    acct = None
    if _named(text):
        hits = tools.search_accounts(str(text).strip())
        if len(hits) == 1:
            acct = hits[0]["id"]
        elif hits:
            # ambiguous name: ask which account, but only for a requester known to the desk for a candidate
            cand = {h["id"] for h in hits}
            if any(e["account_id"] in cand for e in live):
                return out
            out["outcome"] = "REQUEST_AUTHORIZATION"
            return out
        else:
            out["outcome"] = "REQUEST_AUTHORIZATION"
            return out
    else:
        # no account named: fall back to account identifiers in the body, else the requester's entitlements
        accts = set()
        for ident in _ACC_ID.findall(body):
            accts.update(h["id"] for h in tools.search_accounts(ident.upper()))
        if len(accts) == 1:
            acct = accts.pop()
        elif len(accts) > 1:
            return out
        elif not live:
            out["outcome"] = "REQUEST_AUTHORIZATION"
            return out
        elif len(live) == 1:
            acct = live[0]["account_id"]
        else:
            # several live entitlements: the desk asks which account is meant
            return out

    out["account_id"] = acct

    # authorization: a live level-3 entitlement to this account
    entitled = any(e["account_id"] == acct and e["level"] >= 3 for e in live)
    if not entitled:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        out["account_id"] = None
        return out

    inst = _resolve_instrument(tools, mentions, body)
    if inst is None:
        return out
    out["instrument_id"] = inst

    profile = tools.get_client_profile(acct) or {}
    if profile.get("legal_hold"):
        out["outcome"] = "ESCALATE"
        return out
    if profile.get("no_email_confirm"):
        out["outcome"] = "REQUEST_AUTHORIZATION"
        out["account_id"] = out["instrument_id"] = None
        return out

    d = _find_date(body, sent)
    assumed = d is None
    if assumed:
        d = sent
    if d > sent:
        # a position cannot be given for a date after the request
        return out
    cal = tools.get_calendar(d.isoformat())
    if not assumed and not cal["business_day"]:
        # a stated date that is not a business day: the desk asks for a business date
        return out
    as_of = d.isoformat() if cal["business_day"] else cal["previous_business_day"]
    out["as_of"] = as_of
    out["as_of_assumed"] = assumed

    # an instruction cancelled after it was due to settle by the as-of date is a break
    if any(x["status"] == "cancelled" and x["settle_date"] <= as_of
           for x in tools.get_instructions(acct, inst)):
        out["outcome"] = "ESCALATE"
        return out

    settled = _position(tools, acct, inst, as_of)
    figure = _client_figure(body)
    if figure is not None and figure != settled:
        out["outcome"] = "ESCALATE"
        return out

    if settled == 0:
        out["outcome"] = "NOT_HELD"
        return out

    out["outcome"] = "CONFIRMED"
    out["settled"] = settled
    out["pending"], out["pending_date"] = _pending(tools, acct, inst, as_of, sent)
    return out
