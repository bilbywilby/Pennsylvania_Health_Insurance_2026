#!/usr/bin/env bash
KH_EXEMPT="${KH_EXEMPT:-folded_sources/keystone_health/TROUBLESHOOTING.md folded_sources/keystone_health/HANDOVER.md folded_sources/Keystone_Health/References.md}"
# kh_release_gate.sh — pre-release gate for the keystone_health public beta.
# Read-only, except `--manifest` which rewrites MANIFEST.sha256 from `git ls-files`.
# Usage: kh_release_gate.sh [repo_dir] [--manifest]
# Env:   KH_EXEMPT="docs/citation_failures.md other/path"  (files that DOCUMENT bad citations)
set -u
REPO="."; MAKE_MANIFEST=0
for a in "$@"; do case "$a" in --manifest) MAKE_MANIFEST=1;; *) REPO="$a";; esac; done
cd "$REPO" || { echo "[FAIL] cannot cd to $REPO"; exit 2; }
git rev-parse --git-dir >/dev/null 2>&1 || { echo "[FAIL] not a git repo"; exit 2; }
export PYTHONDONTWRITEBYTECODE=1
LOGD="$(mktemp -d)" || { echo "[FAIL] cannot create temp dir"; exit 2; }
trap 'rm -rf -- "$LOGD"' EXIT
fail=0
ok(){ printf '[OK]   %s\n' "$1"; }
bad(){ printf '[FAIL] %s\n' "$1"; fail=1; }
warn(){ printf '[WARN] %s\n' "$1"; }

if [ "$MAKE_MANIFEST" = 1 ]; then
  git ls-files -z | grep -zv '^MANIFEST\.sha256$' | xargs -0 sha256sum > MANIFEST.sha256 \
    && echo "[OK]   MANIFEST.sha256 regenerated ($(wc -l < MANIFEST.sha256) files)"
fi

echo "== 1. git state"
[ -z "$(git status --porcelain)" ] && ok "tree clean" || bad "dirty tree (commit or stash first)"
git fetch -q origin 2>/dev/null
up=$(git rev-parse '@{u}' 2>/dev/null)
if [ -z "$up" ]; then warn "no upstream configured"
elif [ "$(git rev-parse HEAD)" = "$up" ]; then ok "HEAD == upstream ($(git rev-parse --short HEAD))"
else bad "HEAD differs from upstream"; fi

echo "== 2. case-collision paths (break clones on macOS/Windows)"
col=$( { git ls-files; git ls-files | sed 's:/[^/]*$::' | grep / ; } | sort -u \
  | awk '{l=tolower($0); a[l]=a[l] (a[l]?"  <->  ":"") $0; n[l]++} END{for(k in n) if(n[k]>1) print a[k]}' | sort )
[ -z "$col" ] && ok "none" || { bad "$(echo "$col" | wc -l) colliding paths (first 8):"; echo "$col" | head -8; }

echo "== 3. known-bad citations in tracked files"
ex=(':(exclude,glob)**/kh_release_gate.sh'); for f in ${KH_EXEMPT:-}; do ex+=(":(exclude)$f"); done
hits=$(git grep -nIiE 'SB ?1071|Act 252-2023|28-725|29-8719|Bulletin #?23-04|Notice 2023-04' -- . "${ex[@]}" 2>/dev/null)
[ -z "$hits" ] && ok "none" || { bad "failed citations in $(echo "$hits" | cut -d: -f1 | sort -u | wc -l) file(s) (remove, or list documenting files in KH_EXEMPT):"; echo "$hits" | cut -d: -f1 | sort | uniq -c | sort -rn; }

echo "== 4. secret hygiene"
old=$(git grep -nI 'KEYSTONE_AUDIT_""SALT' -- . "${ex[@]}" 2>/dev/null)
[ -z "$old" ] && ok "old default salt gone from tree" || { bad "old default salt still in tree:"; echo "$old"; }
[ -n "$(git log --oneline -S'KEYSTONE_AUDIT_""SALT' -- . ':!scripts/kh_release_gate.sh' 2>/dev/null | head -1)" ] && \
  warn "old default salt is in git history: pseudonyms made with it are reversible for NPI/SSN-style IDs; regenerate any committed fixtures/outputs"
