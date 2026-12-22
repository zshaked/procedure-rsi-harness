"""Offline checks for the versioned AppWorld baseline contract (no model calls, no AppWorld).

    python3 lab/test_aw_baseline.py
"""
import ast
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB / "appworld_lab"))
import baseline as B  # noqa: E402

F = "```"
REPLIES = {
    "ok": f"I will look.\n{F}python\nprint(1)\n{F}",
    "ok_py": f"{F}py\nprint(1)\n{F}",
    "ok_extra_blocks": f"{F}python\nprint(1)\n{F}\nOutput:\n{F}python\nprint(2)\n{F}",
    "no_fence": "I think the task is done.",
    "empty_reply": "  \n",
    "unlabelled_fence": f"{F}\nprint(1)\n{F}",
    "lone_closing_fence": f"print(1)\n{F}",
    "unclosed_block": f"{F}python\nprint(1)\n",
    "empty_block": f"{F}python\n\n{F}",
    "other_language": f"{F}bash\nls\n{F}",
}


def agent_source():
    return (LAB / "appworld_lab" / "agent.py").read_text()


def agent_constants():
    """SYSTEM, STOP and code_of from agent.py without importing it (it needs the lab's llm module)."""
    tree = ast.parse(agent_source())
    ns = {"re": __import__("re")}
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in ("SYSTEM", "STOP"):
            exec(compile(ast.Module([node], []), "agent", "exec"), ns)
        if isinstance(node, ast.FunctionDef) and node.name == "code_of":
            node.returns = None
            node.args.args[0].annotation = None
            exec(compile(ast.Module([node], []), "agent", "exec"), ns)
    return ns


def test_legacy_contract_is_the_archived_baseline():
    ns, c = agent_constants(), B.get("aw-base-0")
    assert c.system == ns["SYSTEM"], "aw-base-0 prompt drifted from agent.SYSTEM"
    assert list(c.stop) == ns["STOP"] and c.obs_char_limit == 6000
    src = agent_source()
    for name, reply in REPLIES.items():
        act, old = c.parse_action(reply), ns["code_of"](reply)
        assert act.code == (old if old else None), name   # archived loop: `if code`
        if act.code is None:
            assert c.format_feedback(act) in src, "aw-base-0 feedback drifted from agent.py"
    long = "x" * 6500
    assert c.clip(long) == long[:6000] + "\n...[truncated 500 chars]" and c.clip("x" * 6000) == "x" * 6000


def test_candidate_runs_only_explicit_blocks_and_same_text_as_legacy():
    old, new = B.get("aw-base-0"), B.get("aw-base-1", 6000)
    for name, reply in REPLIES.items():
        a = new.parse_action(reply)
        want = {"ok_py": "ok", "lone_closing_fence": "unlabelled_fence", "other_language": "unlabelled_fence"}
        assert a.status == want.get(name, name), (name, a.status)
        if a.code is not None:
            assert a.code == old.parse_action(reply).code, name   # never anything legacy would not run
    for name in ("unlabelled_fence", "lone_closing_fence", "unclosed_block", "no_fence", "other_language",
                 "empty_reply", "empty_block"):
        assert new.parse_action(REPLIES[name]).code is None, f"inferred fragment executed: {name}"


def test_feedback_is_targeted_and_only_for_misses():
    c = B.get("aw-base-1f", 4000)
    seen = set()
    for status in B.MISS:
        fb = c.format_feedback(B.Action(None, status))
        assert fb.startswith("Nothing was run") and "```python" in fb
        seen.add(fb)
    assert len(seen) == len(B.MISS), "each miss type needs its own message"
    try:
        c.format_feedback(B.Action("print(1)", "ok"))
        raise AssertionError("feedback given for a runnable action")
    except ValueError:
        pass


def test_format_and_answer_switches_are_independent():
    v0, f, a, both = (B.get("aw-base-0"), B.get("aw-base-1f", 6000), B.get("aw-base-1a", 6000),
                      B.get("aw-base-1", 6000))
    ans0, ans1 = B._ANSWER["v0"], B._ANSWER["v1"]
    assert v0.system.endswith(ans0) and f.system.endswith(ans0)
    assert a.system.endswith(ans1) and both.system.endswith(ans1)
    assert a.system[: -len(ans1)] == v0.system[: -len(ans0)], "answer-only version changed the format text"
    assert f.system[: -len(ans0)] == both.system[: -len(ans1)]
    assert "both" in ans1, "answer rule must cover a task that needs a change and an answer"
    reply = REPLIES["unlabelled_fence"]
    assert a.format_feedback(a.parse_action(reply)) == v0.format_feedback(v0.parse_action(reply))
    assert a.parse_action(REPLIES["empty_block"]).code is None


