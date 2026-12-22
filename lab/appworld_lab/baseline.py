"""Versioned baseline contract for the AppWorld code-acting agent (opt-in; defaults unchanged).

A contract fixes everything the agent loop decides about a reply: the system prompt, the stop
strings, how a reply becomes an action, what the model is told when no action was found, and
how much of an observation it sees. It has a version id and a hash over all of those, so a run
log can say exactly which baseline produced a row, and so the harness path (agent.py) and the
weight-training path can use the same one instead of keeping copies that drift.

    aw-base-0    the baseline as archived: same prompt, parser, feedback and 6,000-char cap
    aw-base-1f   format change only   (explicit block rule + feedback that names the problem)
    aw-base-1a   answer change only   (covers "change and answer" tasks)
    aw-base-1    both

The two switches are independent on purpose: they fix different failures and must be measured
apart. Versions other than aw-base-0 need the observation cap stated by the caller.

Any version can carry the boundary guard by adding "+g1" to its id (aw-base-0+g1, aw-base-1+g1):
the first block is refused when the fence that ends it is followed by a bare label (a second
```python opener read as the first block's end) or sits inside a line of code.
The guard is for new runs and should be the same in every arm of a comparison; plain aw-base-0
stays the archived reference.

Rules the candidate parser keeps:
- It runs only an explicit, closed ```python block. It never runs an inferred fragment
  (an unlabelled fence, an unclosed block, bare code in prose).
- Whatever it runs is the same text aw-base-0 would have run for that reply. It differs from
  aw-base-0 only in refusing a whitespace-only block and in what it says after a miss.

No model calls, no AppWorld import. python3 lab/test_aw_baseline.py
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

_HEAD = """You are an AI assistant who completes tasks for a person (your supervisor) by operating
their apps through Python code. You act in a Python REPL where the variable `apis` gives access
to every app's API.

"""
_FORMAT = {
    "v0": "Work in small steps. In each reply, write exactly one ```python code block, then stop and wait: you\n"
          "will see what it prints. Never write the output yourself.",
    "v1": "Work in small steps. In each reply, write exactly one code block, then stop and wait: you\n"
          "will see what it prints. The block must open with a line that is exactly ```python and close\n"
          "with a line that is exactly ```. Only that block is run; code outside it, or in a block\n"
          "without the python label, is not run. Never write the output yourself.",
}
_CALLS = """ Useful calls:
- apis.api_docs.show_app_descriptions()
- apis.api_docs.show_api_descriptions(app_name="...")
- apis.api_docs.show_api_doc(app_name="...", api_name="...")
- apis.supervisor.show_account_passwords() and apis.supervisor.show_profile() for credentials
  and personal details; log in to an app with its login API before using its other APIs.

