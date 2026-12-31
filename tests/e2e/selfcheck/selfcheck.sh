#!/usr/bin/env bash
# Do the tests notice a broken gateway? Runs them against fake.py: first without a fault (all must pass), then once
# for each fault (at least one must fail). Prints which tests went red. Usage: selfcheck.sh [fault ...]
set -euo pipefail
cd "$(dirname "$0")"
export COMPOSE_PROJECT_NAME=n2k-e2e-self-$$
trap 'docker compose down --volumes --rmi local --timeout 1 >/dev/null 2>&1 || true' EXIT
faults=("$@")
[ $# -gt 0 ] || mapfile -t faults < <(grep -o 'BUG [!=]= "[a-z0-9_]*"' fake.py | cut -d'"' -f2 | sort -u; printf '%s\n' read_not_counted search_not_counted answer_not_counted)
docker compose build --quiet
docker compose up -d --wait postgres tests >/dev/null 2>&1

run() { # fault -> output of pytest
  docker compose exec -T -e BUG="$1" tests bash -c \
    'python /selfcheck/fake.py & pid=$!; pytest -q -p no:cacheprovider --tb=short -rf 2>&1; code=$?; kill $pid; exit $code'
}
bad=0
if out=$(run ""); then echo "no fault: $(tail -1 <<<"$out")"; else echo "$out" | tail -40; echo "the tests fail without a fault"; exit 1; fi
for f in "${faults[@]}"; do
  if out=$(run "$f"); then echo "NOT NOTICED  $f"; bad=1
  else echo "$f: $(grep -c ^FAILED <<<"$out" || true) red"; sed -n 's/^FAILED \([^ ]*\).*/    \1/p' <<<"$out" | sed 's/\[.*//' | sort -u
    grep -m3 -E "^E .*(shown to|sent to|mailed to)" <<<"$out" || true; fi
done
exit $bad
