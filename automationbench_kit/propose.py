"""Write harness addenda from failed AutomationBench episodes. Used by every non-stock arm.

  compile-once (one call, all build-split failures):
    python propose.py compile --exports runs/stock_s1.json runs/stock_s2.json --splits splits.json \
        --model claude-sonnet-4-5 --seed 1 --out harnesses/compile_s1.txt
  best-of-k candidates: the same with --seed 1..k (then pick on the gate split with select.py)
  loop step with an edit log (same, plus every earlier attempt and how it did; writes <out>.note.txt):
    python propose.py revise --history harnesses/loophist_edits.jsonl --current ... --out harnesses/loophist_r2.txt
  skill-structured harness (the skill-ablation experiment, SKILLS.md), restricted to some domains:
    python propose.py skills --exports runs/stock_s1.json --splits splits.json --domains operations,support,hr --out harnesses/H.txt
  revise keeping the SKILL format, with extra context (worked examples or hints) for the transfer arms:
    python propose.py revise --skill-format --context harnesses/repair_examples.md --context-label "WORKED REPAIRS" ...
  loop step (one call, failures of the current harness on a minibatch):
    python propose.py revise --current harnesses/loop_r1.txt --exports runs/loop_r1_build.json --splits splits.json \
        --model claude-sonnet-4-5 --seed 2 --minibatch 25 --out harnesses/loop_r2.txt

Needs ANTHROPIC_API_KEY (anthropic SDK) or, if only OPENROUTER_API_KEY is set, uses OpenRouter (openai SDK). The proposer sees task prompts, the agent's tool calls, and which
rubric assertions failed. It never sees test-split tasks.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

MAX_WORDS = 700
NOTE_MARK = "=== CHANGE NOTE ==="
INSTRUCTIONS = """You are improving the instructions given to a workflow-automation agent. The agent works in simulated
business apps (CRM, email, Slack, spreadsheets, ticketing, accounting) through tools, and is graded by checking the
final state of those apps against a rubric. Below are tasks it attempted, what it did, and which rubric checks failed.

