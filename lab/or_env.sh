# Source this for the OpenRouter pilot:  source lab/or_env.sh
# Every model call goes through lab/or_proxy.py (127.0.0.1:8766), which holds the key, pins
# fp8/bf16 hosts and enforces the budget. Nothing here contains a credential.
LAB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
export PATH="$LAB_DIR/bin:$PATH"                       # GNU-style `timeout` on macOS
export LAB_RESULTS="$LAB_DIR/results_openrouter"        # kept apart from the Claude-based results/
export LAB_SUBSTRATE=oc                                 # Harness²'s own OpenCode shell
export LAB_IMPROVER=opencode
export LAB_MODEL_AGENT="z-ai/glm-5.3"
export LAB_MODEL_JUDGE="deepseek/deepseek-v4.1-flash"
export HARNESS2_SUBSCRIPTION=0
export HARNESS2_RUNS_DIR=runs/lab_openrouter
export HARNESS2_SOLVER_MODEL="lab/$LAB_MODEL_AGENT"
export HARNESS2_IMPROVER_MODEL="lab/$LAB_MODEL_AGENT"
export HARNESS2_PROPOSER_CHANNEL=opencode
export HARNESS2_JUDGE_MODEL="$LAB_MODEL_JUDGE"
export HARNESS2_JUDGE_BASE_URL=http://127.0.0.1:8766/v1
export HARNESS2_JUDGE_API_KEY=local-proxy-no-key
export OPENCODE_CONFIG_CONTENT="$(cat <<JSON
{"enabled_providers":["lab"],"autoupdate":false,"share":"disabled",
 "model":"lab/$LAB_MODEL_AGENT","small_model":"lab/$LAB_MODEL_AGENT",
 "provider":{"lab":{"npm":"@ai-sdk/openai-compatible","name":"OpenRouter via lab proxy",
   "options":{"baseURL":"http://127.0.0.1:8766/v1","apiKey":"local-proxy-no-key"},
   "models":{"$LAB_MODEL_AGENT":{"name":"GLM-5.3","tool_call":true,"reasoning":true,
     "limit":{"context":1000000,"output":64000}}}}}}
JSON
)"
unset OPENROUTER_API_KEY ANTHROPIC_API_KEY
