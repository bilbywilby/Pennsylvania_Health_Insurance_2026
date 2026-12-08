#!/usr/bin/env bash
set -euo pipefail
umask 077

cd "$HOME/projects/keystone_health_beta" || exit 1

python3 -m json.tool HANDOVER.json >/dev/null
echo "HANDOVER.json: VALID"

python3 -m py_compile \
  tools/bump_version.py \
  keystone-playground/run_playground.py \
  keystone-playground/tests/test_jsonl_output.py
echo "py_compile: OK"

pytest -q
sha256sum -c MANIFEST.sha256 >/dev/null && echo "MANIFEST.sha256: OK"
test -s dist/keystone_health_beta-0.9.0b1.tar.gz && echo "tarball: PRESENT"
git status --short --branch
