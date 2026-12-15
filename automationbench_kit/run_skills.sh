#!/usr/bin/env bash
# Skill-ablation experiment (SKILLS.md): remove one skill from a working harness, see if the improver rediscovers it,
# and whether what it learns transfers to held-out domains. Run stage by stage: STAGE=s0|s1|s2|s3|analyze.
# Needs the baseline stage of run_all.sh first (runs/stock_s1.json, runs/stock_s2.json, splits.json).
set -euo pipefail
AB=${AB:-../../AutomationBench}
MODEL=${MODEL:?set MODEL, e.g. deepseek/deepseek-v4-flash via OpenRouter}
EFFORT=${EFFORT:-medium}
PROPOSER=${PROPOSER:?set PROPOSER (same model for every proposer call)}
CONC=${CONC:-50}
STEPS=${STEPS:-50}
AB_EXTRA=${AB_EXTRA:-}
SRC=${SRC:-operations,support,hr}            # source domains: build H, ablate, repair (fixed in SKILLS.md)
TGT=${TGT:-sales,marketing,finance}          # held-out target domains: transfer only
STAGE=${STAGE:?set STAGE}
mkdir -p runs harnesses
[[ -f harnesses/stock.txt ]] || : > harnesses/stock.txt
ab()  { uv run --project "$AB" python run_arm.py --harness "$1" -- --model "$MODEL" --max-steps "$STEPS" --max-concurrent "$CONC" --reasoning-effort "$EFFORT" $AB_EXTRA --export-json "$2" "${@:3}"
       python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print(f'[cost] {sys.argv[1]}: {len(d[\"tasks\"])} tasks, \${d[\"summary\"].get(\"total_cost\") or 0:.2f}')" "$2" | tee -a runs/cost_log.txt; }
prop() { uv run --with anthropic --with openai python propose.py "$@" --model "$PROPOSER"; }
sub()  { python3 -c "import json,sys;s=json.load(open('splits.json'))[sys.argv[1]];d=set(sys.argv[2].split(','));print(','.join(n for n in s if n.split('.')[0] in d))" "$1" "$2"; }
nskills() { python3 -c "import sys;from skills import parse;print(len(parse(open(sys.argv[1]).read())))" "$1"; }
STOCKS="runs/stock_s1.json"; [[ -f runs/stock_s2.json ]] && STOCKS="$STOCKS runs/stock_s2.json"

if [[ $STAGE == s0 ]]; then
  # The "working harness" H: 5-8 separate general skills compiled from stock failures on the SOURCE build tasks only.
  prop skills --exports $STOCKS --splits splits.json --domains "$SRC" --seed 1 --out harnesses/H.txt
  n=$(nskills harnesses/H.txt); echo "H has $n skills"; (( n >= 5 && n <= 8 )) || { echo "STOP: expected 5-8 skills, re-run s0 with another --seed"; exit 1; }
fi

if [[ $STAGE == s1 ]]; then
  # Does each skill matter? Full H twice, each one-skill-removed version once, on the source build tasks.
  BS=$(sub build "$SRC")
  for s in 1 2; do ab harnesses/H.txt runs/H_build_s$s.json --tasks "$BS"; done
  n=$(nskills harnesses/H.txt); abl=()
  for i in $(seq 1 "$n"); do
    python3 skills.py ablate --harness harnesses/H.txt --drop "$i" --out harnesses/H_minus$i.txt
    ab harnesses/H_minus$i.txt runs/H_minus${i}_build.json --tasks "$BS"
    abl+=(--ablated "$i" runs/H_minus${i}_build.json)
  done
  python3 skills.py select --splits splits.json --split build --domains "$SRC" --full runs/H_build_s1.json runs/H_build_s2.json "${abl[@]}" --out runs/selected.json
  nl=$(python3 -c "import json;print(len(json.load(open('runs/selected.json'))['load_bearing']))")
  (( nl >= 2 )) || { echo "STOP (pre-registered): only $nl load-bearing skill(s). Removing skills barely hurts, so there is nothing to rediscover. Report s0-s1."; exit 0; }
fi

if [[ $STAGE == s2 ]]; then
  # Remove each load-bearing skill; the improver sees only failures of the weakened harness; score on source GATE tasks.
  GS=$(sub gate "$SRC")
  ab harnesses/H.txt runs/H_gate.json --tasks "$GS"
  for i in $(python3 -c "import json;print(' '.join(map(str,json.load(open('runs/selected.json'))['load_bearing'])))"); do
    prop revise --skill-format --current harnesses/H_minus$i.txt --exports runs/H_minus${i}_build.json --splits splits.json \
      --domains "$SRC" --minibatch 25 --seed $((300 + i)) --out harnesses/R$i.txt
    ab harnesses/H_minus$i.txt runs/H_minus${i}_gate.json --tasks "$GS"
    ab harnesses/R$i.txt runs/R${i}_gate.json --tasks "$GS"
    python3 skills.py recovery --splits splits.json --split gate --domains "$SRC" --full runs/H_gate.json \
      --minus runs/H_minus${i}_gate.json --repaired runs/R${i}_gate.json | tee -a runs/s2_recovery.jsonl
    uv run --with anthropic --with openai python skills.py judge --removed harnesses/H.txt:$i --candidate harnesses/R$i.txt --model "$PROPOSER" | tee -a runs/s2_judge.jsonl
  done
fi

if [[ $STAGE == s3 ]]; then
  # Transfer to held-out domains. All proposer arms see the SAME 25 target build failures (seed 400).
  python3 skills.py transfer-files --selected runs/selected.json --harness harnesses/H.txt --out-dir harnesses --runs runs --domains "$SRC"
  prop revise --skill-format --current harnesses/stock.txt --exports $STOCKS --splits splits.json --domains "$TGT" --minibatch 25 --seed 400 --out harnesses/T_C.txt
  prop revise --skill-format --current harnesses/stock.txt --exports $STOCKS --splits splits.json --domains "$TGT" --minibatch 25 --seed 400 \
    --context harnesses/repair_examples.md --context-label "WORKED REPAIRS FROM OTHER WORKFLOWS" --out harnesses/T_X.txt
  prop revise --skill-format --current harnesses/stock.txt --exports $STOCKS --splits splits.json --domains "$TGT" --minibatch 25 --seed 400 \
    --context harnesses/skill_kinds.md --context-label "HABITS THAT MATTERED ON OTHER WORKFLOWS" --out harnesses/T_K.txt
  cp harnesses/library.txt harnesses/T_L.txt
  TT=$(sub test "$TGT")
  for arm in C X K L; do for s in 1 2; do ab harnesses/T_$arm.txt runs/T_${arm}_s$s.json --tasks "$TT"; done; done
fi

if [[ $STAGE == analyze ]]; then
  python3 analyze.py --splits splits.json --split test --domains "$TGT" --arm stock $STOCKS \
    --arm C runs/T_C_s1.json runs/T_C_s2.json --arm X runs/T_X_s1.json runs/T_X_s2.json \
    --arm K runs/T_K_s1.json runs/T_K_s2.json --arm L runs/T_L_s1.json runs/T_L_s2.json --out skills_results.json
  echo; cat runs/selected.json; echo; cat runs/s2_recovery.jsonl runs/s2_judge.jsonl 2>/dev/null || true
fi