def test_identity_is_deterministic_and_separates_every_setting():
    ids = [B.get("aw-base-0").identity()] + [B.get(v, n).identity()
                                              for v in ("aw-base-1f", "aw-base-1a", "aw-base-1") for n in (4000, 6000)]
    assert len({i["hash"] for i in ids}) == len(ids), "two different contracts share a hash"
    assert B.get("aw-base-1", 4000).identity() == B.get("aw-base-1", 4000).identity()
    for i in ids:
        for key in ("version_id", "parser", "feedback", "obs_char_limit", "stop", "system_sha", "hash"):
            assert key in i, key


def test_boundary_guard_is_separate_and_versioned():
    second_opener = f"{F}python\nprint(1)\n{F}python\nprint(2)\n{F}"      # opener read as the closer
    inline = f'{F}python\nprint("{F}")\nprint(2)\n{F}'                     # fence inside a line of code
    trailing = f"{F}python\nprint(1)\n{F}Now I will wait for the result."
    clean_two = REPLIES["ok_extra_blocks"]
    for base, cap in (("aw-base-0", None), ("aw-base-1f", 6000), ("aw-base-1a", 6000), ("aw-base-1", 6000)):
        plain, g = B.get(base, cap), B.get(base + "+g1", cap)
        assert plain.system == g.system and plain.identity()["hash"] != g.identity()["hash"]
        assert g.identity()["boundary_guard"] == "g1" and plain.identity()["boundary_guard"] == "g0"
        assert g.identity()["parser_sha"] != plain.identity()["parser_sha"]
        assert g.parse_action(trailing) == plain.parse_action(trailing)   # prose after the closer is fine
        for reply in (second_opener, inline):
            assert plain.parse_action(reply).code is not None          # without the guard: as archived
            a = g.parse_action(reply)
            assert a.code is None and a.status == "ambiguous_boundary"
            assert g.format_feedback(a)
        for name in ("ok", "ok_py", "ok_extra_blocks"):                    # clean replies are untouched
            assert g.parse_action(REPLIES[name]) == plain.parse_action(REPLIES[name]), name
        assert g.parse_action(clean_two).status == "ok_extra_blocks"
    assert "unclear" in B.get("aw-base-1+g1", 6000).format_feedback(B.Action(None, "ambiguous_boundary"))


def test_contract_refuses_instruction_override():
    src = agent_source()
    guard = src.index("if bc and (instruction_override or check_code):")
    assert guard < src.index("with AppWorld("), "override must be refused before the world is entered"
    assert "raise ValueError" in src[guard: guard + 400]


def test_miss_and_recovery_summaries():
    e = B.episode_summary(["ok", "no_fence", "unlabelled_fence", "ok", "empty_reply", "ok_extra_blocks"],
                          completed=True, error=False)
    assert (e["n_valid_actions"], e["n_misses"], e["max_consecutive_misses"]) == (3, 3, 2)
    assert e["had_miss"] and e["miss_recovered"] and e["next_step_recovered_misses"] == 2
    assert e["terminated_reason"] == "completed" and sum(e["status_counts"].values()) == e["steps"] == 6
    stuck = B.episode_summary(["ok", "no_code", "no_code"], completed=False, error=False)   # legacy labels
    assert stuck["had_miss"] and not stuck["miss_recovered"] and stuck["terminated_reason"] == "max_turns"
    cut = B.episode_summary(["ok"], completed=True, error=True)            # error wins over completed
    assert cut["terminated_reason"] == "interrupted_error" and not cut["had_miss"]
    none = B.episode_summary([], completed=False, error=True)
    assert none["steps"] == 0 and none["max_consecutive_misses"] == 0
    arm = B.arm_summary([e, stuck, cut, none], [True, False, False, False])
    assert arm["episodes_assigned"] == 4 and arm["episodes_interrupted_error"] == 2
    assert arm["episodes_completed"] + arm["episodes_max_turns"] + arm["episodes_interrupted_error"] == 4
    assert (arm["episodes_with_miss"], arm["episodes_with_miss_recovered"], arm["episodes_with_miss_solved"]) == (2, 1, 1)
    assert arm["total_steps"] == 10 and arm["total_misses"] == 5 and arm["mean_max_consecutive_misses"] == 1.0
    assert sum(arm["status_counts"].values()) == arm["total_steps"]


def test_no_silent_fallback():
    for bad in (lambda: B.get("aw-base-9"), lambda: B.get("aw-base-1+g2", 6000), lambda: B.get("aw-base-1", True),
                lambda: B.get("aw-base-1"), lambda: B.get("aw-base-1", 0),
                lambda: B.get("aw-base-0", 4000)):
        try:
            bad()
            raise AssertionError("accepted an unknown or under-specified contract")
        except (KeyError, ValueError):
            pass


def test_agent_default_path_is_untouched():
    src = agent_source()
    assert "contract: str | None = None" in src and 'default=""' in src
    assert "code = code_of(r[\"text\"])" in src and "obs[:6000]" in src, "archived loop removed"
    assert "bc.system if bc else SYSTEM" in src and "if bc else STOP" in src


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
