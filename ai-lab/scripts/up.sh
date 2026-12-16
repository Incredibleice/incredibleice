#!/usr/bin/env bash
# Start the router with every key pulled from Bitwarden Secrets Manager.
# Nothing is written to disk: bws injects the secrets as environment
# variables for this one command only.
#
# One-time setup (see README "Secrets"):
#   1. In Bitwarden Secrets Manager, create project "ai-lab" and add secrets
#      named exactly like the variables in .env.example (GROQ_API_KEY, ...).
#   2. Create a machine account with read access to that project and copy
#      its access token.
#   3. Store the token in your OS keychain, not in a file in this repo:
#        Linux:   secret-tool store --label=bws service bws account ai-lab
#        macOS:   security add-generic-password -s bws -a ai-lab -w
#        Windows: use the Credential Manager, or set BWS_ACCESS_TOKEN per session
#   4. Put the project id in BWS_PROJECT_ID (not secret) or pass it below.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v bws >/dev/null || { echo "Install the Bitwarden Secrets Manager CLI (bws) first."; exit 1; }

if [ -z "${BWS_ACCESS_TOKEN:-}" ]; then
  if command -v secret-tool >/dev/null; then
    BWS_ACCESS_TOKEN=$(secret-tool lookup service bws account ai-lab || true)
  elif command -v security >/dev/null; then
    BWS_ACCESS_TOKEN=$(security find-generic-password -s bws -a ai-lab -w 2>/dev/null || true)
  fi
fi
: "${BWS_ACCESS_TOKEN:?Set BWS_ACCESS_TOKEN or store it in the OS keychain (see top of this script)}"
: "${BWS_PROJECT_ID:?Set BWS_PROJECT_ID to the id of your ai-lab project in Bitwarden}"
export BWS_ACCESS_TOKEN

# Any extra arguments replace the default command, e.g.
#   ./scripts/up.sh python harness/bench.py
if [ $# -eq 0 ]; then set -- docker compose up -d; fi
# bws runs the command through a shell, so pass it as one string.
exec bws run --project-id "$BWS_PROJECT_ID" -- "$*"
