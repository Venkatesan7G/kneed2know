#!/usr/bin/env bash
# Start the whole thing and stay attached (WSL stops the containers when nothing is running in it).
set -euo pipefail
cd "$(dirname "$0")/.."
# local secrets, kept out of git by .gitignore
[ -f .env ] || { (umask 077; for k in TOKEN_SECRET ADMIN_TOKEN KEYCLOAK_ADMIN_PASSWORD SEARXNG_SECRET; do echo "$k=$(openssl rand -hex 24)"; done > .env); echo "DEMO_PASSWORD=demo-$(openssl rand -hex 4)" >> .env; }
for k in SEARXNG_SECRET KC_ADMIN_SECRET; do grep -q "^$k=" .env || echo "$k=$(openssl rand -hex 24)" >> .env; done
set -a; . ./.env; set +a
dc() { docker compose -f deploy/compose.yml -f deploy/compose.gpu.yml -f deploy/compose.web.yml -f deploy/compose.ui.yml "$@"; }
dc up -d --build --remove-orphans
for url in http://127.0.0.1:8081/realms/need2know http://127.0.0.1:8600/health; do
  for _ in $(seq 90); do curl -sf -o /dev/null "$url" && break; sleep 2; done
done
# the realm file is only read on the very first start, so add the agents' client to an older one
kc() { dc exec -T keycloak /opt/keycloak/bin/kcadm.sh "$@" --config /tmp/kcadm; }
kc config credentials --server http://localhost:8080 --realm master --user kcadmin --password "$KEYCLOAK_ADMIN_PASSWORD" > /dev/null 2>&1
if ! kc get clients -r need2know -q clientId=need2know-agent --fields clientId | grep -q need2know-agent; then
  python3 -c 'import json; print(json.dumps(next(c for c in json.load(open("deploy/keycloak/realm.json"))["clients"] if c["clientId"] == "need2know-agent")))' \
    | kc create clients -r need2know -f -
fi
GATEWAY_URL=http://127.0.0.1:8600 .venv/bin/python deploy/seed_demo.py
# without a real provider in .env, "external" is a copy of the local model under another name
model=${LOCAL_MODEL:-qwen3.5:4b}
dc exec -T ollama ollama show "$model" > /dev/null 2>&1 || dc exec -T ollama ollama pull "$model"
[ -n "${EXTERNAL_MODEL_URL:-}" ] || dc exec -T ollama ollama cp "$model" external-standin
echo "READY: http://localhost:8600  (password: DEMO_PASSWORD in $PWD/.env)"
exec docker compose -f deploy/compose.yml logs -f --tail 0 app