Write instructions to append to the agent's system prompt so that it fails less often on NEW tasks of the same
kinds. Rules:
- General rules only: no task IDs, record IDs, names or values from these examples.
- Prefer procedures (how to find and apply the governing policy, how to check work before finishing) over facts.
- At most {max_words} words. Output only the instructions."""
SKILL_FORMAT = """
Format: write between 5 and 8 SEPARATE skills. Start each with a line `SKILL <n>: <short title>`, followed by 1 to 4
sentences. Each skill must be general (useful across many kinds of task) and must stand on its own: removing any one
skill must leave the others correct and complete. Output only the skills."""


def episodes(paths, names):
    names = set(names)
    out = []
    for p in paths:
        for t in json.load(open(p))["tasks"]:
            if t["name"] in names:
                out.append(t)
    return out


def describe(t, max_chars=3500):
    user = next((m.get("content") for m in t.get("messages", []) if m.get("role") == "user"), "")
    calls = []
    for m in t.get("messages", []):
        for c in m.get("tool_calls") or []:
            f = c.get("function", c)
            calls.append(f"{f.get('name')}({str(f.get('arguments'))[:160]})")
    failed = [a.get("description") or a.get("assertion") or json.dumps(a)[:200]
              for a in t.get("assertion_results", []) if not a.get("passed") and not a.get("excluded")]
    s = (f"TASK: {str(user)[:1500]}\nAGENT TOOL CALLS: {'; '.join(calls)[:1200]}\n"
         f"FAILED CHECKS: {json.dumps(failed)[:800]}")
    return s[:max_chars]


def call(model, system, user, seed):
    import os
    if os.environ.get("OPENROUTER_API_KEY") and not os.environ.get("ANTHROPIC_API_KEY"):
        from openai import OpenAI
        c = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=os.environ["OPENROUTER_API_KEY"])
        r = c.chat.completions.create(model=model, max_tokens=2000, temperature=1.0, seed=seed,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        return r.choices[0].message.content, r.usage.prompt_tokens, r.usage.completion_tokens
    import anthropic
    client = anthropic.Anthropic()
    r = client.messages.create(model=model, max_tokens=2000, temperature=1.0, system=system,
                               messages=[{"role": "user", "content": user}], metadata={"user_id": f"seed-{seed}"})
    return r.content[0].text, r.usage.input_tokens, r.usage.output_tokens


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["compile", "revise", "skills"])
    ap.add_argument("--exports", nargs="+", required=True)
    ap.add_argument("--splits", required=True)
    ap.add_argument("--current", default=None)
    ap.add_argument("--model", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--minibatch", type=int, default=25)
    ap.add_argument("--max-examples", type=int, default=60)
    ap.add_argument("--out", required=True)
    ap.add_argument("--history", default=None, help="edit log JSONL from edit_log.py (revise only)")
    ap.add_argument("--split-name", default="build", help="split whose failures the proposer sees (never 'test')")
    ap.add_argument("--domains", default=None, help="comma list: only failures from these domains")
    ap.add_argument("--skill-format", action="store_true", help="revise: keep the SKILL <n>: format")
    ap.add_argument("--context", default=None, help="file of extra context shown before the failures")
    ap.add_argument("--context-label", default="CONTEXT")
    a = ap.parse_args()
    assert a.split_name != "test", "the proposer never sees test tasks"
    build = json.load(open(a.splits))[a.split_name]
    if a.domains:
        doms = set(a.domains.split(","))
        build = [n for n in build if n.split(".")[0] in doms]
    eps = [t for t in episodes(a.exports, build) if not t.get("passed")]
    rng = random.Random(a.seed)
    rng.shuffle(eps)
    eps = eps[: (a.minibatch if a.mode == "revise" else a.max_examples)]
    body = "\n\n---\n\n".join(describe(t) for t in eps)
    sys_prompt = INSTRUCTIONS.format(max_words=MAX_WORDS)
    if a.mode == "skills" or a.skill_format:
        sys_prompt += SKILL_FORMAT
    if a.mode == "revise":
        cur = Path(a.current).read_text() if a.current and Path(a.current).exists() else ""
        user = f"CURRENT INSTRUCTIONS:\n{cur or '(none)'}\n\nFAILED EPISODES UNDER THEM:\n\n{body}\n\nRewrite the instructions (keep what still helps)."
        if a.history is not None:
            hist = [json.loads(l) for l in Path(a.history).read_text().splitlines() if l.strip()] if Path(a.history).exists() else []
            past = "\n\n".join(
                f"ATTEMPT {h['round']} ({h['why']})\nNOTE: {h['change_note']}\nDIFF:\n{h['diff']}" for h in hist
            ) or "(none yet)"
            user = (f"EARLIER ATTEMPTS, oldest first (gate = pass rate on held-back tasks you never see; a change of one or "
                    f"two tasks can be noise):\n\n{past}\n\n{user}\nDo not repeat a rejected change unless the failed episodes "
                    f"give new evidence for it. After the instructions, write a line containing only {NOTE_MARK} and then, in under "
                    f"120 words, what you changed and which failures it targets.")
    else:
        user = f"FAILED EPISODES:\n\n{body}"
    if a.context:
        user = f"{a.context_label}:\n\n{Path(a.context).read_text().strip()}\n\n{user}"
    text, tin, tout = call(a.model, sys_prompt, user, a.seed)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    if a.history is not None and NOTE_MARK in text:
        text, note = text.split(NOTE_MARK, 1)
        Path(a.out).with_suffix(".note.txt").write_text(note.strip() + "\n")
    Path(a.out).write_text(text.strip() + "\n")
    log = Path(a.out).with_suffix(".meta.json")
    log.write_text(json.dumps({"mode": a.mode, "model": a.model, "seed": a.seed, "episodes": len(eps), "history": a.history,
                               "split": a.split_name, "domains": a.domains, "context": a.context,
                               "input_tokens": tin, "output_tokens": tout}, indent=1))
    print(f"wrote {a.out} from {len(eps)} failed episodes ({tin} in / {tout} out tokens)")


if __name__ == "__main__":
    main()
