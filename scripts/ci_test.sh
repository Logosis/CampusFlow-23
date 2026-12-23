#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ ${GITHUB_ACTIONS:-} == true && ${CAMPUSFLOW_TEST_PROJECT:-} =~ ^campusflow23-test-[0-9]+-[0-9]+$ ]]
grep -qx 'APP_ENV=test' .env

suite=${1:-all}
case "$suite" in
    shared|d|m1|m2|m3) tests=("tests/$suite") ;;
    all) tests=(tests/{shared,d,m1,m2,m3}) ;;
    *) exit 2 ;;
esac
if [[ $suite == shared || $suite == all ]]; then
    shopt -s nullglob
    frontend_tests=(tests/{d,m1,m2,m3}/*.test.mjs)
    (( ${#frontend_tests[@]} > 0 ))
    node --test "${frontend_tests[@]}"
fi

# Give the module suite its own database. The integration suite starts from zero.
project="$CAMPUSFLOW_TEST_PROJECT-unit"
trap 'docker compose -p "$project" down' EXIT
docker compose -p "$project" up -d --wait postgres mailpit
uv run --no-sync python scripts/manage_db.py migrate
uv run --no-sync pytest -q --tb=short "${tests[@]}"
