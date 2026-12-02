#!/usr/bin/env bash
# Strict manifest gate (read-only): exits non-zero on ANY drift or sidecar error.
set -euo pipefail
umask 077

REPO_DIR="${FOLD_REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
STATE_DIR="${TMPDIR:-/tmp}/fold_manifest_gate_${UID:-$(id -u)}"
LOCK_FILE="${STATE_DIR}/fold_manifest_gate.lock"
mkdir -p "$STATE_DIR"
chmod 0700 "$STATE_DIR"

run_gate() {
  cd "$REPO_DIR"
  if [ ! -f "FOLD_MANIFEST.json" ]; then
    echo "GATE FAIL: missing FOLD_MANIFEST.json" >&2
    return 1
  fi
  if [ ! -f "FOLD_MANIFEST.sha256" ]; then
    echo "GATE FAIL: missing FOLD_MANIFEST.sha256" >&2
    return 1
  fi
  if ! grep -Eq '[[:space:]]FOLD_MANIFEST\.json$' FOLD_MANIFEST.sha256; then
    echo "GATE FAIL: FOLD_MANIFEST.sha256 does not reference FOLD_MANIFEST.json" >&2
    return 1
  fi

  local hidden_path=""
  if [ -f "MANIFEST.sha256" ]; then
    hidden_path="$(mktemp "${STATE_DIR}/MANIFEST.sha256.XXXXXX")"
    mv "MANIFEST.sha256" "$hidden_path"
  fi

  local out=""
  local rc=0
  if ! out="$(python3 reconcile_fold_manifest.py --repo "$REPO_DIR")"; then
    rc=$?
  fi

  if [ -n "$hidden_path" ] && [ -f "$hidden_path" ]; then
    mv "$hidden_path" "MANIFEST.sha256"
    chmod 0600 "MANIFEST.sha256"
  fi

  printf '%s\n' "$out"
  if [ "$rc" -ne 0 ]; then
    echo "GATE FAIL: reconcile_fold_manifest.py exited with status $rc" >&2
    return 1
  fi

  local bad=0
  local n label
  for label in \
    "Duplicate manifest keys" \
    "Excluded paths in manifest" \
    "Missing on disk" \
    "SHA-256 mismatches" \
    "New untracked disk files" \
    "Content-duplicate groups"; do
    n="$(printf '%s\n' "$out" | sed -n "s/^${label}:[[:space:]]*\([0-9][0-9]*\).*/\1/p" | head -n1)"
    if [ -z "$n" ]; then
      echo "GATE FAIL: cannot parse '$label'" >&2
      bad=1
    elif [ "$n" != "0" ]; then
      echo "GATE FAIL: $label = $n" >&2
      bad=1
    fi
  done

  if ! sha256sum -c --strict FOLD_MANIFEST.sha256 --quiet; then
    echo "GATE FAIL: sidecar mismatch" >&2
    bad=1
  fi

  if [ "$bad" -eq 0 ]; then
    echo "GATE OK"
  fi
  return "$bad"
}

if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK_FILE"
  chmod 0600 "$LOCK_FILE"
  flock -w 30 9
fi
run_gate
