"""Launch-time power check for paid runs.

Every paid run needs a preregistration (lab/prereg/<id>.json) that states the expected effect,
the design (tasks, seeds per task per arm, alpha, power), and a pointer to MEASURED runs that give
the run-to-run noise for the same model and temperature setting. Before anything is spent, the
launcher computes the minimum detectable effect (MDE) and refuses to launch if
  - no measured noise source is given, or its runs cannot be found or are too few, or they are
    for a different model or temperature than the prereg (or than the launch environment), or
  - MDE > expected effect,
printing the MDE and the reason either way. Zero-spend runs are exempt: dry runs (LAB_DRY_RUN),
local models (LAB_LOCAL), and queue jobs marked "zero_spend": true (plans, analysis of logged data).

Design assumed: paired. Each task is run under the arm and under the control with the same seeds,
s runs per task per arm; the per-task difference d_t = mean(arm) - mean(control) has
    Var(d_t) = 2 sigma^2 / s + task_sd^2
where sigma is the per-run SD measured from repeats in the noise source and task_sd (optional,
default 0, i.e. optimistic) is the spread of the true effect across tasks. Then
    MDE = (t_{1-alpha/2, n-1} + t_{power, n-1}) * sqrt(Var(d_t) / n),  n = tasks.

Noise source fields:
  runs           path under $LAB_RUNS_DIR (default appworld/runs.jsonl)
  tag_prefixes   which logged runs to use (e.g. ["temp0_r", "edit6_plain"])
  cell           "task_seed" (repeats at the same AppWorld seed; default) or "task" (any seed)
  legacy_temperature  temperature to assume for records written before runs logged it ("0" or
                 "default"); reported as an assumption

    python lab/power.py check lab/prereg/<id>.json [--model M --temperature T]
    python lab/power.py audit          # every queued job in lab/queue/jobs.json + local preregs
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from statistics import NormalDist

LAB = Path(__file__).resolve().parent
MIN_CELLS = 5  # cells with >= 2 repeats needed for a noise estimate

# one-sided t quantiles for df 1..30 at 0.975 and 0.80 (alpha 0.05 two-sided, power 0.8)
_T975 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145,
         2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048,
         2.045, 2.042]
_T80 = [1.376, 1.061, 0.978, 0.941, 0.920, 0.906, 0.896, 0.889, 0.883, 0.879, 0.876, 0.873, 0.870, 0.868,
        0.866, 0.865, 0.863, 0.862, 0.861, 0.860, 0.859, 0.858, 0.858, 0.857, 0.856, 0.856, 0.855, 0.855,
        0.854, 0.854]


def tq(p: float, df: int) -> float:
    """t quantile; exact table for p in {0.975, 0.80}, scipy if present, else normal."""
    try:
        from scipy.stats import t
        return float(t.ppf(p, df))
    except ImportError:
        pass
    if df >= 1 and df <= 30 and abs(p - 0.975) < 1e-9:
        return _T975[df - 1]
    if df >= 1 and df <= 30 and abs(p - 0.80) < 1e-9:
        return _T80[df - 1]
    return NormalDist().inv_cdf(p)


def runs_dir() -> Path:
    return Path(os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))


def _temp_of(r: dict, legacy: str | None) -> tuple[str | None, bool]:
    if "temperature" in r:
        t = r["temperature"]
        return ("default" if t is None else str(int(t)) if float(t) == int(t) else str(t)), False
    return legacy, True


def measure_noise(src: dict, model: str, temperature: str) -> dict:
    path = runs_dir() / src.get("runs", "appworld/runs.jsonl")
    if not path.is_file():
        return {"ok": False, "reason": f"noise source runs not found under LAB_RUNS_DIR: {src.get('runs')}"}
    prefixes = tuple(src.get("tag_prefixes") or [])
    if not prefixes:
        return {"ok": False, "reason": "noise source names no tag_prefixes (which measured runs?)"}
    cell_kind = src.get("cell", "task_seed")
    legacy = src.get("legacy_temperature")
    cells, other_model, other_temp, assumed = {}, 0, 0, 0
    for line in path.read_text().splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not str(r.get("tag", "")).startswith(prefixes) or r.get("error") or r.get("score") is None:
            continue
        if r.get("model") != model:
            other_model += 1
            continue
        t, was_assumed = _temp_of(r, legacy)
        if t != temperature:
            other_temp += 1
            continue
        assumed += was_assumed
        key = (r["task"], r.get("harness"), r.get("seed")) if cell_kind == "task_seed" else (r["task"], r.get("harness"))
        cells.setdefault(key, []).append(float(r["score"]))
    rep = [v for v in cells.values() if len(v) >= 2]
    out = {"runs_used": sum(len(v) for v in cells.values()), "cells_with_repeats": len(rep), "cell": cell_kind,
           "skipped_other_model": other_model, "skipped_other_temperature": other_temp,
           "records_with_assumed_temperature": assumed, "source": str(src.get("runs")), "tag_prefixes": list(prefixes)}
    if len(rep) < MIN_CELLS:
        out.update(ok=False, reason=f"only {len(rep)} measured cells with repeats for model={model}, "
                                    f"temperature={temperature} (need >= {MIN_CELLS})")
        return out
    num = sum(sum((x - sum(v) / len(v)) ** 2 for x in v) for v in rep)
    dof = sum(len(v) - 1 for v in rep)
    out.update(ok=True, sigma_run=math.sqrt(num / dof))
    return out


REQUIRED = ["id", "model", "temperature", "expected_effect", "tasks", "seeds_per_task_per_arm", "alpha", "power"]


def check(prereg: dict, *, model: str | None = None, temperature: str | None = None) -> dict:
    """-> {"launch": bool, "mde": float|None, "reason": str, ...}. model/temperature: the launch env."""
    res = {"id": prereg.get("id"), "launch": False, "mde": None}
    miss = [k for k in REQUIRED if k not in prereg]
    if miss:
        res["reason"] = f"prereg missing fields: {', '.join(miss)}"
        return res
    pm, pt = str(prereg["model"]), str(prereg["temperature"])
    if pm.startswith("env:"):
        pm = os.environ.get(pm[4:], "")
        if not pm:
            res["reason"] = f"prereg model is {prereg['model']} but that variable is not set here"
            return res
    if model is not None and model != pm:
        res["reason"] = f"launch model {model} differs from prereg model {pm}"
        return res
    if temperature is not None and temperature != pt:
        res["reason"] = f"launch temperature {temperature} differs from prereg temperature {pt}"
        return res
    src = prereg.get("noise_source")
    if not src:
        res["reason"] = "no measured noise source given"
        return res
    noise = measure_noise(src, pm, pt)
    res["noise"] = noise
    res["model"], res["temperature"] = pm, pt
    if not noise["ok"]:
        res["reason"] = "noise: " + noise["reason"]
        return res
    n, s = int(prereg["tasks"]), int(prereg["seeds_per_task_per_arm"])
    if n < 2:
        res["reason"] = "need >= 2 tasks for a paired test"
        return res
    alpha, power = float(prereg["alpha"]), float(prereg["power"])
    task_sd = float(prereg.get("task_sd", 0.0))
    sd_d = math.sqrt(2 * noise["sigma_run"] ** 2 / s + task_sd ** 2)
    mult = tq(1 - alpha / 2, n - 1) + tq(power, n - 1)
    mde = mult * sd_d / math.sqrt(n)
    eff = abs(float(prereg["expected_effect"]))
    res.update(mde=round(mde, 4), expected_effect=eff, sigma_run=round(noise["sigma_run"], 4), sd_per_task_diff=round(sd_d, 4),
               tasks=n, seeds_per_task_per_arm=s, alpha=alpha, power=power, task_sd=task_sd)
    if mde > eff:
        res["reason"] = f"MDE {mde:.3f} > expected effect {eff:.3f}: underpowered"
        return res
    res.update(launch=True, reason=f"MDE {mde:.3f} <= expected effect {eff:.3f}")
    return res


def calibration_plan(cmd: str, args: list[str]) -> tuple[bool, int | None, str]:
    """A calibration run is exempt from the MDE test (it exists to measure the noise the test needs).
    Narrow on purpose: only edit_test.py --mode noise qualifies (plain harness only, no edits, no
    variant comparison), and its run count must be fixed up front by explicit --noise-tasks and
    --repeats arguments (runs = tasks x repeats x 2 temperatures)."""
    args = [str(x) for x in args]

    def val(flag):
        return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else None
    if cmd != "edit6" or val("--mode") != "noise":
        return False, None, "only edit_test --mode noise (plain harness repeats) can be a calibration run"
    n, r = val("--noise-tasks"), val("--repeats")
    if not (n and r and n.isdigit() and r.isdigit()):
        return False, None, "calibration run must state --noise-tasks and --repeats explicitly"
    runs = int(n) * int(r) * 2
    return True, runs, f"calibration: plain harness only, fixed {runs} runs ({n} tasks x {r} repeats x 2 temperatures)"


def exempt() -> str | None:
    if os.environ.get("LAB_DRY_RUN"):
        return "dry run"
    if os.environ.get("LAB_LOCAL"):
        return "local model"
    return None


def require(*, model: str | None = None, temperature: str | None = None, what: str = "run",
            calibration_runs: int | None = None) -> dict | None:
    """Call at launch of a paid run. Reads the prereg named by $LAB_PREREG; exits if it fails.
    calibration_runs: passed only by edit_test --mode noise; with LAB_CALIBRATION=1 it exempts the run."""
    why = exempt()
    if why:
        print(f"[power] {what}: exempt ({why})", flush=True)
        return None
    if calibration_runs is not None and os.environ.get("LAB_CALIBRATION") == "1":
        print(f"[power] {what}: exempt (calibration: plain harness only, fixed {calibration_runs} runs)", flush=True)
        return None
    p = os.environ.get("LAB_PREREG", "")
    if not p:
        raise SystemExit(f"[power] REFUSED {what}: paid run with no preregistration (set LAB_PREREG to "
                         f"lab/prereg/<id>.json)")
    path = Path(p) if Path(p).is_absolute() else LAB.parent / p
    if not path.is_file():
        raise SystemExit(f"[power] REFUSED {what}: prereg {p} not found")
    res = check(json.loads(path.read_text()), model=model, temperature=temperature)
    line = f"[power] {what}: prereg {res['id']}: MDE={res['mde']} expected={res.get('expected_effect')} -> {res['reason']}"
    if not res["launch"]:
        raise SystemExit(line.replace("[power]", "[power] REFUSED", 1))
    print(line, flush=True)
    return res


def temperature_label(t) -> str:
    return "default" if t is None else (str(int(t)) if float(t) == int(t) else str(t))


# ----------------------------------------------------------------------------------- audit
def audit() -> list[dict]:
    jobs = json.loads((LAB / "queue" / "jobs.json").read_text())["jobs"]
    rows = []
    for j in jobs:
        if j.get("zero_spend"):
            rows.append({"job": j["id"], "launch": True, "mde": None, "reason": "zero-spend (exempt)"})
            continue
        if j.get("calibration"):
            ok, _, why = calibration_plan(j.get("cmd"), j.get("args", []))
            rows.append({"job": j["id"], "launch": ok, "mde": None, "reason": why})
            continue
        p = j.get("prereg")
        if not p:
            rows.append({"job": j["id"], "launch": False, "mde": None, "reason": "no prereg"})
            continue
        r = check(json.loads((LAB.parent / p).read_text()))
        rows.append({"job": j["id"], **{k: r.get(k) for k in ("launch", "mde", "expected_effect", "sigma_run", "reason")}})
    for p in sorted((LAB / "prereg").glob("local-*.json")):
        r = check(json.loads(p.read_text()))
        rows.append({"job": p.stem, **{k: r.get(k) for k in ("launch", "mde", "expected_effect", "sigma_run", "reason")}})
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "audit"])
    ap.add_argument("prereg", nargs="?")
    ap.add_argument("--model")
    ap.add_argument("--temperature")
    a = ap.parse_args()
    if a.cmd == "check":
        res = check(json.loads(Path(a.prereg).read_text()), model=a.model, temperature=a.temperature)
        print(json.dumps(res, indent=1))
        sys.exit(0 if res["launch"] else 2)
    for r in audit():
        print(json.dumps(r))


if __name__ == "__main__":
    main()
