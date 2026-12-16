#!/usr/bin/env bash
# Prints the model ids each provider offers right now, so you can fix any
# line marked VERIFY in litellm-config.yaml.  Usage: ./scripts/list-models.sh
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; source .env; set +a; fi   # else keys come from ./scripts/up.sh
need() { command -v "$1" >/dev/null || { echo "Please install $1"; exit 1; }; }
need curl; need jq

echo "== Groq =="
curl -s https://api.groq.com/openai/v1/models -H "Authorization: Bearer $GROQ_API_KEY" | jq -r '.data[].id' | sort

echo "== NVIDIA build.nvidia.com =="
curl -s https://integrate.api.nvidia.com/v1/models -H "Authorization: Bearer $NVIDIA_API_KEY" | jq -r '.data[].id' | sort

echo "== Gemini (text models) =="
curl -s "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200" -H "x-goog-api-key: $GEMINI_API_KEY" \
  | jq -r '.models[] | select(.supportedGenerationMethods | index("generateContent")) | .name' | sed 's#models/##' | sort

echo "== OpenRouter free models =="
curl -s https://openrouter.ai/api/v1/models | jq -r '.data[].id | select(endswith(":free"))' | sort