git check-ignore -q .env && ok ".env is gitignored" || bad ".env is NOT gitignored"
envs=$(git ls-files | grep -E '(^|/)\.env(\.|$)' | grep -viE 'example|sample|template')
[ -z "$envs" ] && ok "no tracked .env files" || bad "tracked env files: $envs"
lit=$(git grep -nIE "salt *= *['\"][^'\"]{4,}['\"]" -- '*.py' ':(exclude,glob)**/test*' ':(exclude,glob)**/conftest.py' 2>/dev/null)
[ -z "$lit" ] && ok "no literal salt= in non-test code" || { warn "literal salt= in non-test code:"; echo "$lit" | head; }

echo "== 5. PIISanitizer contract (beta)"
tracked="$(git ls-files)"
if printf '%s\n' "$tracked" | grep -qx 'scripts/kh_triage.sh'; then
  ok "triage locator script tracked"
else
  bad "scripts/kh_triage.sh not tracked"
fi
if printf '%s\n' "$tracked" | grep -qx 'tests/test_kh_triage_script.py'; then
  ok "locator tests tracked (test_kh_triage_script.py)"
else
  bad "tests/test_kh_triage_script.py not tracked"
fi
lit="$(git grep -nIE 'KEYSTONE_HMAC_SECRET[[:space:]]*=' -- '*.py' ':(exclude,glob)**/test*' 2>/dev/null || true)"
[ -z "$lit" ] && ok "no literal KEYSTONE_HMAC_SECRET assignment in tracked .py" \
  || bad "literal KEYSTONE_HMAC_SECRET assignment in tracked .py"
echo "== 6. MANIFEST.sha256"
if [ ! -f MANIFEST.sha256 ]; then bad "MANIFEST.sha256 missing"; else
  want=$(git ls-files | grep -vc '^MANIFEST\.sha256$'); have=$(wc -l < MANIFEST.sha256)
  junk=$(grep -cE '\.pytest_cache|__pycache__|\.tmp_pytest' MANIFEST.sha256)
  [ "$junk" = 0 ] && ok "no cache/junk entries" || bad "$junk cache/junk entries in manifest"
  [ "$want" = "$have" ] && ok "line count matches git ls-files ($have)" || bad "manifest has $have lines, git tracks $want (run with --manifest)"
  sha256sum -c --quiet --strict MANIFEST.sha256 >/dev/null 2>&1 && ok "all hashes verify" || bad "hash mismatch or missing file (sha256sum -c MANIFEST.sha256 | grep -v ': OK')"
fi

echo "== 7. pytest (hermetic: no ambient secret)"
unset KEYSTONE_HMAC_SECRET
if ! python3 -c 'import pytest' 2>/dev/null; then bad "pytest not installed (pip install pytest)"; else
col_out=$(python3 -m pytest --collect-only -q -p no:cacheprovider 2>&1 | tail -4)
echo "$col_out" | grep -qiE 'error' && { bad "collection errors:"; echo "$col_out"; } || ok "collection clean ($(echo "$col_out" | tail -1))"
if python3 -m pytest -q -p no:cacheprovider >$LOGD/kh_pytest.log 2>&1; then ok "suite passes: $(tail -1 $LOGD/kh_pytest.log)"
else
  if KEYSTONE_HMAC_SECRET="$(python3 -c 'import secrets;print(secrets.token_hex(32))')" python3 -m pytest -q -p no:cacheprovider >$LOGD/kh_pytest2.log 2>&1
  then bad "suite passes ONLY with the secret exported: tests rely on ambient env. Add an autouse conftest fixture using monkeypatch.setenv/delenv."
  else bad "suite fails: $(tail -1 $LOGD/kh_pytest.log)  (log: $LOGD/kh_pytest.log)"; fi
fi
fi
git status --porcelain | grep -q . && warn "pytest left files behind (check .gitignore / basetemp)"

echo
[ "$fail" = 0 ] && echo "GATE: PASS" || echo "GATE: FAIL"
exit $fail
