#!/usr/bin/env bash
# Sends one tiny request to each alias and prints which real model answered.
#   ./scripts/smoke-test.sh            (router on localhost:4000)
#   ROUTER=http://lab-router:4000 ./scripts/smoke-test.sh
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; source .env; set +a; fi   # else keys come from ./scripts/up.sh
ROUTER=${ROUTER:-http://localhost:4000}
for alias in lab-cheap lab-code lab-research ${EXTRA_ALIASES:-}; do
  printf '%-14s ' "$alias"
  curl -s "$ROUTER/v1/chat/completions" \
    -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H 'Content-Type: application/json' \
    -d "{\"model\":\"$alias\",\"max_tokens\":20,\"messages\":[{\"role\":\"user\",\"content\":\"Reply with the single word: pong\"}]}" \
    | jq -r 'if .error then "ERROR: \(.error.message[0:120])" else "\(.model)  ->  \(.choices[0].message.content)" end'
done
echo "(lab-frontier costs money and lab-local needs Ollama; test them with EXTRA_ALIASES=\"lab-frontier lab-local\")"
