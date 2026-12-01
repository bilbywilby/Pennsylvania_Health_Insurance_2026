from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _setup_mini_fold_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "pkg").mkdir(parents=True)

    source_helper = Path(__file__).resolve().parent.parent / "scripts" / "sync_fold_manifests.sh"
    helper_dst = repo / "scripts" / "sync_fold_manifests.sh"
    shutil.copy2(source_helper, helper_dst)
    helper_dst.chmod(0o700)

    sample = repo / "pkg" / "item.txt"
    sample.write_text("v1\n", encoding="utf-8")

    # Minimal gate script that verifies FOLD_MANIFEST.sha256 and runs reconciler check
    gate_script = repo / "scripts" / "check_fold_manifest.sh"
    gate_script.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
REPO_DIR="${FOLD_REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$REPO_DIR"
sha256sum -c --strict FOLD_MANIFEST.sha256 --quiet
out="$(python3 reconcile_fold_manifest.py --repo "$REPO_DIR")"
printf '%s\\n' "$out"
echo "GATE OK"
""",
        encoding="utf-8",
    )
    gate_script.chmod(0o700)

    # Minimal reconciler that hashes tracked files (excluding FOLD_MANIFEST.sha256)
    reconciler = repo / "reconcile_fold_manifest.py"
    reconciler.write_text(
        """from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def tracked_files(repo: Path) -> list[str]:
    res = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--", ".", ":!FOLD_MANIFEST.sha256"],
        check=True,
        capture_output=True,
    )
    return sorted(p.decode("utf-8") for p in res.stdout.split(b"\\x00") if p)


def compute_entries(repo: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for rel in tracked_files(repo):
        p = repo / rel
        if p.is_file():
            entries[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return entries


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--refresh-sidecar", action="store_true")
    args = parser.parse_args()

    repo = Path(args.repo)
    manifest_path = repo / "FOLD_MANIFEST.json"
    sidecar_path = repo / "FOLD_MANIFEST.sha256"
    actual = compute_entries(repo)

    mismatches = 0
    if manifest_path.is_file():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        for k, h in actual.items():
            if existing.get(k) != h:
                mismatches += 1
    else:
        mismatches = len(actual)

    print(f"On-disk canonical files: {len(actual)}")
    print(f"SHA-256 mismatches: {mismatches}")

    if args.write:
        tmp_manifest = repo / "FOLD_MANIFEST.json.tmp"
        tmp_manifest.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
        tmp_manifest.replace(manifest_path)

        if args.refresh_sidecar:
            digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            tmp_sidecar = repo / "FOLD_MANIFEST.sha256.tmp"
            tmp_sidecar.write_text(f"{digest}  FOLD_MANIFEST.json\\n", encoding="utf-8")
            tmp_sidecar.replace(sidecar_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""",
        encoding="utf-8",
    )

    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)

    manifest_sha = repo / "MANIFEST.sha256"
    manifest_sha.write_text(f"{_sha256_file(sample)}  pkg/item.txt\n", encoding="utf-8")

    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    for _ in range(3):
        subprocess.run(
            ["python3", str(reconciler), "--repo", str(repo), "--write", "--refresh-sidecar"],
            check=True,
        )
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    return repo


def test_sync_helper_syntax_and_executable() -> None:
    script = Path(__file__).resolve().parent.parent / "scripts" / "sync_fold_manifests.sh"
    assert script.is_file()
    assert os.access(script, os.X_OK)
    subprocess.run(["bash", "-n", str(script)], check=True)


def test_sync_helper_refreshes_manifest_and_passes_gate(tmp_path: Path) -> None:
    repo = _setup_mini_fold_repo(tmp_path)
    helper = repo / "scripts" / "sync_fold_manifests.sh"
    sample = repo / "pkg" / "item.txt"
    manifest_sha = repo / "MANIFEST.sha256"
    fold_manifest = repo / "FOLD_MANIFEST.json"

    old_manifest_sha_hash = _sha256_file(manifest_sha)
    sample.write_text("v2-updated\n", encoding="utf-8")

    env = os.environ.copy()
    env["TMPDIR"] = str(tmp_path / "tmp")
    res = subprocess.run(
        ["bash", str(helper)],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "GATE OK" in res.stdout

    new_manifest_sha_hash = _sha256_file(manifest_sha)
    assert new_manifest_sha_hash != old_manifest_sha_hash

    entries = json.loads(fold_manifest.read_text(encoding="utf-8"))
    assert entries["pkg/item.txt"] == _sha256_file(sample)
    assert entries["MANIFEST.sha256"] == new_manifest_sha_hash

    # Second run is idempotent
    res_second = subprocess.run(
        ["bash", str(helper)],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "GATE OK" in res_second.stdout
    second_entries = json.loads(fold_manifest.read_text(encoding="utf-8"))
    assert second_entries["MANIFEST.sha256"] == _sha256_file(manifest_sha)
