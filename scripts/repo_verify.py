from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import subprocess
import sys
from pathlib import Path


def _is_ignored_gradle_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    return norm == ".gradle" or norm.startswith(".gradle/")

EXCLUDED_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    ".venv-ci",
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


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(root: Path) -> str:
    root_resolved = root.resolve()
    entries: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        dp = Path(dirpath)
        rel_dir = dp.relative_to(root_resolved)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if _should_skip(rel_dir.parts + (d,), d):
                continue
            cand_dir = dp / d
            if cand_dir.is_symlink() and not cand_dir.resolve().is_relative_to(root_resolved):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            rel_parts = rel_dir.parts if rel_dir != Path(".") else ()
            if _should_skip(rel_parts, fname):
                continue
            fpath = dp / fname
            if fpath.is_symlink():
                try:
                    resolved_target = fpath.resolve(strict=True)
                except OSError:
                    continue
                if not resolved_target.is_relative_to(root_resolved) or not resolved_target.is_file():
                    continue
                hash_target = resolved_target
            else:
                if not fpath.is_file():
                    continue
                hash_target = fpath

            try:
                digest = _sha256_file(hash_target)
            except OSError:
                continue
            rel_str = f"./{fpath.relative_to(root_resolved).as_posix()}"
            entries.append(f"{digest}  {rel_str}")

    entries.sort(key=lambda line: line.split("  ", 1)[1])
    return "\n".join(entries) + ("\n" if entries else "")


def verify_manifest(root: Path, manifest_path: Path, verbose: bool = False) -> bool:
    if not manifest_path.is_file():
        if verbose:
            print(f"Manifest missing: {manifest_path}", file=sys.stderr)
        return False
    root_resolved = root.resolve()
    raw_lines = manifest_path.read_text(encoding="utf-8").splitlines()
    lines = [ln for ln in raw_lines if ln.strip()]
    for idx, ln in enumerate(lines, start=1):
        parts = ln.split("  ", 1)
        if len(parts) != 2:
            if verbose:
                print(f"Malformed manifest line {idx}: {ln!r}", file=sys.stderr)
            return False
        expected_hash, rel_name = parts
        target = (root_resolved / rel_name).resolve()
        if not target.is_relative_to(root_resolved) or not target.is_file():
            if verbose:
                print(f"Missing or out-of-root target on line {idx}: {rel_name}", file=sys.stderr)
            return False
        try:
            actual_hash = _sha256_file(target)
        except OSError as exc:
            if verbose:
                print(f"Unreadable target on line {idx} ({rel_name}): {exc}", file=sys.stderr)
            return False
        if not hmac.compare_digest(actual_hash.lower(), expected_hash.lower()):
            if verbose:
                print(
                    f"Hash mismatch on line {idx} ({rel_name}): expected={expected_hash} actual={actual_hash}",
                    file=sys.stderr,
                )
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
            if _is_ignored_gradle_path(str(child)):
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
        if not verify_manifest(root, manifest_file, verbose=True):
            print(
                "Manifest verification failed immediately after write",
                file=sys.stderr,
            )
            return 1
        print(f"Wrote and verified {manifest_file}")
        return 0

    if args.cmd == "manifest-check":
        if verify_manifest(root, manifest_file, verbose=True):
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
