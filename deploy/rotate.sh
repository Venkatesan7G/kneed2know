#!/usr/bin/env bash
# A second gateway on http://127.0.0.1:8601 with other documents, next to the normal one, which is not touched.
#   deploy/rotate.sh SEED DATA_DIR [DOCS]     then: people_check.py --db need2know_SEED --url http://127.0.0.1:8601
#   deploy/rotate.sh stop                     removes the second gateway; its database stays
set -euo pipefail
cd "$(dirname "$0")/.."
docker rm -f n2k-rotate-app n2k-rotate-fga > /dev/null 2>&1 || true
[ "$1" != stop ] || exit 0
seed=$1 data=$2 docs=${3:-1200} db=need2know_$1 net=n2k-eval_default
set -a; . ./.env; set +a
psql() { docker exec n2k-eval-db-1 psql -U postgres -tA "$@"; }
[ "$(psql -c "SELECT 1 FROM pg_database WHERE datname = '$db'")" = 1 ] || psql -c "CREATE DATABASE $db"
fga=(-e OPENFGA_DATASTORE_ENGINE=postgres -e "OPENFGA_DATASTORE_URI=postgres://postgres:${DB_PASSWORD:-eval}@db:5432/$db?sslmode=disable")
docker run --rm --network $net "${fga[@]}" openfga/openfga:latest migrate > /dev/null 2>&1
docker run -d --name n2k-rotate-fga --network $net "${fga[@]}" -m 512m openfga/openfga:latest run > /dev/null
docker run -d --name n2k-rotate-app --network $net -p 127.0.0.1:8601:8000 -m 2g --cpus 5 \
  -e DATABASE_URL="postgresql://postgres:${DB_PASSWORD:-eval}@db:5432/$db" -e OPENFGA_URL=http://n2k-rotate-fga:8080 \
  -e TOKEN_SECRET -e ADMIN_TOKEN -e LOCAL_MODEL_URL=http://ollama:11434 -e LOCAL_MODEL="${LOCAL_MODEL:-qwen3.5:4b}" \
  -e EXTERNAL_MODEL_URL=http://ollama:11434 -e EXTERNAL_MODEL=external-standin --restart on-failure:5 n2k-eval-app > /dev/null
for _ in $(seq 60); do curl -sf -o /dev/null http://127.0.0.1:8601/health && break; sleep 1; done
if [ "$(psql -d "$db" -c "SELECT count(*) > 0 FROM chunks")" = f ]; then
  GATEWAY_URL=http://127.0.0.1:8601 PYTHONPATH=src .venv/bin/python -m need2know.adapters.enterprise_rag "$data" --docs "$docs" --rotate "$seed"
fi
psql -d "$db" -c "SELECT count(*) || ' texts from ' || count(DISTINCT doc_id) || ' documents' FROM chunks"
