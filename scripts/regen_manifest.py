#!/usr/bin/env python3
"""Regenerates MANIFEST.sha256 over git-tracked files only.
Space/NUL-safe (ls-files -z), deterministic (sorted), self-excluding."""
import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "MANIFEST.sha256"

tracked = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"]).decode().split("\x00")
lines = []
for rel in sorted(p for p in tracked if p and p != "MANIFEST.sha256"):
    fp = ROOT / rel
    if fp.is_file():
        lines.append(f"{hashlib.sha256(fp.read_bytes()).hexdigest()}  {rel}\n")

OUT.write_text("".join(lines), encoding="utf-8", newline="\n")
print(f"Wrote {len(lines)} manifest entries")
