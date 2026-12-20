"""Procedure for the holdings-confirmation desk (induced from histories)."""
import datetime as dt
import re

_MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun",
                                    "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_AUTH_LEVEL = 3
_MISMATCH_TOL = 0.05


def _body(request):
    text = request.get("body") or ""
    # forwarded-message header lines carry dates that are not the position date
    lines = [l for l in text.splitlines() if not re.match(r"\s*(Date|From|To|Subject|Sent|Cc):", l)]
    return "\n".join(lines)


def _mon(s):
    return _MON.get(s[:3].lower())


def _business_day(tools, d):
    return bool(tools.get_calendar(d.isoformat())["business_day"])


def _find_dates(text, sent):
    """Dates stated in the body, in order of appearance, with relative phrases resolved against sent."""
    sd = dt.date.fromisoformat(sent)
    low = text.lower()
    found = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        found.append((m.start(), dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        found.append((m.start(), dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))))
    for m in re.finditer(r"\b(\d{1,2})-([A-Za-z]{3})-(\d{4})\b", text):
        mo = _mon(m.group(2))
        if mo:
            found.append((m.start(), dt.date(int(m.group(3)), mo, int(m.group(1)))))
    for m in re.finditer(r"\b(?:[A-Za-z]{3,9},?\s+)?(\d{1,2})(?:st|nd|rd|th)? ([A-Za-z]{3,9}),? (\d{4})\b", text):
        mo = _mon(m.group(2))
        if mo:
            found.append((m.start(), dt.date(int(m.group(3)), mo, int(m.group(1)))))
    for m in re.finditer(r"\b([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", text):
        mo = _mon(m.group(1))
        if mo:
            found.append((m.start(), dt.date(int(m.group(3)), mo, int(m.group(2)))))
    found.sort(key=lambda x: x[0])
    dates = [d for _, d in found]
    if re.search(r"\byesterday\b", low):
        dates.append(sd - dt.timedelta(days=1))
    if re.search(r"end of last month|last day of last month|last business day of last month", low):
        dates.append(sd.replace(day=1) - dt.timedelta(days=1))
    return dates


def _ambiguous_month_end(text):
    """'month-end' with no month named is ambiguous; treated as a missing date."""
    low = text.lower()
    return bool(re.search(r"month-end|month end", low)) and not re.search(
        r"end of last month|last day of last month", low)


def _figure(text):
    """Client-quoted figure ("our figure is", "we show", "our records show"), k/mm suffixes expanded."""
    m = re.search(r"(?:figure is|we show|our records show|records show|we have|show)\s*:?\s*(\d[\d,]*(?:\.\d+)?)(kk?|mm?)?(?![A-Za-z])",
                  text, re.I)
    if not m:
        return None
    try:
        v = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    suf = (m.group(2) or "").lower()
    if suf == "k":
        v *= 1000
    elif suf in ("m", "mm"):
        v *= 1000000
    return v


def _split_adjusted_settled(tools, acc, ins, as_of):
    ledger = tools.get_ledger(acc, ins)
    splits = [s for s in tools.get_corporate_actions(ins) if s["date"] <= as_of]
    total = 0
    for t in ledger:
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"]:
                q = q * s["ratio"]
        total += q
    return int(round(total))


def _pending(tools, acc, ins, as_of):
    pend = [i for i in tools.get_instructions(acc, ins)
            if i["status"] == "matched" and i["settle_date"] > as_of]
    if not pend:
        return None, None
    return sum(i["qty"] for i in pend), max(i["settle_date"] for i in pend)


def _authorized_for(tools, contact, acc, sent, body_domain):
    if not contact or not acc:
        return False
    prof = tools.get_client_profile(acc)
    if not prof or body_domain not in prof["domains"]:
        return False
    for e in tools.get_entitlements(contact["contact_id"]):
        if e["account_id"] == acc and e["level"] >= _AUTH_LEVEL and e["expires"] >= sent:
            return True
    return False


