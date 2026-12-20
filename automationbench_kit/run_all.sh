#!/usr/bin/env bash
# Full AutomationBench comparison. Run stage by stage (STAGE=smoke|baseline|arms|test|analyze) or all at once.
# Needs: AutomationBench cloned at $AB (uv sync done), ANTHROPIC_API_KEY set.
set -euo pipefail
AB=${AB:-../../AutomationBench}            # path to the AutomationBench checkout
MODEL=${MODEL:-claude-sonnet-5-5}           # agent being harnessed (Haiku 4.5 passes 0.5%: floor, do not use)
EFFORT=${EFFORT:-medium}                    # reasoning effort, fixed for every arm
PROPOSER=${PROPOSER:-claude-sonnet-5-5}     # model that writes harness text (same for every arm)
CONC=${CONC:-50}                            # concurrent tasks
STEPS=${STEPS:-50}
K=${K:-4}                                   # best-of-k candidates
ROUNDS=${ROUNDS:-3}                         # loop rounds (3 rounds ~ same agent episodes as K=4)
LOOP_HISTORY=${LOOP_HISTORY:-1}             # 1: also run the loop with an edit log (arm loophist) for the history ablation
STAGE=${STAGE:-all}
AB_EXTRA=${AB_EXTRA:-}                     # extra auto-bench args, e.g. OpenRouter: --base-url https://openrouter.ai/api/v1 --api-key-var OPENROUTER_API_KEY
DOMAINS=${DOMAINS:-sales,marketing,operations,support,finance,hr}
mkdir -p runs harnesses
: > harnesses/stock.txt

ab()  { uv run --project "$AB" python run_arm.py --harness "$1" -- --model "$MODEL" --max-steps "$STEPS" --max-concurrent "$CONC" --reasoning-effort "$EFFORT" $AB_EXTRA --export-json "$2" "${@:3}"
       python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print(f'[cost] {sys.argv[1]}: {len(d[\"tasks\"])} tasks, \${d[\"summary\"].get(\"total_cost\") or 0:.2f}')" "$2" | tee -a runs/cost_log.txt; }
tasks_of() { python3 -c "import json,sys;print(','.join(json.load(open('splits.json'))[sys.argv[1]]))" "$1"; }
prop() { uv run --with anthropic --with openai python propose.py "$@" --model "$PROPOSER"; }

if [[ $STAGE == smoke || $STAGE == all ]]; then
  ab harnesses/stock.txt runs/smoke.json --domains operations --num-examples 5
  python3 -c "import json;d=json.load(open('runs/smoke.json'));print('smoke ok:',len(d['tasks']),'tasks, cost',d['summary'].get('total_cost'))"
fi

if [[ $STAGE == baseline || $STAGE == all ]]; then
  # Stock harness on all 600 scored tasks, 2 seeds. Shared by every arm; also gives the noise floor.
  for s in 1 2; do ab harnesses/stock.txt runs/stock_s$s.json --domains "$DOMAINS"; done
  python3 make_splits.py runs/stock_s1.json > splits.json
fi

if [[ $STAGE == arms || $STAGE == all ]]; then
  B=$(tasks_of build); G=$(tasks_of gate)
  # 1. compile-once: one proposer call over all stock failures on the build split. No extra agent episodes.
  prop compile --exports runs/stock_s1.json runs/stock_s2.json --splits splits.json --seed 1 --out harnesses/compile.txt
  # 2. best-of-k: k compile candidates, each run once on the gate split, keep the best.
  cands=()
  for s in $(seq 1 "$K"); do
    prop compile --exports runs/stock_s1.json runs/stock_s2.json --splits splits.json --seed $((100+s)) --out harnesses/cand_$s.txt
    ab harnesses/cand_$s.txt runs/cand_${s}_gate.json --tasks "$G"
    cands+=(--cand harnesses/cand_$s.txt runs/cand_${s}_gate.json)
  done
  ab harnesses/stock.txt runs/stock_gate.json --tasks "$G"
  python3 select_best.py --splits splits.json --cand harnesses/stock.txt runs/stock_gate.json "${cands[@]}" --out harnesses/bestk.txt
  # 3. loop (propose-and-gate): revise on failures of the current harness on a build minibatch, keep only if gate pass rate does not drop.
  # 4. loophist: the same loop, but the proposer also reads an edit log of every earlier attempt (ablation of 3).
  run_loop() {  # $1 = arm name, $2 = 1 to give the proposer the edit log
    local L=$1 H=$2 hist=()
    if [[ $H == 1 ]]; then : > harnesses/${L}_edits.jsonl; hist=(--history harnesses/${L}_edits.jsonl); fi
    cp harnesses/stock.txt harnesses/${L}_cur.txt; cp runs/stock_gate.json runs/${L}_cur_gate.json; cp runs/stock_s1.json runs/${L}_cur_build.json
    for r in $(seq 1 "$ROUNDS"); do
      prop revise --current harnesses/${L}_cur.txt --exports runs/${L}_cur_build.json --splits splits.json --seed $((200+r)) --minibatch 25 ${hist[@]+"${hist[@]}"} --out harnesses/${L}_r$r.txt
      ab harnesses/${L}_r$r.txt runs/${L}_r${r}_gate.json --tasks "$G"
      python3 select_best.py --splits splits.json --cand harnesses/${L}_cur.txt runs/${L}_cur_gate.json --cand harnesses/${L}_r$r.txt runs/${L}_r${r}_gate.json --out harnesses/${L}_next.txt
      kept=0; cmp -s harnesses/${L}_next.txt harnesses/${L}_cur.txt || kept=1
      if [[ $H == 1 ]]; then
        python3 edit_log.py --log harnesses/${L}_edits.jsonl --splits splits.json --round $r \
          --current harnesses/${L}_cur.txt --proposed harnesses/${L}_r$r.txt --gate-before runs/${L}_cur_gate.json --gate-after runs/${L}_r${r}_gate.json --kept $kept
      fi
      if [[ $kept == 1 ]]; then
        cp harnesses/${L}_r$r.txt harnesses/${L}_cur.txt; cp runs/${L}_r${r}_gate.json runs/${L}_cur_gate.json
        MB=$(python3 -c "import json,random;b=json.load(open('splits.json'))['build'];random.Random($r).shuffle(b);print(','.join(b[:25]))")
        ab harnesses/${L}_cur.txt runs/${L}_cur_build.json --tasks "$MB"
      fi
    done
    cp harnesses/${L}_cur.txt harnesses/${L}.txt
  }
  run_loop loop 0
  if [[ $LOOP_HISTORY == 1 ]]; then run_loop loophist 1; fi
fi

if [[ $STAGE == test || $STAGE == all ]]; then
  T=$(tasks_of test)
  ARMS="compile bestk loop"; if [[ $LOOP_HISTORY == 1 ]]; then ARMS="$ARMS loophist"; fi
  for arm in $ARMS; do for s in 1 2; do ab harnesses/$arm.txt runs/${arm}_test_s$s.json --tasks "$T"; done; done
fi

if [[ $STAGE == analyze || $STAGE == all ]]; then
  python3 analyze.py --splits splits.json --split test \
    --arm stock runs/stock_s1.json runs/stock_s2.json \
    --arm compile runs/compile_test_s1.json runs/compile_test_s2.json \
    --arm bestk runs/bestk_test_s1.json runs/bestk_test_s2.json \
    --arm loop runs/loop_test_s1.json runs/loop_test_s2.json \
    $( if [[ $LOOP_HISTORY == 1 ]]; then echo --arm loophist runs/loophist_test_s1.json runs/loophist_test_s2.json; fi ) --out results.json
fi
