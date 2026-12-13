# Source this to run the lab against your own OpenAI-compatible endpoints (company gateway,
# OpenAI, a vLLM/TGI/SageMaker open-weight endpoint, or bedrock_shim.py for Bedrock models).
#
# The AGENT never sees a key: start lab/key_proxy.py first (it holds the key), e.g.
#   python lab/key_proxy.py --upstream https://.../v1 --key-env MY_AGENT_KEY --models <model id> --port 8770 &
# The JUDGE key is passed only to the judge subprocess (Harness² scrubs it from the agent).
#
#   export LAB_AGENT_MODEL=<model id>   [LAB_AGENT_PROXY_PORT=8770]
#   [export LAB_IMPROVER_MODEL=<model id>]   # optional stronger curator, same endpoint/proxy; allow it in --models
#   export LAB_JUDGE_BASE_URL=https://.../v1   LAB_JUDGE_MODEL=<model id>   LAB_JUDGE_KEY_ENV=MY_JUDGE_KEY
#   export LAB_RUN_NAME=bedrock_glm            # results go to lab/results_<name>
#   source lab/endpoints_env.sh
#
# Keys are read from the env vars you name; this file never contains a credential.
LAB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
: "${LAB_AGENT_MODEL:?set LAB_AGENT_MODEL}"
LAB_AGENT_BASE_URL="http://127.0.0.1:${LAB_AGENT_PROXY_PORT:-8770}/v1"
: "${LAB_JUDGE_BASE_URL:?set LAB_JUDGE_BASE_URL}" "${LAB_JUDGE_MODEL:?set LAB_JUDGE_MODEL}"
: "${LAB_RUN_NAME:=endpoints}"
: "${LAB_IMPROVER_MODEL:=$LAB_AGENT_MODEL}"
export PATH="$LAB_DIR/bin:$PATH"
export LAB_RESULTS="$LAB_DIR/results_$LAB_RUN_NAME"
export LAB_SUBSTRATE=oc LAB_IMPROVER=opencode HARNESS2_SUBSCRIPTION=0
export HARNESS2_RUNS_DIR="runs/lab_$LAB_RUN_NAME"
export HARNESS2_SOLVER_MODEL="lab/$LAB_AGENT_MODEL" HARNESS2_IMPROVER_MODEL="lab/$LAB_IMPROVER_MODEL"
export HARNESS2_PROPOSER_CHANNEL=opencode
export HARNESS2_JUDGE_MODEL="$LAB_JUDGE_MODEL" HARNESS2_JUDGE_BASE_URL="$LAB_JUDGE_BASE_URL"
export HARNESS2_JUDGE_API_KEY="$(printenv "${LAB_JUDGE_KEY_ENV:-_NONE_}" || echo no-key)"
_lab_model() { echo "\"$1\":{\"name\":\"$1\",\"tool_call\":true,\"reasoning\":true,\"limit\":{\"context\":${LAB_AGENT_CONTEXT:-200000},\"output\":${LAB_AGENT_MAX_OUT:-32000}}}"; }
LAB_MODELS_JSON="$(_lab_model "$LAB_AGENT_MODEL")"
[ "$LAB_IMPROVER_MODEL" != "$LAB_AGENT_MODEL" ] && LAB_MODELS_JSON="$LAB_MODELS_JSON,$(_lab_model "$LAB_IMPROVER_MODEL")"
export OPENCODE_CONFIG_CONTENT="$(cat <<JSON
{"enabled_providers":["lab"],"autoupdate":false,"share":"disabled",
 "model":"lab/$LAB_AGENT_MODEL","small_model":"lab/$LAB_AGENT_MODEL",
 "provider":{"lab":{"npm":"@ai-sdk/openai-compatible","name":"lab endpoint",
   "options":{"baseURL":"$LAB_AGENT_BASE_URL","apiKey":"local-proxy-no-key"},
   "models":{$LAB_MODELS_JSON}}}}
JSON
)"
unset OPENAI_API_KEY ANTHROPIC_API_KEY OPENROUTER_API_KEY
echo "agent: $LAB_AGENT_MODEL @ $LAB_AGENT_BASE_URL | improver: $LAB_IMPROVER_MODEL | judge: $LAB_JUDGE_MODEL @ $LAB_JUDGE_BASE_URL | results: $LAB_RESULTS"
