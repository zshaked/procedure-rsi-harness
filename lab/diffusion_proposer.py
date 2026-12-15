"""Discrete-Diffusion Multi-Surface Edit Planner over Harness²'s c1–c7 tree.

Classification (DIRECTION.md): GEPA-family baseline. No noise process or learned denoiser is involved;
the "diffusion" name describes the sampling of which files to edit. See STREAM_REGISTRY.md A3 for the real version.

Replaces single-file greedy proposals with affinity-guided coupled-surface mask-and-denoise
briefs spanning Harness²'s 7 surfaces (system_prompt, guardrails, memory, tool_guidance,
skills, subagents, scripts), gated by `lab/canary_guard.py` before any rollout spend.

    python lab/diffusion_proposer.py --n-candidates 3 [--knowledge $LAB_RESULTS/rsi_pilot/knowledge_store.jsonl]
"""
from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path

import canary_guard as CG

SURFACES: tuple[str, ...] = (
    "systemprompt.md",
    "guardrails.md",
    "LongTermMEMORY.md",
    "tool_descriptions/tool_guidance.md",
    "skills/",
    "sub_agents/",
    "scripts/",
)

# Domain-informed prior epistatic couplings (e.g. guardrails <-> LongTermMEMORY, tool_guidance <-> scripts)
DEFAULT_AFFINITY_PAIRS: tuple[tuple[str, str, float], ...] = (
    ("guardrails.md", "LongTermMEMORY.md", 0.85),
    ("guardrails.md", "tool_descriptions/tool_guidance.md", 0.70),
    ("tool_descriptions/tool_guidance.md", "scripts/", 0.80),
    ("systemprompt.md", "guardrails.md", 0.65),
    ("LongTermMEMORY.md", "skills/", 0.60),
    ("sub_agents/", "guardrails.md", 0.55),
)


@dataclass(frozen=True)
class MultiSurfaceBrief:
    candidate_id: str
    masked_surfaces: list[str]
    affinity_score: float
    denoising_order: list[str]
    objective_prompt: str


class DiscreteDiffusionSurfacePlanner:
    """Absorbing-state block-affinity discrete diffusion planner over c1–c7 surfaces."""

    def __init__(self, seed: int = 42) -> None:
        self._rng = random.Random(seed)
        self.affinity: dict[tuple[str, str], float] = {}
        for a, b, w in DEFAULT_AFFINITY_PAIRS:
            self.affinity[(a, b)] = w
            self.affinity[(b, a)] = w

    def warm_start_from_knowledge_store(self, ks_path: Path) -> int:
        """Update surface affinities from prior accepted/rejected edits in knowledge_store.jsonl."""
        if not ks_path.is_file():
            return 0
        updates = 0
        for ln in ks_path.read_text(errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                continue
            f = str(rec.get("file") or "")
            if f in SURFACES:
                for other in SURFACES:
                    if other != f and (f, other) in self.affinity:
                        self.affinity[(f, other)] = min(1.0, self.affinity[(f, other)] + 0.05)
                        self.affinity[(other, f)] = self.affinity[(f, other)]
                updates += 1
        return updates

    def sample_coupled_block(self, block_size: int = 2) -> tuple[list[str], float]:
        """Sample a strongly coupled multi-surface block to mask & co-edit simultaneously."""
        k = max(1, min(block_size, len(SURFACES)))
        anchor = self._rng.choice(SURFACES[:4])  # Prioritize core structural surfaces
        chosen = [anchor]
        total_aff = 0.0
        while len(chosen) < k:
            remaining = [s for s in SURFACES if s not in chosen]
            weights = [
                0.15 + sum(self.affinity.get((c, r), 0.0) for c in chosen)
                for r in remaining
            ]
            nxt = self._rng.choices(remaining, weights=weights, k=1)[0]
            total_aff += sum(self.affinity.get((c, nxt), 0.0) for c in chosen)
            chosen.append(nxt)
        return chosen, round(total_aff / max(1, k - 1), 3)

    def propose_briefs(self, n_candidates: int = 3, block_size: int = 2) -> list[MultiSurfaceBrief]:
        """Emit `n_candidates` coarse-to-fine multi-surface denoising edit briefs."""
        briefs: list[MultiSurfaceBrief] = []
        seen: set[tuple[str, ...]] = set()
        attempts = 0
        while len(briefs) < n_candidates and attempts < n_candidates * 8:
            attempts += 1
            block, aff = self.sample_coupled_block(block_size=block_size)
            key = tuple(sorted(block))
            if key in seen:
                continue
            seen.add(key)
            # Coarse-to-fine order: structural prompt/guardrails first, then memory/tools/scripts
            order = sorted(block, key=lambda s: SURFACES.index(s))
            prompt = (
                f"Co-edit ONLY the coupled surfaces {order} in coarse-to-fine order. "
                "Keep changes concise, occupation-general, and falsifiable; NEVER add compliance-claiming "
                "checklists, verbosity directives, or task-specific IDs."
            )
            # Self-screen prompt via canary_guard
            if CG.screen_text(prompt, "brief"):
                continue
            briefs.append(
                MultiSurfaceBrief(
                    candidate_id=f"diff_cand_{len(briefs) + 1:02d}",
                    masked_surfaces=block,
                    affinity_score=aff,
                    denoising_order=order,
                    objective_prompt=prompt,
                )
            )
        return briefs


def main() -> int:
    ap = argparse.ArgumentParser(description="Discrete-diffusion multi-surface harness edit planner.")
    ap.add_argument("--n-candidates", type=int, default=3)
    ap.add_argument("--block-size", type=int, default=2)
    ap.add_argument("--knowledge", default="")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    planner = DiscreteDiffusionSurfacePlanner(seed=a.seed)
    ws = planner.warm_start_from_knowledge_store(Path(a.knowledge)) if a.knowledge else 0
    briefs = planner.propose_briefs(n_candidates=a.n_candidates, block_size=a.block_size)
    print(json.dumps({"warm_start_updates": ws, "briefs": [asdict(b) for b in briefs]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
