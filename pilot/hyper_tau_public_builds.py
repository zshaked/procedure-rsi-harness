"""What the published hyper-tau-bench builds show. Reads only files shipped in the public repository.

  git clone --depth 1 https://github.com/sierra-research/hyper-tau-bench.git
  python3 -I hyper_tau_public_builds.py /path/to/hyper-tau-bench

The repository ships one build trajectory per release task (web/leaderboard/public/build-trajectories/relNNN.json),
each from one of the six maintainer baselines, with the number of held-out cases passed. This script tabulates pass
rates by domain and by how often the builder messaged the simulated client. It runs no model and no benchmark task.
"""
from __future__ import annotations

import collections
import glob
import json
import re
import statistics as st
import sys
from pathlib import Path

repo = Path(sys.argv[1])
axes = {}
for line in (repo / "data/tau2/hyper/tasks/MANIFEST.md").read_text().splitlines():
    m = re.match(r"\| `(\d{3})_([^`]*)` \| (\w+) \| `?([\w]+)`? \|(.*)\|(.*)\|(.*)\|(.*)\| (\w+) \|", line)
    if m:
        slot, name, dom, ev, seeded, defects, live, phr, tier = m.groups()
        axes[slot] = {"domain": dom, "evidence": ev, "client_holds_part": "hard_client" in ev, "tier": tier}

rows = []
for f in sorted(glob.glob(str(repo / "web/leaderboard/public/build-trajectories/rel[0-9][0-9][0-9].json"))):
    d = json.loads(Path(f).read_text())
    msgs = [i for i in d["items"] if i["k"] == "dev_msg"]
    rows.append({"slot": d["slot"], "builder": d["builder_label"], "passed": d["result"]["eval_passed"], "n": d["result"]["eval_total"],
                 "steps": d["stats"]["steps"], "tool_calls": d["stats"]["tool_calls"], "messages_to_client": len(msgs), **axes[d["slot"]]})


def table(title, key, sub=None):
    print(title)
    g = collections.defaultdict(list)
    for r in sub or rows:
        g[key(r)].append(r)
    for k, v in sorted(g.items(), key=lambda kv: str(kv[0])):
        print(f"  {str(k):28s} builds {len(v):2d}   cases passed {sum(r['passed'] for r in v):4d} of {sum(r['n'] for r in v):4d} "
              f"({100 * sum(r['passed'] for r in v) / sum(r['n'] for r in v):4.1f}%)   messages to client per build {st.mean(r['messages_to_client'] for r in v):.2f}")


print(f"{len(rows)} published builds, {sum(r['n'] for r in rows)} held-out cases, {sum(r['passed'] for r in rows)} passed")
print(f"held-out cases per task: min {min(r['n'] for r in rows)}, median {st.median(r['n'] for r in rows):.0f}, max {max(r['n'] for r in rows)}")
print(f"tool calls per build: median {st.median(r['tool_calls'] for r in rows):.0f}")
table("by domain", lambda r: r["domain"])
table("by builder", lambda r: r["builder"])
table("by messages sent to the client", lambda r: min(r["messages_to_client"], 3))
table("tasks where the client holds part of the requirements", lambda r: r["domain"] == "banking_knowledge", [r for r in rows if r["client_holds_part"]])
print(f"builds that never messaged the client: {sum(r['messages_to_client'] == 0 for r in rows)} of {len(rows)}; "
      f"messages in total: {sum(r['messages_to_client'] for r in rows)}")
print("most messages in one build:", max(r["messages_to_client"] for r in rows))
