"""Position-confirmation procedure for the operations desk (archive-and-reviewer arm)."""
import datetime as dt
import re

TOLERANCE = 0.05  # client figure within 5% of the settled position is confirmed
LARGE_POSITION = 1_000_000  # settled holdings at or above this go to escalation

_MON = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def _clean_body(body):
    b = re.sub(r"(?im)^(From|Date|Sent|To|Subject):.*$", "", body or "")
    b = re.sub(r"(?im)^-+ ?Forwarded message ?-+.*$", "", b)
    return b


def _last_day_prev_month(d):
    return d.replace(day=1) - dt.timedelta(days=1)


def find_as_of(body, sent):
    """Return (iso_date, kind) for the first date reference in the body (forwarding headers ignored)."""
    s = dt.date.fromisoformat(sent)
    b = _clean_body(body)
    hits = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", b):
        try:
            hits.append((m.start(), dt.date(int(m[1]), int(m[2]), int(m[3])), "explicit"))
        except ValueError:
            pass
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", b):
        try:
            hits.append((m.start(), dt.date(int(m[3]), int(m[1]), int(m[2])), "explicit"))
        except ValueError:
            pass
    for m in re.finditer(r"\b(\d{1,2})[ \-]([A-Za-z]{3,9})[ \-,]+(\d{4})\b", b):
        mo = _MON.get(m[2][:3].lower())
        if mo:
            try:
                hits.append((m.start(), dt.date(int(m[3]), mo, int(m[1])), "explicit"))
            except ValueError:
                pass
    for m in re.finditer(r"\b([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})\b", b):
        if m[1][:3].lower() in _MON:
            try:
                hits.append((m.start(), dt.date(int(m[3]), _MON[m[1][:3].lower()], int(m[2])), "explicit"))
            except ValueError:
                pass
    m = re.search(r"\byesterday\b", b, re.I)
    if m:
        hits.append((m.start(), s - dt.timedelta(days=1), "yesterday"))
    m = re.search(r"(last day of last month|end of last month|month-end|month end)", b, re.I)
    if m:
        hits.append((m.start(), _last_day_prev_month(s), "month_end"))
    if not hits:
        return None, None
    hits.sort(key=lambda h: h[0])
    return hits[0][1].isoformat(), hits[0][2]


def claimed_figure(body):
    """The client's own quoted figure, if any (e.g. "We show 12,500", "our figure is 12.5k")."""
    m = re.search(r"(?:we show|our figure is|records show|we have|our books show|we hold|we record|our figure)"
                  r"[ \t]+(?:of[ \t]+)?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)([ \t]*(?:k|mm|m))?(?!\w)", body or "", re.I)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    suffix = (m.group(2) or "").strip().lower()
    mult = {"": 1, "k": 1000, "m": 1_000_000, "mm": 1_000_000}[suffix]
    return round(num * mult)


def settled_position(tools, account_id, instrument_id, as_of):
    """Sum of ledger quantities over all custody sub-accounts up to and including as_of,
    with later splits applied to holdings recorded before the split date."""
    splits = tools.get_corporate_actions(instrument_id)
    total = 0
    for t in tools.get_ledger(account_id, instrument_id):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for sp in splits:
            if t["date"] < sp["date"] <= as_of:
                q = q * sp["ratio"]
        total += q
    return total


def pending_after(tools, account_id, instrument_id, as_of):
    """Matched settlement instructions that settle after as_of: (total_qty or None, latest_date or None)."""
    sel = [x for x in tools.get_instructions(account_id, instrument_id)
           if x["status"] == "matched" and x["settle_date"] > as_of]
    if not sel:
        return None, None
    return sum(x["qty"] for x in sel), max(x["settle_date"] for x in sel)


def _blank(outcome, account_id=None, instrument_id=None):
    return {"outcome": outcome, "account_id": account_id, "instrument_id": instrument_id,
            "as_of": None, "as_of_assumed": False, "settled": None, "pending": None, "pending_date": None}


def _registry_domains(tools):
    """Every email domain registered to any client account."""
    domains = set()
    for acc in tools.search_accounts(""):
        prof = tools.get_client_profile(acc["id"]) or {}
        domains.update(d.lower() for d in prof.get("domains", []))
    return domains


def respond(request, tools):
    sender = (request.get("from") or "").strip().lower()
    sent = request["sent"]
    mentions = request.get("mentions") or {}
    acc_text = mentions.get("account_text")
    ins_text = mentions.get("instrument_text")

    contact = tools.get_contact(sender) if sender else None
    if contact is None:
        return _blank("REQUEST_AUTHORIZATION")

    domain = sender.split("@")[-1] if "@" in sender else ""
    if domain not in _registry_domains(tools):
        # A sender from a domain no client uses (e.g. free-mail) is not authorized, whatever the account text.
        return _blank("REQUEST_AUTHORIZATION")

    accounts = tools.search_accounts(acc_text) if acc_text else []
    if len(accounts) != 1:
        # Ambiguous name: if the sender's only link to the candidates is one lapsed entitlement, treat as unauthorized.
        ents = tools.get_entitlements(contact["contact_id"])
        linked = [a["id"] for a in accounts if any(e["account_id"] == a["id"] for e in ents)]
        if len(accounts) >= 2 and len(linked) == 1:
            links = [e for e in ents if e["account_id"] == linked[0]]
            if all(e["expires"] < sent for e in links):
                return _blank("REQUEST_AUTHORIZATION")
        return _blank("REQUEST_INFO")
    account_id = accounts[0]["id"]

    # Authorization: a live level-3 entitlement on this account, and the sender's domain is one of the client's.
    profile = tools.get_client_profile(account_id) or {}
    live = [e for e in tools.get_entitlements(contact["contact_id"])
            if e["account_id"] == account_id and e["expires"] >= sent]
    authorized = any(e["level"] >= 3 for e in live) and domain in [d.lower() for d in profile.get("domains", [])]
    if not authorized:
        return _blank("REQUEST_AUTHORIZATION")

    instruments = tools.search_instruments(ins_text) if ins_text else []
    if len(instruments) != 1:
        return _blank("REQUEST_INFO", account_id)
    instrument_id = instruments[0]["id"]

    as_of, kind = find_as_of(request.get("body", ""), sent)
    if as_of is None:
        return _blank("REQUEST_INFO", account_id, instrument_id)
    if not tools.get_calendar(as_of)["business_day"] or as_of > sent:
        return _blank("REQUEST_INFO", account_id, instrument_id)

    if profile.get("legal_hold"):
        return _blank("ESCALATE", account_id, instrument_id)

    settled = settled_position(tools, account_id, instrument_id, as_of)
    if settled <= 0:
        out = _blank("NOT_HELD", account_id, instrument_id)
        out["as_of"] = as_of
        return out

    if settled >= LARGE_POSITION:
        return _blank("ESCALATE", account_id, instrument_id)

    client = claimed_figure(request.get("body", ""))
    if client is not None:
        p_qty, _ = pending_after(tools, account_id, instrument_id, as_of)
        matches = abs(client - settled) <= TOLERANCE * settled
        if p_qty and client == settled + p_qty:
            matches = True
        if not matches:
            return _blank("ESCALATE", account_id, instrument_id)

    pend, pend_date = pending_after(tools, account_id, instrument_id, as_of)
    out = _blank("CONFIRMED", account_id, instrument_id)
    out.update({"as_of": as_of, "settled": settled, "pending": pend, "pending_date": pend_date})
    return out
