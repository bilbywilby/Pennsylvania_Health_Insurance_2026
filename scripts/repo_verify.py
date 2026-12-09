from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

EXCLUDED_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
}
EXCLUDED_FILES = {
    "MANIFEST.sha256",
    ".coverage",
}


def atomic_write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.chmod(mode)
    tmp.replace(path)


def atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def _should_skip(rel_parts: tuple[str, ...], name: str) -> bool:
    if any(part in EXCLUDED_DIRS for part in rel_parts):
        return True
    if name in EXCLUDED_FILES or name.endswith(".tmp"):
        return True
    return False


def build_manifest(root: Path) -> str:
    entries: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "node_modules"]
        dp = Path(dirpath)
        rel_dir = dp.relative_to(root)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not _should_skip(rel_dir.parts + (d,), d)
        )
        for fname in sorted(filenames):
            rel_parts = rel_dir.parts if rel_dir != Path(".") else ()
            if _should_skip(rel_parts, fname):
                continue
            fpath = dp / fname
            if "node_modules" in fpath.parts or (fpath.is_symlink() and not fpath.exists()) or not fpath.is_file():
                continue
            digest = hashlib.sha256(fpath.read_bytes()).hexdigest()
            rel_str = f"./{fpath.relative_to(root).as_posix()}"
            entries.append(f"{digest}  {rel_str}")
    entries.sort(key=lambda line: line.split("  ", 1)[1])
    return "\n".join(entries) + ("\n" if entries else "")


def verify_manifest(root: Path, manifest_path: Path) -> bool:
    if not manifest_path.is_file():
        return False
    raw_lines = manifest_path.read_text(encoding="utf-8").splitlines()
    lines = [ln for ln in raw_lines if ln.strip()]
    for ln in lines:
        parts = ln.split("  ", 1)
        if len(parts) != 2:
            return False
        expected_hash, rel_name = parts
        target = (root / rel_name).resolve()
        if not target.is_file():
            return False
        if "node_modules" in target.parts or (target.is_symlink() and not target.exists()) or not target.is_file():
            continue
        actual_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            return False
    return True


def _run_cmd(cmd: list[str], cwd: Path) -> int:
    proc = subprocess.run(cmd, cwd=str(cwd))
    return proc.returncode


def _remove_path(target: Path) -> None:
    if not target.exists() and not target.is_symlink():
        return
    if target.is_dir() and not target.is_symlink():
        for child in sorted(target.rglob("*"), reverse=True):
            if "node_modules" in child.parts or (child.is_symlink() and not child.exists()):
                continue
            if child.is_file() or child.is_symlink():
                child.unlink()
            elif child.is_dir():
                child.rmdir()
        target.rmdir()
    else:
        target.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Repository build and manifest helper"
    )
    parser.add_argument("--root", default=".", help="Repository root path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser(
        "manifest-write", help="Atomically regenerate MANIFEST.sha256"
    )
    sub.add_parser(
        "manifest-check", help="Verify MANIFEST.sha256 checksums"
    )
    sub.add_parser(
        "build-check",
        help="Run flake8, pytest, and clean artifacts",
    )

    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    manifest_file = root / "MANIFEST.sha256"

    if args.cmd == "manifest-write":
        content = build_manifest(root)
        atomic_write_text(manifest_file, content, mode=0o600)
        if not verify_manifest(root, manifest_file):
            print(
                "Manifest verification failed immediately after write",
                file=sys.stderr,
            )
            return 1
        print(f"Wrote and verified {manifest_file}")
        return 0

    if args.cmd == "manifest-check":
        if verify_manifest(root, manifest_file):
            print("MANIFEST.sha256: OK")
            return 0
        print("MANIFEST.sha256: MISMATCH or MISSING", file=sys.stderr)
        return 1

    if args.cmd == "build-check":
        for cmd in (
            ["flake8", "."],
            ["pytest", "-q"],
        ):
            rc = _run_cmd(cmd, root)
            if rc != 0:
                return rc
        for artifact in (root / ".coverage", root / ".pytest_cache"):
            _remove_path(artifact)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
