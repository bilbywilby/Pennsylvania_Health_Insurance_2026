#!/usr/bin/env bash
# Refresh MANIFEST.sha256 before reconciling FOLD_MANIFEST.json and running the gate.
set -euo pipefail
umask 077

REPO_DIR="${FOLD_REPO:-${1:-$(cd "$(dirname "$0")/.." && pwd)}}"
LOCK_DIR="${TMPDIR:-/tmp}/fold_manifest_sync_${UID:-$(id -u)}"
LOCK_FILE="$LOCK_DIR/fold_manifest_sync.lock"

mkdir -p "$LOCK_DIR"
chmod 0700 "$LOCK_DIR"

if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK_FILE"
  chmod 0600 "$LOCK_FILE"
  flock -w 30 9
fi

cd "$REPO_DIR"

if [ ! -f "$REPO_DIR/reconcile_fold_manifest.py" ]; then
  echo "SYNC FAIL: missing reconcile_fold_manifest.py" >&2
  exit 1
fi

# 1. Refresh MANIFEST.sha256 first so FOLD_MANIFEST.json records its final hash
if [ -f "$REPO_DIR/MANIFEST.sha256" ]; then
  git ls-files -z -- . ':!MANIFEST.sha256' \
    | LC_ALL=C sort -z \
    | xargs -0 sha256sum > "$REPO_DIR/MANIFEST.sha256.tmp"
  chmod 0600 "$REPO_DIR/MANIFEST.sha256.tmp"
  mv -f "$REPO_DIR/MANIFEST.sha256.tmp" "$REPO_DIR/MANIFEST.sha256"
  sha256sum -c --strict "$REPO_DIR/MANIFEST.sha256" --quiet
fi

# 2. Reconcile FOLD_MANIFEST.json and refresh FOLD_MANIFEST.sha256 atomically
python3 "$REPO_DIR/reconcile_fold_manifest.py" \
  --repo "$REPO_DIR" \
  --write \
  --refresh-sidecar

# 3. Run strict read-only manifest gate
if [ -f "$REPO_DIR/scripts/check_fold_manifest.sh" ]; then
  FOLD_REPO="$REPO_DIR" bash "$REPO_DIR/scripts/check_fold_manifest.sh"
fi
