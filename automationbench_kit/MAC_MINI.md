# Running the kit on the Mac mini

Everything runs on the Mac mini; you (or Codex) connect over Tailscale SSH to start stages and check progress.

## 1. Once: keep it awake and reachable

- System Settings → Energy (or Battery → Options): prevent automatic sleep; turn on "Start up automatically after a
  power failure". Or wrap every run in `caffeinate -i` (below).
- Tailscale running with SSH enabled (`tailscale up --ssh`), so `ssh <mac-mini-name>` works from the laptop.

## 2. Once: install and fetch

```bash
xcode-select --install                      # git and compilers, if missing
curl -LsSf https://astral.sh/uv/install.sh | sh
brew install tmux                           # or install Homebrew first
mkdir -p ~/bench && cd ~/bench
git clone https://github.com/zapier/AutomationBench.git && (cd AutomationBench && uv sync)
git clone https://github.com/zshaked/procedure-rsi-harness.git && cd procedure-rsi-harness && git checkout docs/descent
```

## 3. Once: the key

```bash
cat > ~/bench/procedure-rsi-harness/automationbench_kit/.env <<'EOF'
export OPENROUTER_API_KEY=sk-or-...
export AB=$HOME/bench/AutomationBench
export MODEL=deepseek/deepseek-v4-flash            # check the exact slug on openrouter.ai/models
export PROPOSER=deepseek/deepseek-v4-flash         # model that writes harness text; same for every arm
export EFFORT=medium
export AB_EXTRA="--base-url https://openrouter.ai/api/v1 --api-key-var OPENROUTER_API_KEY"
export DOMAINS=operations,support,finance          # pilot: 3 domains
export CONC=20
EOF
chmod 600 ~/bench/procedure-rsi-harness/automationbench_kit/.env
```

Set a spending limit on the OpenRouter key (about $150 for the pilot). In OpenRouter's settings, fix which hosting
provider serves the model if the option is offered, so every run uses the same one; otherwise note the provider
shown in OpenRouter's activity log for the record.

## 4. Each stage

```bash
ssh <mac-mini-name>
tmux new -s bench            # later: tmux attach -t bench
cd ~/bench/procedure-rsi-harness/automationbench_kit && source .env
caffeinate -i env STAGE=smoke    bash run_all.sh     # 5 tasks; check it runs and read the cost line
caffeinate -i env STAGE=baseline bash run_all.sh     # the one big run; writes splits.json
caffeinate -i env STAGE=arms     bash run_all.sh
caffeinate -i env STAGE=test     bash run_all.sh
env STAGE=analyze bash run_all.sh                    # prints the comparison, writes results.json
```

Detach with `Ctrl-b d`; the run keeps going. `tail -f runs/cost_log.txt` shows spend per run as it goes.

## 5. Checks between stages

- After smoke: if `--reasoning-effort` is rejected for the chosen model, set `EFFORT=` to empty and remove the flag
  from `run_all.sh`. Multiply the smoke cost per task by about 1,500 for the pilot total.
- After baseline: the stock pass rate per domain should be between about 10% and 80%. Outside that, change model
  (below 10%) or domain (above 80%) before spending more.

## 6. Send back

`results.json`, `splits.json`, `runs/cost_log.txt`, `harnesses/*.txt`, `harnesses/*.meta.json`, and the
`runs/*_test_*.json` exports.
