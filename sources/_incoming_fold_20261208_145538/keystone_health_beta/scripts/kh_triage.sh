#!/usr/bin/env bash
# kh_triage.sh — READ-ONLY. Where does the product actually live, and where is PIISanitizer?
set -euo pipefail
umask 077

R="${1:-${KH_REPO_DIR:-$HOME/projects/keystone_health_beta}}"
[ -d "$R" ] || R="$HOME/projects/keystone_health"

default_tag="$(git -C "$R" tag -l 'archive/pre-public-*' 2>/dev/null | sort -V | tail -n 1 || true)"
T="${2:-${default_tag:-HEAD}}"

branch_name="$(git -C "$R" branch --show-current 2>/dev/null || true)"
[ -n "$branch_name" ] || branch_name="DETACHED($(git -C "$R" rev-parse --short HEAD 2>/dev/null || echo none))"
tracked_count="$(git -C "$R" ls-files | wc -l | tr -d ' ')"

echo "== repo: $R"
echo "== branch $branch_name: $tracked_count tracked files"
git -C "$R" ls-files

echo; echo "== at $T: files per top-2 dirs"
git -C "$R" ls-tree -r --name-only "$T" | awk -F/ '{k=($2==""?$1:$1"/"$2); c[k]++} END{for(k in c) print c[k], k}' | sort -rn | head -n 20

echo; echo "== at $T: test files by dir"
git -C "$R" ls-tree -r --name-only "$T" | grep -E '(^|/)test_[^/]*\.py$|_test\.py$' | sed 's:/[^/]*$::' | sort | uniq -c | sort -rn || true

echo; echo "== pytest.ini now"
if [ -f "$R/pytest.ini" ]; then
  sed -n '1,40p' "$R/pytest.ini"
else
  echo "(no pytest.ini in $R)"
fi

echo; echo "== refs to folded_sources outside folded_sources (at $T)"
git -C "$R" grep -nI 'folded_sources' "$T" -- pytest.ini pyproject.toml conftest.py verify_and_package.sh src tests ':!folded_sources' 2>/dev/null | head -n 20 || true

echo; echo "== PIISanitizer / PA_AUDIT_HMAC_SECRET tracked at $T"
git -C "$R" grep -nIE 'class PIISanitizer|PA_AUDIT_HMAC_SECRET' "$T" -- '*.py' '*.yaml' 2>/dev/null | head -n 20 || true

echo; echo "== untracked/ignored leftovers in working tree"
git -C "$R" status --porcelain --ignored | head -n 20

echo; echo "== schema*.py / rules_config*.yaml containing PA_AUDIT_HMAC_SECRET (anywhere in \$HOME + downloads)"
roots=("$HOME")
[ -d "$HOME/storage/downloads" ] && roots+=("$HOME/storage/downloads/")
find "${roots[@]}" \( -name node_modules -o -name .git -o -name __pycache__ -o -name backups \) -prune -o \
  -type f \( -name 'schema*.py' -o -name 'rules_config*.yaml' \) -exec grep -l 'PA_AUDIT_HMAC_SECRET' {} + 2>/dev/null || true
