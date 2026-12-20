"""Spend gate for paid API calls during the trip (TRIP_PROGRAM.md rule 2).

Second guard behind the provider's own budget limit. Caps live in spend_caps.json; spending is appended to
spend_ledger.csv (committed, so every agent and Zach see the same totals).

  python3 lab/coord/spend_gate.py check  --lane L3 --est 2.50          exit 0 = go, exit 2 = refused
  python3 lab/coord/spend_gate.py record --lane L3 --usd 2.31 --what "F arm Q0-Q4 rep 0-4" --agent antigravity-macmini
  python3 lab/coord/spend_gate.py status

Record the provider-reported cost after each batch, not the estimate. Pull before check; commit and push the
ledger right after record.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAPS = HERE / "spend_caps.json"
LEDGER = HERE / "spend_ledger.csv"
FIELDS = ["date", "lane", "agent", "usd", "what"]


def caps() -> dict:
    return json.loads(CAPS.read_text())


def spent() -> dict[str, float]:
    out: dict[str, float] = {}
    if LEDGER.exists():
        with LEDGER.open() as f:
            for row in csv.DictReader(f):
                out[row["lane"]] = out.get(row["lane"], 0.0) + float(row["usd"])
    return out


def check(lane: str, est: float) -> tuple[bool, str]:
    c, s = caps(), spent()
    if lane not in c["lanes"]:
        return False, f"lane {lane} has no paid budget (paid lanes: {', '.join(c['lanes'])})"
    if est <= 0:
        return False, "estimate must be positive"
    lane_after = s.get(lane, 0.0) + est
    total_after = sum(s.values()) + est
    if lane_after > c["lanes"][lane]:
        return False, f"{lane}: {s.get(lane, 0.0):.2f} spent + {est:.2f} > cap {c['lanes'][lane]:.2f}"
    if total_after > c["trip_total"]:
        return False, f"trip total: {sum(s.values()):.2f} + {est:.2f} > cap {c['trip_total']:.2f}"
    return True, f"OK {lane}: {lane_after:.2f}/{c['lanes'][lane]:.2f}; trip {total_after:.2f}/{c['trip_total']:.2f}"


def record(lane: str, usd: float, what: str, agent: str) -> None:
    if lane not in caps()["lanes"]:
        sys.exit(f"lane {lane} has no paid budget")
    new = not LEDGER.exists()
    with LEDGER.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow({"date": dt.date.today().isoformat(), "lane": lane, "agent": agent, "usd": f"{usd:.4f}",
                    "what": what})


def status() -> str:
    c, s = caps(), spent()
    lines = [f"{lane}: {s.get(lane, 0.0):.2f} / {cap:.2f}" for lane, cap in c["lanes"].items()]
    lines.append(f"trip total: {sum(s.values()):.2f} / {c['trip_total']:.2f}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check")
    a.add_argument("--lane", required=True)
    a.add_argument("--est", type=float, required=True)
    b = sub.add_parser("record")
    b.add_argument("--lane", required=True)
    b.add_argument("--usd", type=float, required=True)
    b.add_argument("--what", required=True)
    b.add_argument("--agent", required=True)
    sub.add_parser("status")
    args = ap.parse_args()
    if args.cmd == "check":
        ok, msg = check(args.lane, args.est)
        print(msg)
        sys.exit(0 if ok else 2)
    if args.cmd == "record":
        record(args.lane, args.usd, args.what, args.agent)
        print(status())
    else:
        print(status())


if __name__ == "__main__":
    main()
