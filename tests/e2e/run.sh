#!/usr/bin/env bash
# Usage: run.sh CODE_DIR    (CODE_DIR is the repo root)
# TWO_STARTS=1 adds two gateways that start at the same moment, for test_two_gateways_make_one_permission_store.
# SKIP_MCP=1 leaves the MCP server out. PYTEST_ADDOPTS="-k email" selects tests. OUT is where results go.
set -euo pipefail
CODE_DIR=$(cd "${1:?usage: run.sh CODE_DIR}" && pwd)
export CODE_DIR
cd "$(dirname "$0")"
OUT=${OUT:-$PWD/out}
mkdir -p "$OUT"
rm -f "$OUT/junit.xml"
export COMPOSE_PROJECT_NAME=n2k-e2e-$$ E2E_MCP_URL=http://mcp:8700
if [ "${SKIP_MCP:-}" = 1 ]; then E2E_MCP_URL=""; else export COMPOSE_PROFILES=mcp; fi

if [ "${TWO_STARTS:-}" = 1 ]; then
  export COMPOSE_PROFILES="${COMPOSE_PROFILES:+$COMPOSE_PROFILES,}two-starts" GATEWAYS_NEW="http://gateway-new-1:8000 http://gateway-new-2:8000"
fi

cleanup() { docker compose --profile mcp --profile two-starts down --volumes --rmi local --timeout 2 >/dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 130' INT TERM

docker compose build --quiet
code=0
docker compose up --attach tests --no-log-prefix --exit-code-from tests --timeout 2 || code=$?
docker compose logs --no-color > "$OUT/services.log" 2>&1 || true
docker compose cp tests:/out/junit.xml "$OUT/junit.xml" || { echo "no junit.xml: the tests did not finish"; [ "$code" != 0 ] || code=1; }
exit "$code"
