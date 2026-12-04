#!/usr/bin/env python3
"""Regenerates MANIFEST.sha256 over git-tracked files only.
--check: verify without mutating the working tree (exit 1 on drift).
Space/NUL-safe (ls-files -z), deterministic (sorted), self-excluding."""
import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "MANIFEST.sha256"

def build_lines():
    tracked = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"]).decode().split("\x00")
    lines = []
    for rel in sorted(p for p in tracked if p and p != "MANIFEST.sha256"):
        fp = ROOT / rel
        if fp.is_file():
            lines.append(f"{hashlib.sha256(fp.read_bytes()).hexdigest()}  {rel}\n")
    return lines

ap = argparse.ArgumentParser()
ap.add_argument("--check", action="store_true", help="verify only; no writes")
args = ap.parse_args()

lines = build_lines()
if args.check:
    current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
    expected = "".join(lines)
    if current != expected:
        cur, exp = set(current.splitlines()), set(expected.splitlines())
        stale, missing = cur - exp, exp - cur
        print(f"MANIFEST DRIFT: {len(stale)} stale, {len(missing)} missing/changed entries")
        for s in sorted(stale)[:5]: print(f"  stale:    {s}")
        for m in sorted(missing)[:5]: print(f"  differing: {m}")
        print("Fix: python scripts/regen_manifest.py && git add MANIFEST.sha256")
        sys.exit(1)
    print(f"[ok] manifest verified: {len(lines)} entries current")
else:
    OUT.write_text("".join(lines), encoding="utf-8", newline="\n")
    print(f"Wrote {len(lines)} manifest entries")
