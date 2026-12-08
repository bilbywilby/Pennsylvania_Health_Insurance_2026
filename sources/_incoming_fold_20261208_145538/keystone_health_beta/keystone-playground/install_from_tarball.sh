#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 <path-to-release-tarball.tar.gz>" >&2
  exit 1
fi

TARBALL="$1"
STAGE_DIR="${TMPDIR:-/tmp}/kh_pkg_stage"
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

tar -xzf "$TARBALL" -C "$STAGE_DIR"
SRC_DIR="$(find "$STAGE_DIR" -maxdepth 2 -name "pyproject.toml" -exec dirname {} \; | head -n 1)"

if [ -z "$SRC_DIR" ]; then
  echo "Could not locate pyproject.toml inside extracted archive" >&2
  exit 1
fi

python3 -m pip install --no-build-isolation --no-deps "$SRC_DIR"
echo "Installed package from $SRC_DIR"
