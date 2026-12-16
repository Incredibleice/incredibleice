#!/usr/bin/env bash
# Start the router (or any command) with every lab key in its environment.
# Keys come from Infisical (project ai-lab), with harness/.env as a local
# fallback. Nothing is written to disk. Setup: README "Secrets".
#
#   ./scripts/up.sh                                 # docker compose up -d
#   ./scripts/up.sh python harness/bench.py         # anything else
#   ./scripts/up.sh python harness/labsecrets.py    # show where keys come from
set -euo pipefail
cd "$(dirname "$0")/.."
if [ $# -eq 0 ]; then set -- docker compose up -d; fi
exec python3 harness/labsecrets.py run -- "$@"
