#!/usr/bin/env bash
# Adds Redwood, the big invented company, to the demo page. Run it once, in a second terminal, while start.sh is running.
# It downloads the public set EnterpriseRAG-Bench and reads every text in on the processor. Running it again only adds what is missing.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
dc() { docker compose -f deploy/compose.yml -f deploy/compose.ui.yml "$@"; }
dc exec -T app python -u -m need2know.adapters.enterprise_rag /tmp/redwood --docs "${1:-4000}" --bulk
GATEWAY_URL=http://127.0.0.1:8600 .venv/bin/python deploy/seed_demo.py
echo "DONE. Reload the demo page and choose Redwood."