Always look up an API's documentation before calling it. Check results before moving on; many
APIs are paginated. Do not guess values you can look up. """
_ANSWER = {
    "v0": "When the task is done, call\n"
          "apis.supervisor.complete_task(answer=...) with the answer if the task asks a question, or\n"
          "apis.supervisor.complete_task() if it does not.",
    "v1": "When the task is done, call\n"
          "apis.supervisor.complete_task(...). Pass answer=... only if the task asks you for information,\n"
          "and pass just the requested value. If the task only asks you to do something, call it with\n"
          "no answer. If it asks for both, do the action first and then pass the requested value.",
}
_STOP = ("```output", "Output:\n```")
_PY_BLOCK = re.compile(r"```(?:python|py)\s*\n(.*?)```", re.S)   # aw-base-0 rule: first closed block
_PY_OPEN = re.compile(r"```(?:python|py)\s*\n")

_FEEDBACK_V0 = "No ```python block found. Reply with exactly one python code block."
_RULE = " Reply with exactly one block that opens with a ```python line and closes with a ``` line."
_FEEDBACK_V1 = {
    "empty_reply": "Nothing was run: your reply was empty." + _RULE,
    "no_fence": "Nothing was run: your reply had no code block." + _RULE,
    "unlabelled_fence": "Nothing was run: your code fence did not have the python label." + _RULE,
    "unclosed_block": "Nothing was run: your ```python block was never closed, so the reply may have "
                      "been cut off. Send one shorter, complete block." + _RULE,
    "empty_block": "Nothing was run: your ```python block was empty." + _RULE,
}
_FEEDBACK_G1 = ("Nothing was run: the end of your ```python block was unclear. Close it with a line that is "
                "exactly ``` before starting anything else." + _RULE)
MISS = tuple(_FEEDBACK_V1) + ("ambiguous_boundary",)


@dataclass(frozen=True)
class Action:
    code: str | None      # text to execute, or None when nothing may be run
    status: str           # "ok", "ok_extra_blocks", or one of MISS


@dataclass(frozen=True)
class Contract:
    version_id: str
    format: str           # key into _FORMAT; also selects parser and feedback
    answer: str           # key into _ANSWER
    obs_char_limit: int
    stop: tuple = _STOP
    guard: str = "g0"     # "g1": refuse a block whose end fence is labelled or inside a code line

    @property
    def system(self) -> str:
        return _HEAD + _FORMAT[self.format] + _CALLS + _ANSWER[self.answer]

    def parse_action(self, reply: str) -> Action:
        m = _PY_BLOCK.search(reply or "")
        if m:
            # aw-base-0 skipped only a block with nothing at all in it (`if code`)
            if not (m.group(1) if self.format == "v0" else m.group(1).strip()):
                return Action(None, "empty_block")
            if self.guard == "g1" and ambiguous_boundary(reply, m):
                return Action(None, "ambiguous_boundary")
            extra = len(_PY_BLOCK.findall(reply)) > 1
            return Action(m.group(1), "ok_extra_blocks" if extra else "ok")
        if not (reply or "").strip():
            return Action(None, "empty_reply")
        if _PY_OPEN.search(reply):
            return Action(None, "unclosed_block")
        return Action(None, "unlabelled_fence" if "```" in reply else "no_fence")

    def format_feedback(self, action: Action) -> str:
        if action.code is not None:
            raise ValueError("feedback is only for replies with no action")
        if self.format == "v0":
            return _FEEDBACK_V0
        return _FEEDBACK_G1 if action.status == "ambiguous_boundary" else _FEEDBACK_V1[action.status]

    def clip(self, obs: str) -> str:
        n = self.obs_char_limit
        return obs if len(obs) <= n else obs[:n] + f"\n...[truncated {len(obs) - n} chars]"

    def identity(self) -> dict:
        """Everything that defines the contract, plus a hash over it. Goes in the run record."""
        fb = {"v0": _FEEDBACK_V0}.get(self.format) or json.dumps(_FEEDBACK_V1, sort_keys=True)
        if self.format != "v0" and self.guard == "g1":
            fb += _FEEDBACK_G1
        d = {"version_id": self.version_id, "format": self.format, "answer": self.answer,
             "parser": f"first_closed_python_block/{self.format}/{self.guard}", "boundary_guard": self.guard,
             "feedback": f"feedback/{self.format}",
             "obs_char_limit": self.obs_char_limit, "stop": list(self.stop),
             "system_sha": hashlib.sha256(self.system.encode()).hexdigest()[:16],
             "feedback_sha": hashlib.sha256(fb.encode()).hexdigest()[:16],
             "parser_sha": hashlib.sha256((_PY_BLOCK.pattern + _PY_OPEN.pattern + self.guard).encode()).hexdigest()[:16]}
        d["hash"] = hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]
        return d


def ambiguous_boundary(reply: str, m: re.Match) -> bool:
    """True when the fence that ends the first block may not be a closing fence: the rest of its
    line is a bare label (```python, so it is really the next block's opener) or it sits inside
    a line of code. Prose after a closing fence on the same line is not ambiguous and is allowed."""
    body, rest = m.group(1), reply[m.end():].split("\n", 1)[0]
    return bool(re.fullmatch(r"[\w+-]+\s*", rest)) or (body != "" and not body.endswith("\n"))


_VERSIONS = {"aw-base-0": ("v0", "v0"), "aw-base-1f": ("v1", "v0"),
             "aw-base-1a": ("v0", "v1"), "aw-base-1": ("v1", "v1")}
LEGACY, LEGACY_OBS_LIMIT = "aw-base-0", 6000


def get(version_id: str, obs_char_limit: int | None = None) -> Contract:
    """Look up a contract. Unknown ids raise: there is no silent fall-back to an older version."""
    base, _, guard = version_id.partition("+")
    if base not in _VERSIONS or guard not in ("", "g1"):
        raise KeyError(f"unknown baseline contract {version_id!r}; known: {sorted(_VERSIONS)}, each with or without +g1")
    fmt, ans = _VERSIONS[base]
    if isinstance(obs_char_limit, bool):
        raise ValueError("obs_char_limit must be a number of characters")
    if base == LEGACY:
        if obs_char_limit not in (None, LEGACY_OBS_LIMIT):
            raise ValueError(f"{LEGACY} is the archived baseline; its cap is {LEGACY_OBS_LIMIT}")
        obs_char_limit = LEGACY_OBS_LIMIT
    elif not isinstance(obs_char_limit, int) or obs_char_limit <= 0:
        raise ValueError(f"{version_id} needs an explicit obs_char_limit")
    return Contract(version_id, fmt, ans, obs_char_limit, guard=guard or "g0")


# --- miss and recovery diagnostics, same on the harness path and the weight path (no raw text) ---

VALID = ("ok", "ok_extra_blocks")


def episode_summary(statuses, *, completed: bool, error: bool) -> dict:
    """Summarise one episode from its per-step action statuses.

    statuses: one entry per model reply, in order. Old runs without a contract can pass "ok" for a
    step whose code was run and "no_code" for any miss. completed: the task's completion call
    happened (even on the last allowed step). error: the episode stopped on a harness or
    transport error. terminated_reason is "interrupted_error" if error, else "completed" if
    completed, else "max_turns"."""
    s = list(statuses)
    valid = [x in VALID for x in s]
    first_miss = valid.index(False) if False in valid else None
    run = longest = 0
    for v in valid:
        run = 0 if v else run + 1
        longest = max(longest, run)
    return {"steps": len(s), "status_counts": dict(sorted((k, s.count(k)) for k in set(s))),
            "n_valid_actions": sum(valid), "n_misses": len(s) - sum(valid),
            "had_miss": first_miss is not None,
            "miss_recovered": first_miss is not None and any(valid[first_miss + 1:]),
            "next_step_recovered_misses": sum(1 for a, b in zip(valid, valid[1:]) if not a and b),
            "max_consecutive_misses": longest,
            "terminated_reason": "interrupted_error" if error else "completed" if completed else "max_turns"}


def arm_summary(episodes, solved) -> dict:
    """Aggregate episode summaries for one arm. Every assigned episode stays in the denominator,
    interrupted ones included. solved: one bool per episode (full solve)."""
    eps, solved = list(episodes), list(solved)
    assert len(eps) == len(solved)
    counts: dict = {}
    for e in eps:
        for k, v in e["status_counts"].items():
            counts[k] = counts.get(k, 0) + v
    n = len(eps)
    out = {"episodes_assigned": n, "status_counts": dict(sorted(counts.items())),
           "total_steps": sum(e["steps"] for e in eps),
           "total_valid_actions": sum(e["n_valid_actions"] for e in eps),
           "total_misses": sum(e["n_misses"] for e in eps),
           "episodes_with_miss": sum(e["had_miss"] for e in eps),
           "episodes_with_miss_recovered": sum(e["miss_recovered"] for e in eps),
           "episodes_with_miss_solved": sum(e["had_miss"] and ok for e, ok in zip(eps, solved)),
           "episodes_solved": sum(map(bool, solved)),
           "next_step_recovered_misses": sum(e["next_step_recovered_misses"] for e in eps),
           "mean_max_consecutive_misses": (sum(e["max_consecutive_misses"] for e in eps) / n) if n else None}
    for reason in ("completed", "max_turns", "interrupted_error"):
        out[f"episodes_{reason}"] = sum(e["terminated_reason"] == reason for e in eps)
    return out
