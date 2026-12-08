#!/usr/bin/env bash
set -euo pipefail
umask 077

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/keystone_beta_smoke.XXXXXX")"
DIST_DIR="$REPO_ROOT/dist"
SMOKE_DATA="$WORK_DIR/data"
SMOKE_LEDGER="$WORK_DIR/audit_ledger.jsonl"
SMOKE_HTML="$WORK_DIR/executive_summary.html"
SMOKE_DEADLINES_JSON="$WORK_DIR/deadlines.json"
SMOKE_DEADLINES_CSV="$WORK_DIR/deadlines.csv"

cleanup() {
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

chmod 0700 "$REPO_ROOT" "$WORK_DIR"

echo "[1/5] Running pytest suite in $REPO_ROOT"
cd "$REPO_ROOT"
pytest -q

echo "[2/5] Running CLI smoke checks in isolated temp dir"
keystone-beta init --data-dir "$SMOKE_DATA"
keystone-beta audit \
  --claims "$SMOKE_DATA/sample_claims.json" \
  --rates "$SMOKE_DATA/mpfs_rates.json" \
  --ncci "$SMOKE_DATA/ncci_ptp.json" \
  --ledger "$SMOKE_LEDGER" \
  --as-of "2026-12-01"
keystone-beta report \
  --ledger "$SMOKE_LEDGER" \
  --output "$SMOKE_HTML" \
  --title "Keystone Health Beta Smoke Report"
keystone-beta deadlines \
  --claims "$SMOKE_DATA/sample_claims.json" \
  --output "$SMOKE_DEADLINES_JSON" \
  --as-of "2026-12-01" \
  --format json
keystone-beta deadlines \
  --claims "$SMOKE_DATA/sample_claims.json" \
  --output "$SMOKE_DEADLINES_CSV" \
  --as-of "2026-12-01" \
  --format csv

test -s "$SMOKE_LEDGER"
test -s "$SMOKE_HTML"
test -s "$SMOKE_DEADLINES_JSON"
test -s "$SMOKE_DEADLINES_CSV"

echo "[3/5] Hardening permissions and generating self-excluding MANIFEST.sha256"
find "$REPO_ROOT" -path "$REPO_ROOT/.git" -prune -o -path "$DIST_DIR" -prune -o -type d -exec chmod 0700 {} +
find "$REPO_ROOT" -path "$REPO_ROOT/.git" -prune -o -path "$DIST_DIR" -prune -o -type f ! -name "MANIFEST.sha256" -exec chmod u+rw,go-rwx {} +

python3 - << 'PYEOF'
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

root = Path.cwd()
excluded_dirs = {".git", "dist", "__pycache__", ".pytest_cache", "data"}
excluded_suffixes = {".pyc"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


entries: list[str] = []
for path in sorted(root.rglob("*")):
    if not path.is_file():
        continue
    if any(part in excluded_dirs for part in path.relative_to(root).parts):
        continue
    if path.suffix in excluded_suffixes:
        continue
    if path.name == "MANIFEST.sha256":
        continue
    rel = path.relative_to(root).as_posix()
    entries.append(f"{sha256_file(path)}  {rel}")

manifest_text = ("\n".join(entries) + "\n") if entries else ""
target = root / "MANIFEST.sha256"
fd, tmp_name = tempfile.mkstemp(prefix=".MANIFEST.sha256.", dir=str(root))
tmp_path = Path(tmp_name)
try:
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write(manifest_text)
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, target)
except Exception:
    if tmp_path.exists():
        tmp_path.unlink()
    raise

print(f"Wrote {len(entries)} entries to MANIFEST.sha256")
PYEOF

echo "[4/5] Verifying MANIFEST.sha256 with sha256sum -c"
sha256sum -c MANIFEST.sha256 >/dev/null

echo "[5/5] Packaging release tarball under $DIST_DIR"
mkdir -p "$DIST_DIR"
chmod 0700 "$DIST_DIR"
PKG_NAME="keystone_health_beta-0.9.0b1.tar.gz"
tar -czf "$DIST_DIR/$PKG_NAME" \
  -C "$REPO_ROOT" \
  --exclude=".git" \
  --exclude="dist" \
  --exclude="__pycache__" \
  --exclude=".pytest_cache" \
  --exclude="data" \
  --exclude="*.pyc" \
  .
chmod 0600 "$DIST_DIR/$PKG_NAME"
sha256sum "$DIST_DIR/$PKG_NAME" > "$DIST_DIR/$PKG_NAME.sha256"
chmod 0600 "$DIST_DIR/$PKG_NAME.sha256"

echo "Verification and packaging complete: $DIST_DIR/$PKG_NAME"
