#!/usr/bin/env bash
set -uo pipefail

OUTPUT_FILE="env_audit_$(date +%Y%m%d_%H%M%S).txt"

{
  echo "=== SYSTEM INFO ==="
  uname -a || true
  echo "OS Type: $(uname -o 2>/dev/null || echo unknown)"
  if command -v getprop >/dev/null 2>&1; then
    echo "Android Version: $(getprop ro.build.version.release 2>/dev/null || echo n/a)"
    echo "Device Model: $(getprop ro.product.model 2>/dev/null || echo n/a)"
  fi

  echo
  echo "=== PYTHON INFO ==="
  python3 --version 2>&1 || true
  python3 -m pip list 2>&1 || true

  echo
  echo "=== PROJECT STRUCTURE ==="
  find . -maxdepth 3 -not -path '*/.*' 2>&1 || true

  echo
  echo "=== GIT STATUS ==="
  git status --short --branch 2>&1 || true
  git branch -a 2>&1 || true

  echo
  echo "=== STORAGE ==="
  df -h . 2>&1 || true

  echo
  echo "=== NETWORK INFO ==="
  if [ -r /proc/net/fib_trie ]; then
    awk '/\|-- /{ip=$2} /\/32 host LOCAL/{print ip}' /proc/net/fib_trie | sort -u || true
  else
    echo "fib_trie unreadable"
  fi
} > "$OUTPUT_FILE"

echo "Audit complete: $OUTPUT_FILE"
