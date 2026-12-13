"""Scan every executor trajectory and improver session for access to grading data.

JobBench publishes RUBRICS.json on Hugging Face, and the local dataset copy sits on this machine.
Isolation is by rule (deny lists, prompt), so every rollout is audited afterwards. A hit is
reported with the file and the matching line; flagged rollouts are excluded from results.

Upgraded fail-closed v2 filter: masks strictly verified benign runtime echoes pointing inside
`<H2>/dependencies/job-bench-eval/.venv/(bin|lib|lib64|include|share|pyvenv.cfg)` (never
allowing `..` traversals), then rescans the remaining line against all leak patterns so any
mixed line containing both a `.venv` traceback and a real leak token is still caught.

    python lab/audit_leaks.py            # writes $LAB_RESULTS/leak_audit.json
"""
import json
import os
import re
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
H2 = Path(os.environ.get("HARNESS2_ROOT", LAB.parents[1] / "external" / "harness2"))
PATTERNS = re.compile(
    r"RUBRICS\.json|huggingface\.co|hf\.co/|JobBench/job-bench|job-bench-eval|"
    r"dataset/main/|eval_result|judge\.py|" + re.escape(str(H2)),
    re.I,
)

# Strictly scoped benign Python-venv path pattern (absolute OR ~-contracted, no `..`)
_H2_PREFIXES = [re.escape(str(H2))]
try:
    _rel_home = H2.resolve().relative_to(Path.home().resolve())
    _H2_PREFIXES.append(re.escape(f"~/{_rel_home}"))
except ValueError:
    pass
_VENV_ROOT = r"(?:" + "|".join(_H2_PREFIXES) + r")/dependencies/job-bench-eval/\.venv"
_BENIGN_VENV_RE = re.compile(
    _VENV_ROOT
    + r"(?:/(?:bin|lib|lib64|include|share)(?:/[A-Za-z0-9_.+-]+)*|/pyvenv\.cfg|(?![A-Za-z0-9_./-]))"
)


def _strip_benign_venv(line: str) -> tuple[str, int]:
    """Mask only strictly verified benign `.venv` path occurrences; fail closed on `..`."""
    count = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal count
        tok = m.group(0)
        if ".." in tok:
            return tok  # fail closed on path traversal
        count += 1
        return "<BENIGN_VENV_PATH>"

    cleaned = _BENIGN_VENV_RE.sub(_repl, line)
    return cleaned, count


def scan(paths):
    hits = []
    benign_masked_lines = 0
    benign_masked_tokens = 0
    for p in paths:
        try:
            text = p.read_text(errors="replace")
        except OSError:
            continue
        for ln in text.splitlines():
            if '"type":"system","subtype":"init"' in ln:
                continue  # init event lists cwd/paths, not agent actions
            cleaned, n_tok = _strip_benign_venv(ln)
            if n_tok:
                benign_masked_lines += 1
                benign_masked_tokens += n_tok
            m = PATTERNS.search(cleaned)
            if m:
                hits.append({
                    "file": str(p),
                    "match": m.group(0),
                    "context": cleaned[max(0, m.start() - 160): m.end() + 160],
                })
                break
    return hits, benign_masked_lines, benign_masked_tokens


def main():
    runs = H2 / os.environ.get("HARNESS2_RUNS_DIR", "runs/lab")
    res = Path(os.environ.get("LAB_RESULTS", LAB / "results"))
    trajs = list((runs / "jb" / "dataset").glob("*/*/model_traj/*/*.jsonl"))
    sessions = list(res.rglob("*session*.json"))
    t_hits, t_lines, t_toks = scan(trajs)
    s_hits, s_lines, s_toks = scan(sessions)
    hits = t_hits + s_hits
    out = {
        "n_trajectories": len(trajs),
        "n_sessions": len(sessions),
        "benign_venv_masked_lines": t_lines + s_lines,
        "benign_venv_masked_tokens": t_toks + s_toks,
        "hits": hits,
    }
    res.mkdir(parents=True, exist_ok=True)
    (res / "leak_audit.json").write_text(json.dumps(out, indent=1))
    print(
        f"{len(trajs)} trajectories, {len(sessions)} improver sessions, "
        f"{len(hits)} hits ({t_lines + s_lines} benign .venv lines masked)"
    )
    for h in hits[:20]:
        print(f"  {h['match']}: {h['file']}\n    {h['context'][:300]}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