def _has_access(tools, e, domain, sent):
    """Live entitlement at level 2+ on an account whose registered domains include the sender's."""
    if e["level"] < 2 or e["expires"] < sent:
        return False
    prof = tools.get_client_profile(e["account_id"])
    return bool(prof) and domain in prof["domains"]


def _result(outcome, acc=None, ins=None, as_of=None, assumed=False, settled=None,
            pending=None, pending_date=None):
    return {"outcome": outcome, "account_id": acc, "instrument_id": ins, "as_of": as_of,
            "as_of_assumed": assumed, "settled": settled, "pending": pending,
            "pending_date": pending_date}


def respond(request, tools):
    sent = request["sent"]
    frm = (request.get("from") or "").strip().lower()
    domain = frm.split("@")[-1] if "@" in frm else ""
    m = request.get("mentions") or {}
    body = _body(request)

    # 1. identify sender and account; an unknown sender is refused
    contact = tools.get_contact(frm)
    if not contact:
        return _result("REQUEST_AUTHORIZATION")
    acc_text = m.get("account_text")
    accs = tools.search_accounts(acc_text) if acc_text else []
    if not accs:
        ids = re.findall(r"\b(ACC-\d+|SA-\d+)\b", body)
        if ids:
            accs = tools.search_accounts(ids[0])
    acc_ids = [a["id"] for a in accs]

    # 2. authorization: a unique account needs a live level-3 entitlement and a matching domain.
    #    An ambiguous or missing account is refused unless the sender holds some live
    #    level-2+ access on a domain-matched account, in which case we ask for detail.
    ents = tools.get_entitlements(contact["contact_id"])
    if len(acc_ids) == 1:
        acc = acc_ids[0]
        if not _authorized_for(tools, contact, acc, sent, domain):
            return _result("REQUEST_AUTHORIZATION")
    else:
        if not any(_has_access(tools, e, domain, sent) for e in ents):
            return _result("REQUEST_AUTHORIZATION")
        return _result("REQUEST_INFO")

    # 3. instrument must resolve to exactly one security
    ins_text = m.get("instrument_text")
    inss = tools.search_instruments(ins_text) if ins_text else []
    if not inss:
        ids = re.findall(r"\b(US[A-Z0-9]{10})\b", body)
        if ids:
            inss = tools.search_instruments(ids[0])
    if len(inss) != 1:
        return _result("REQUEST_INFO")
    ins = inss[0]["id"]

    # 4. legal hold escalates once the request is otherwise actionable
    prof = tools.get_client_profile(acc)
    if prof and prof.get("legal_hold"):
        return _result("ESCALATE", acc=acc, ins=ins)

    # 5. position date: must be stated, unambiguous, a business day and not in the future
    text_dates = _find_dates(body, sent)
    if not text_dates or _ambiguous_month_end(body):
        return _result("REQUEST_INFO")
    as_of_d = text_dates[0]
    as_of = as_of_d.isoformat()
    if not _business_day(tools, as_of_d) or as_of_d > dt.date.fromisoformat(sent):
        return _result("REQUEST_INFO")

    # 6. figures: settled across all custody sub-accounts, split-adjusted; pending = matched instructions
    settled = _split_adjusted_settled(tools, acc, ins, as_of)
    if settled == 0:
        return _result("NOT_HELD", acc=acc, ins=ins, as_of=as_of, assumed=False)

    # a client figure that differs from our settled quantity by more than the tolerance is escalated
    fig = _figure(body)
    if fig is not None and abs(fig - settled) / settled > _MISMATCH_TOL:
        return _result("ESCALATE", acc=acc, ins=ins)

    pend, pend_date = _pending(tools, acc, ins, as_of)
    return _result("CONFIRMED", acc=acc, ins=ins, as_of=as_of, assumed=False,
                   settled=settled, pending=pend, pending_date=pend_date)
