#!/usr/bin/env bash
# Build the dashboard and start it on http://localhost:8090. Stop with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd web && npm ci --no-fund --no-audit && npm run build)
exec uv run python -m oncall.api
