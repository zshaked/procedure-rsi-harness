"""Induced procedure for the confirmation desk. Deterministic; standard library + tools only."""
import datetime as dt
import re

_MON = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_ISIN = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b")
_SUBID = re.compile(r"\b(?:ACC|SA)-\d+\b", re.IGNORECASE)
_MIN_PENDING = 1000  # pending is only reported when material


def _clean(body):
    """Drop forwarded-message header lines so their dates are not read as the position date."""
    keep = []
    for line in (body or "").split("\n"):
        if re.match(r"\s*(From:|Date:|-{5,})", line):
            continue
        keep.append(line)
    return "\n".join(keep)


def _mon(s):
    return _MON.get(s[:3].lower())


def _parse_date(body, sent):
    """Return (iso or None, found_flag). Relative phrases resolve against the sent date."""
    s = _clean(body)
    S = dt.date.fromisoformat(sent)
    found = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", s):
        found.append((m.start(), dt.date(int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r"\b(\d{1,2})[-\s]([A-Za-z]{3,9})[-\s,]+(\d{4})\b", s):
        mo = _mon(m[2])
        if mo:
            found.append((m.start(), dt.date(int(m[3]), mo, int(m[1]))))
    for m in re.finditer(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", s):
        mo = _mon(m[1])
        if mo:
            found.append((m.start(), dt.date(int(m[3]), mo, int(m[2]))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", s):
        found.append((m.start(), dt.date(int(m[3]), int(m[1]), int(m[2]))))
    if found:
        found.sort()
        return found[0][1].isoformat(), True
    low = s.lower()
    if "yesterday" in low:
        return (S - dt.timedelta(days=1)).isoformat(), True
    if re.search(r"last day of last month|end of last month|month-end|month end|end of month", low):
        return (S.replace(day=1) - dt.timedelta(days=1)).isoformat(), True
    if re.search(r"\btoday\b", low):
        return S.isoformat(), True
    return None, False


def _figure(body):
    """Client-quoted quantity, if any (after masking ids, ISINs and dates)."""
    s = _clean(body)
    s = _ISIN.sub(" ", s)
    s = _SUBID.sub(" ", s)
    s = re.sub(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b|\b\d{1,2}[-\s][A-Za-z]{3,9}[-\s,]+\d{4}\b", " ", s)
    s = re.sub(r"\b[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\b", " ", s)
    vals = []
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(k|mm|m)?\b", s, re.IGNORECASE):
        raw = m[1].replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        mult = {"k": 1e3, "mm": 1e6, "m": 1e6}.get((m[2] or "").lower(), 1)
        v *= mult
        if v >= 100 or mult > 1:
            vals.append(int(round(v)))
    return vals[0] if len(set(vals)) == 1 else None


def _entitled(ents, acc, sent, min_level):
    best = 0
    for e in ents:
        if e["account_id"] == acc and e["expires"] >= sent:
            best = max(best, e["level"])
    return best >= min_level


def _settled(tools, acc, ins, as_of):
    splits = tools.get_corporate_actions(ins)
    total = 0
    for t in tools.get_ledger(acc, ins):
        if t["date"] > as_of:
            continue
        q = t["qty"]
        for s in splits:
            if t["date"] < s["date"] <= as_of:
                q = q * s["ratio"]
        total += q
    return int(round(total))


def _pending(tools, acc, ins, as_of):
    rows = [x for x in tools.get_instructions(acc, ins)
            if x["status"] == "matched" and x["settle_date"] > as_of]
    if not rows:
        return None, None
    qty = sum(x["qty"] for x in rows)
    if qty < _MIN_PENDING:
        return None, None
    return qty, max(x["settle_date"] for x in rows)


def _settlement_break(tools, acc, ins, as_of):
    """A material unmatched instruction that should already have settled by the as-of date."""
    return any(x["status"] == "unmatched" and x["settle_date"] <= as_of and x["qty"] >= _MIN_PENDING
               for x in tools.get_instructions(acc, ins))


def _same_quantity(tools, ins, as_of, quoted, settled):
    """Client figure agrees with ours, or with ours restated for a split (client books pre-split)."""
    if quoted == settled:
        return True
    for s in tools.get_corporate_actions(ins):
        if s["date"] <= as_of and abs(quoted * s["ratio"] - settled) <= max(1, 0.0001 * abs(settled)):
            return True
    return False


def _out(outcome, acc=None, ins=None, as_of=None, assumed=False, settled=None, pending=None, pdate=None):
    return {"outcome": outcome, "account_id": acc, "instrument_id": ins, "as_of": as_of,
            "as_of_assumed": bool(assumed), "settled": settled, "pending": pending, "pending_date": pdate}


def respond(request, tools):
    sent = request["sent"]
    body = request.get("body") or ""
    mentions = request.get("mentions") or {}
    contact = tools.get_contact(request["from"])
    if contact is None:
        return _out("REQUEST_AUTHORIZATION")
    ents = tools.get_entitlements(contact["contact_id"])

    # --- account -------------------------------------------------------------
    acc_text = mentions.get("account_text")
    if acc_text:
        cands = [a["id"] for a in tools.search_accounts(acc_text)]
    else:
        ids = sorted(set(x.upper() for x in _SUBID.findall(body)))
        cands = []
        for tok in ids:
            cands += [a["id"] for a in tools.search_accounts(tok)]
        cands = sorted(set(cands))
        if not cands:
            cands = sorted(set(e["account_id"] for e in ents))

    if len(cands) == 0:
        return _out("REQUEST_AUTHORIZATION")
    if len(cands) > 1:
        if any(_entitled(ents, a, sent, 2) for a in cands):
            return _out("REQUEST_INFO")
        return _out("REQUEST_AUTHORIZATION")
    acc = cands[0]

    # --- authorization: a current level-3 entitlement to this account ----------
    if not _entitled(ents, acc, sent, 3):
        return _out("REQUEST_AUTHORIZATION", acc=acc)

    # --- instrument ----------------------------------------------------------
    ins = None
    ins_text = mentions.get("instrument_text")
    if ins_text:
        hits = tools.search_instruments(ins_text)
        if len(hits) == 1:
            ins = hits[0]["id"]
    if ins is None:
        isins = sorted(set(_ISIN.findall(body)))
        if len(isins) == 1 and tools.get_instrument(isins[0]):
            ins = isins[0]
    if ins is None:
        return _out("REQUEST_INFO", acc=acc)

    # --- date ----------------------------------------------------------------
    iso, found = _parse_date(body, sent)
    assumed = not found
    as_of = iso if found else sent
    if as_of > sent:
        return _out("REQUEST_INFO", acc=acc, ins=ins)
    if not tools.get_calendar(as_of)["business_day"]:
        return _out("REQUEST_INFO", acc=acc, ins=ins)

    profile = tools.get_client_profile(acc) or {}
    if profile.get("no_email_confirm"):
        return _out("REQUEST_AUTHORIZATION", acc=acc, ins=ins)

    # --- position ------------------------------------------------------------
    settled = _settled(tools, acc, ins, as_of)
    if profile.get("legal_hold"):
        return _out("ESCALATE", acc=acc, ins=ins)
    if settled == 0:
        return _out("NOT_HELD", acc=acc, ins=ins, as_of=as_of, assumed=assumed)
    if _settlement_break(tools, acc, ins, as_of):
        return _out("ESCALATE", acc=acc, ins=ins)
    quoted = _figure(body)
    if quoted is not None and not _same_quantity(tools, ins, as_of, quoted, settled):
        return _out("ESCALATE", acc=acc, ins=ins)
    pend, pdate = _pending(tools, acc, ins, as_of)
    return _out("CONFIRMED", acc=acc, ins=ins, as_of=as_of, assumed=assumed,
                settled=settled, pending=pend, pdate=pdate)
