#!/usr/bin/env bash
# Start the agent's database and load the repair guides. Run again after changing a guide.
set -euo pipefail
cd "$(dirname "$0")/.."
compose() { if docker compose version >/dev/null 2>&1; then docker compose "$@"; else docker-compose "$@"; fi; }

compose -f compose.agent.yaml up -d --wait
uv run python -m oncall.guides
