#!/usr/bin/env bash
# Start the whole thing and stay attached (WSL stops the containers when nothing is running in it).
set -euo pipefail
cd "$(dirname "$0")/.."
docker info > /dev/null 2>&1 || { echo "Docker is not running, or you may not use it. On Ubuntu run deploy/install_ubuntu.sh once, then open a new terminal."; exit 1; }
# local secrets, kept out of git by .gitignore
[ -f .env ] || { (umask 077; for k in TOKEN_SECRET ADMIN_TOKEN KEYCLOAK_ADMIN_PASSWORD SEARXNG_SECRET DB_PASSWORD; do echo "$k=$(openssl rand -hex 24)"; done > .env); echo "DEMO_PASSWORD=demo-$(openssl rand -hex 4)" >> .env; }
for k in SEARXNG_SECRET KC_ADMIN_SECRET OPENFGA_KEY; do grep -q "^$k=" .env || echo "$k=$(openssl rand -hex 24)" >> .env; done
set -a; . ./.env; set +a
gpu=(-f deploy/compose.gpu.yml)
docker info 2> /dev/null | grep -q "Runtimes:.*nvidia" || { gpu=(); echo "No NVIDIA GPU for Docker: the models run on the processor, and answers will be much slower."; }
meter=()
[ ${#gpu[@]} -gt 0 ] && grep -qi microsoft /proc/version && meter=(--scale gpu-meter=0)
all=(docker compose -f deploy/compose.yml "${gpu[@]}" -f deploy/compose.web.yml -f deploy/compose.ui.yml)
dc() { "${all[@]}" "$@"; }
make -s .venv
dc up --no-start --build --remove-orphans "${meter[@]}"
# Compose sometimes waits forever for the helper that prepares the permission database, although it is done. The checks below decide.
timeout 120 "${all[@]}" up -d "${meter[@]}" < /dev/null || echo "Compose did not finish by itself, checking each part ..."
if [ ${#meter[@]} -gt 0 ] && command -v nvidia-smi.exe > /dev/null; then
  nvidia-smi.exe --query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits -l 2 < /dev/null 2> /dev/null \
    | dc exec -T ollama sh -c 'while read -r l; do echo "$l" | tr -d "\r" > /gpu/now; done' > /dev/null 2>&1 &
fi
for url in http://127.0.0.1:8081/realms/need2know http://127.0.0.1:8600/health; do
  for _ in $(seq 90); do curl -sf -o /dev/null "$url" && continue 2; sleep 2; done
  echo "No answer from $url after 3 minutes. The log of each part: docker compose -f deploy/compose.yml logs"; exit 1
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
# the very first start prepares both models for the graphics card, which takes minutes: wait here, not at the first question
echo "Loading the models ..."
dc exec -T ollama ollama run "$model" "Say ok." < /dev/null > /dev/null 2>&1  # without it, ollama waits for more input forever
if [ ${#gpu[@]} -gt 0 ]; then
  for _ in $(seq 60); do
    dc exec -T app python -c "import os,sys,httpx; sys.exit(httpx.post(os.environ['RANKER_URL'] + '/v1/rerank', json={'query': 'ok', 'documents': ['ok']}, timeout=60).status_code != 200)" > /dev/null 2>&1 && break
    sleep 3
  done
fi
echo "READY: http://localhost:8600  (password: DEMO_PASSWORD in $PWD/.env)"
exec docker compose -f deploy/compose.yml logs -f --tail 0 app
