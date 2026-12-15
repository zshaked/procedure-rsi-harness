"""Procedure induced from the desk's history (revised after feedback review, arm: improve existing).

Order of checks:
  contact -> account (named: exact/unique match, or several matches: INFO if the requester holds an
  unexpired entitlement to one of them, else AUTH; none named: the requester's unexpired entitlements,
  one account -> use it, several -> INFO, none -> AUTH; named but unmatched: AUTH)
  -> entitlement (level 3, unexpired) -> AUTH
  -> instrument (missing: INFO) -> legal hold: ESCALATE -> no-email-confirm: AUTH
  -> as-of date (no date: sent date, or previous business day; explicit or relative date on a
     non-business day: INFO; after sent: INFO)
  -> client-quoted figure differs from settled position, or an unmatched settlement on/before the
     as-of date: ESCALATE
  -> settled == 0: NOT_HELD, else CONFIRMED with pending (matched, settling after as-of; latest date).
"""
import datetime as dt
import re

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_WD = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"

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


def _named_accounts(tools, mentions, body):
    """Account ids matching the account named in the request (list, possibly empty or several),
    or None when the request names no account at all."""
    text = mentions.get("account_text")
    if _named(text):
        return sorted({h["id"] for h in tools.search_accounts(str(text).strip())})
    # no mention: fall back to account or sub-account identifiers in the body
    accts = set()
    for ident in _ACC_ID.findall(body):
        accts.update(h["id"] for h in tools.search_accounts(ident.upper()))
    return sorted(accts) if accts else None


def _resolve_instrument(tools, mentions, body):
    text = mentions.get("instrument_text")
    cands = tools.search_instruments(str(text).strip()) if _named(text) else []
    if len(cands) != 1:
        isins = set(_ISIN.findall(body))
        cands = [i for i in (tools.get_instrument(x) for x in isins) if i]
    return cands[0]["id"] if len(cands) == 1 else None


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


_PENDING_WINDOW_DAYS = 60  # settle dates up to 60 days after the request are reported (81 days is not)


def _pending(tools, account_id, instrument_id, as_of, sent):
    """Matched, unsettled instructions settling after as_of and within the window after the request:
    total quantity and latest settle date."""
    horizon = (sent + dt.timedelta(days=_PENDING_WINDOW_DAYS)).isoformat()
    qty, dates = 0, []
    for x in tools.get_instructions(account_id, instrument_id):
        if x["status"] == "matched" and as_of < x["settle_date"] <= horizon:
            qty += x["qty"]
            dates.append(x["settle_date"])
    if not dates:
        return None, None
    return qty, max(dates)


def _broken_settlements(tools, account_id, instrument_id, as_of):
    """Unmatched instructions whose settle date is on or before as_of."""
    return [x for x in tools.get_instructions(account_id, instrument_id)
            if x["status"] == "unmatched" and x["settle_date"] <= as_of]


def respond(request, tools):
    sent = dt.date.fromisoformat(request["sent"])
    sent_s = request["sent"]
    body = _strip_forwarded_headers(request.get("body") or "")
    mentions = request.get("mentions") or {}
    out = {"outcome": "REQUEST_INFO", "account_id": None, "instrument_id": None, "as_of": None,
           "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}

    contact = tools.get_contact(request["from"])
    if not contact:
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out

    ents = tools.get_entitlements(contact["contact_id"])
    valid = [e for e in ents if e["expires"] >= sent_s]

    named = _named_accounts(tools, mentions, body)
    if named is None:
        # no account named: the requester's own unexpired entitlements decide which account is meant
        own = sorted({e["account_id"] for e in valid})
        if not own:
            out["outcome"] = "REQUEST_AUTHORIZATION"
            return out
        if len(own) > 1:
            # several possible accounts: ask which one
            return out
        acct = own[0]
    elif not named:
        # the named account does not resolve: the requester's entitlement cannot be established
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out
    elif len(named) == 1:
        acct = named[0]
    else:
        # several accounts match the name: ask which one if the requester holds an unexpired
        # entitlement to one of them; otherwise nothing about them can be disclosed
        if any(e["account_id"] in named for e in valid):
            return out
        out["outcome"] = "REQUEST_AUTHORIZATION"
        return out
    out["account_id"] = acct

    # authorization: an unexpired level-3 entitlement to this account, at the request date
    entitled = any(e["account_id"] == acct and e["level"] >= 3 and e["expires"] >= sent_s for e in ents)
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
    if not cal["business_day"]:
        if not assumed:
            # a stated or relative date that is not a business day: ask for a business day
            return out
        d = dt.date.fromisoformat(cal["previous_business_day"])
    as_of = d.isoformat()
    out["as_of"] = as_of
    out["as_of_assumed"] = assumed

    settled = _position(tools, acct, inst, as_of)
    figure = _client_figure(body)
    if (figure is not None and figure != settled) or _broken_settlements(tools, acct, inst, as_of):
        out["outcome"] = "ESCALATE"
        return out

    if settled == 0:
        out["outcome"] = "NOT_HELD"
        return out

    out["outcome"] = "CONFIRMED"
    out["settled"] = settled
    out["pending"], out["pending_date"] = _pending(tools, acct, inst, as_of, sent)
    return out
