"""Reference runner for the work-machine job queue (lab/queue/jobs.json on lab/jobbench-cheap).

COPY THIS FILE OUTSIDE THE REPO and run your copy (cron, launchd or a hook). A runner that lives
in the repo it pulls could be changed by whoever pushes; your copy cannot.

What it does, each time it is called:
  1. fetches the branch and only fast-forwards (never merges, never rebases);
  2. if anything other than lab/queue/jobs.json changed since the commit you last approved, it
     stops and asks for review (`--status` shows what changed; `--approve <sha>` after reading it):
     code from the public repo never runs on this machine without a human reading the diff;
  3. otherwise runs each job not yet run, in order, one at a time. A job is DATA, not a prompt:
     {"id": "...", "cmd": "<allowlisted name>", "args": ["..."]}. Only the scripts in ALLOW run,
     with arguments that pass ARG_RE (no absolute paths, no `..`, no shell);
  4. after each job, writes a sanitized export (lab/export_results.py) into --outbox. Moving that
     file off the machine is up to you, through whatever channel your company approves.

    python ~/lab-runner/queue_runner.py --repo ~/src/procedure-rsi-harness --status
    python ~/lab-runner/queue_runner.py --repo ... --approve <sha>     # after reviewing the diff
    python ~/lab-runner/queue_runner.py --repo ... --run               # what the hook calls

Credentials and endpoint settings come from the environment the hook sets up (for example by
sourcing lab/endpoints_env.sh from a wrapper script kept outside the repo); none are in the queue.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BRANCH = "lab/jobbench-cheap"
QUEUE = "lab/queue/jobs.json"
ALLOW = {  # cmd -> script under lab/
    "screen": "screen.py", "run_base": "run_base.py", "rejudge": "rejudge.py", "noise": "noise.py",
    "paired": "paired.py", "make_canary": "make_canary.py", "export": "export_results.py",
    "variants": "variants.py", "edit6": "appworld_lab/edit_test.py",
}
ARG_RE = re.compile(r"^[A-Za-z0-9_.,=:+/-]{1,200}$")


def git(repo: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout.strip()


def bad_arg(x: str) -> bool:
    return not ARG_RE.match(x) or x.startswith("/") or ".." in x.split("/") or x.startswith("~")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--state", default=str(Path.home() / ".lab-runner"), help="local state, outside the repo")
    ap.add_argument("--outbox", default="", help="where exports go (default <state>/outbox)")
    ap.add_argument("--python", default=sys.executable, help="interpreter with Harness² installed")
    ap.add_argument("--pod", default="0/1", help="i/n: this machine is pod i of n. A job with \"shards\": n "
                    "gets --shard i/n appended; a job without \"shards\" runs on pod 0 only")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--status", action="store_true")
    g.add_argument("--approve", default="")
    g.add_argument("--run", action="store_true")
    a = ap.parse_args()
    repo, sdir = Path(a.repo).expanduser(), Path(a.state).expanduser()
    sdir.mkdir(parents=True, exist_ok=True)
    outbox = Path(a.outbox).expanduser() if a.outbox else sdir / "outbox"
    approved_p, done_p = sdir / "approved_commit", sdir / "done.jsonl"
    lock = open(sdir / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return print("another runner is active")
    if git(repo, "rev-parse", "--abbrev-ref", "HEAD") != BRANCH:
        raise SystemExit(f"checkout {BRANCH} first")
    git(repo, "fetch", "--quiet", "origin", BRANCH)
    remote = git(repo, "rev-parse", f"origin/{BRANCH}")
    approved = approved_p.read_text().strip() if approved_p.is_file() else ""

    if a.approve:
        sha = git(repo, "rev-parse", a.approve)
        approved_p.write_text(sha + "\n")
        return print(f"approved {sha[:10]}: code up to this commit may run; later code changes need review again")
    if not approved:
        raise SystemExit("no approved commit yet: review the code, then --approve <sha>")
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", approved, remote]).returncode:
        raise SystemExit("history was rewritten since the approved commit: review by hand")
    changed = [f for f in git(repo, "diff", "--name-only", approved, remote).splitlines() if f]
    code = [f for f in changed if f != QUEUE]
    if a.status or code:
        print(f"approved {approved[:10]}  remote {remote[:10]}")
        print("changed since approval:", changed or "nothing")
        if code:
            print("NEEDS REVIEW (code changed):", code)
            print(f"  git -C {repo} diff {approved[:10]} {remote[:10]} -- lab   then --approve {remote[:10]}")
            sys.exit(3)
        return
    git(repo, "merge", "--ff-only", "--quiet", remote)
    jobs = json.loads((repo / QUEUE).read_text()).get("jobs", [])
    done = {json.loads(l)["id"] for l in done_p.read_text().splitlines()} if done_p.is_file() else set()
    for j in jobs:
        jid, cmd, args = str(j.get("id", "")), j.get("cmd"), [str(x) for x in j.get("args", [])]
        if not jid or jid in done:
            continue
        pod_i, pod_n = (int(x) for x in a.pod.split("/"))
        if j.get("shards"):
            if int(j["shards"]) != pod_n:
                print(f"[pod] skip {jid}: job wants {j['shards']} pods, this runner has --pod {a.pod}", flush=True)
                continue
            args = [*args, "--shard", f"{pod_i}/{pod_n}"]
        elif pod_i != 0:
            continue  # unsharded jobs run on pod 0 only
        env = dict(os.environ)
        if cmd in ALLOW and j.get("calibration"):  # narrow exemption, verified from the args
            sys.path.insert(0, str(repo / "lab"))
            import power
            ok, _, why = power.calibration_plan(cmd, args)
            print(f"[power] {jid}: {why}", flush=True)
            if not ok:
                print(f"[power] BLOCKED {jid}: not run, will recheck", flush=True)
                continue
            env["LAB_CALIBRATION"] = "1"
        elif cmd in ALLOW and not j.get("zero_spend"):  # paid job: launch-time power check
            sys.path.insert(0, str(repo / "lab"))
            import power
            pre = j.get("prereg")
            if not pre or bad_arg(str(pre)) or not (repo / str(pre)).is_file():
                print(f"[power] BLOCKED {jid}: paid job with no prereg file; not run, will recheck", flush=True)
                continue
            pr = power.check(json.loads((repo / str(pre)).read_text()))
            print(f"[power] {jid}: MDE={pr['mde']} expected={pr.get('expected_effect')} -> {pr['reason']}", flush=True)
            if not pr["launch"]:
                print(f"[power] BLOCKED {jid}: not run, will recheck", flush=True)
                continue
            env["LAB_PREREG"] = str(pre)
        if cmd not in ALLOW or any(bad_arg(x) for x in args) or not ARG_RE.match(jid):
            rec = {"id": jid, "status": "refused", "why": "cmd not allowlisted or bad argument"}
        else:
            log = sdir / "logs" / f"{jid}.log"
            log.parent.mkdir(exist_ok=True)
            print(f"[{time.strftime('%H:%M')}] {jid}: {cmd} {' '.join(args)}", flush=True)
            with log.open("w") as fh:
                rc = subprocess.run([a.python, str(repo / "lab" / ALLOW[cmd]), *args], cwd=repo, env=env,
                                    stdout=fh, stderr=subprocess.STDOUT).returncode
            rec = {"id": jid, "status": "ok" if rc == 0 else f"exit {rc}", "log": str(log)}
            if cmd != "export":
                outbox.mkdir(parents=True, exist_ok=True)
                subprocess.run([a.python, str(repo / "lab" / "export_results.py")], cwd=repo,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                res = Path(os.environ.get("LAB_RESULTS", repo / "lab" / "results"))
                for f in sorted(res.glob("lab_export_*.tar.gz")):
                    f.replace(outbox / f.name)
        rec["t"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        with done_p.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"  -> {rec['status']}", flush=True)
        if rec["status"] != "ok":
            break  # later jobs usually depend on earlier ones


if __name__ == "__main__":
    main()
