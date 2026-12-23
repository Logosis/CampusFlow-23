#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ ${GITHUB_ACTIONS:-} == true && ${CAMPUSFLOW_TEST_PROJECT:-} =~ ^campusflow23-test-[0-9]+-[0-9]+$ ]]
grep -qx 'APP_ENV=test' .env

compose() { docker compose -p "$CAMPUSFLOW_TEST_PROJECT" "$@"; }
compose build
# container_start.py migrates each empty database before serving HTTP.
compose up -d --no-build
# HTTP starts after migration. M3's worker needs the timeout rules from seed.
for port in 8010 8011 8012 8013; do
    curl -fsS --retry 30 --retry-all-errors --retry-delay 2 --max-time 5 \
        "http://127.0.0.1:$port/health" -o /dev/null
done
curl -fsS --retry 4 --retry-connrefused http://127.0.0.1:8080/ -o /dev/null

# Reapply migrations and repeat initialization in dependency order.
for pass in 1 2; do
    for module in d m1 m2 m3; do
        compose exec -T "$module" uv run --no-sync python scripts/manage_db.py seed --module "$module"
    done
    if [[ $pass == 1 ]]; then
        uv run --no-sync python scripts/manage_db.py migrate
    fi
done

# Require a successful worker tick after configuration, before any HTTP tests.
for attempt in {1..30}; do
    if uv run --no-sync python scripts/check_ready.py; then break; fi
    if [[ $attempt == 30 ]]; then exit 1; fi
    sleep 2
done
uv run --no-sync pytest -q --tb=short tests/integration --junitxml=tmp/integration.xml
uv run --no-sync python - <<'PY'
from xml.etree import ElementTree
cases = ElementTree.parse("tmp/integration.xml").findall(".//testcase")
faults = [c for c in cases if c.get("classname", "").endswith("test_resilience")]
if len(faults) < 5 or any(c.find("skipped") is not None for c in cases):
    raise SystemExit("Missing fault recovery tests or skipped integration cases")
print(f"Verified {len(cases)} HTTP cases including {len(faults)} recovery cases")
PY
