"""Work Mac Phase 3 SageMaker Training & Synthesis Kit.

Modules:
  - schema: Zero-leakage unified trajectory loader for `lab/runlog.py`,
    `lab/appworld/runs.jsonl`, and JobBench `rollouts.jsonl`.
  - train_world_model: Ensemble Trajectory World Model + LCB Multi-Edit Scorer
    (`--backend lora` for SageMaker GPU, `--backend ridge_mlp` for CPU/CI).
  - train_self_hpo: Self-HPO Weight Consolidation (`Gen k -> Gen k+1`)
    experience distillation with strict soundness & zero-leakage filtering.
  - level2_verifier_synth: Cross-domain Level-2 Sound-Verifier Synthesizer
    enforcing a strict 0%-FN soundness gate and AST safety sandbox.
"""
