#!/usr/bin/env bash
set -euo pipefail
python3 scripts/deploy_test.py --check
git archive --format=tar.gz -o "$RUNNER_TEMP/release.tar.gz" HEAD -- \
  backend frontend infra scripts tests/fixtures Dockerfile .dockerignore \
  alembic.ini pyproject.toml uv.lock compose.yaml compose.staging.yaml
mkdir "$RUNNER_TEMP/bundle"
mv "$RUNNER_TEMP/release.tar.gz" "$RUNNER_TEMP/bundle/"
cd "$RUNNER_TEMP/bundle"
python "$GITHUB_WORKSPACE/scripts/bundle_staging.py"
