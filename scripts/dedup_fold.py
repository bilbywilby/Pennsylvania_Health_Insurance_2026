#!/usr/bin/env python3
"""Deduplicate byte-identical folded files in PA_Health_Folded_2026."""

import argparse
import re
import subprocess
import sys
from pathlib import Path


def parse_dups(output: str) -> list[str]:
    dups: list[str] = []
    for line in output.splitlines():
        match = re.match(r"^\s*DUP:\s+(.+?)\s*$", line)
        if match:
            dups.append(match.group(1).strip())
    return sorted(set(dups))


def prune_empty_dirs(sources_dir: Path) -> int:
    pruned = 0
    if not sources_dir.is_dir():
        return pruned
    for entry in sorted(sources_dir.rglob("*"), reverse=True):
        if entry.is_dir():
            try:
                entry.rmdir()
                pruned += 1
            except OSError:
                pass
    return pruned


def run_dedup(repo_root: Path, max_passes: int = 25, dry_run: bool = False) -> int:
    reconciler = repo_root / "reconcile_fold_manifest.py"
    if not reconciler.is_file():
        print(f"ERROR: Missing reconciler script: {reconciler}", file=sys.stderr)
        return 1

    resolved_root = repo_root.resolve()
    total_removed = 0

    for pass_idx in range(1, max_passes + 1):
        proc = subprocess.run(
            ["python3", str(reconciler)],
            cwd=str(repo_root),
            text=True,
            capture_output=True,
            check=False,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        dups = parse_dups(combined)

        if not dups:
            print(f"Pass {pass_idx}: 0 DUP entries remaining (total removed: {total_removed}).")
            break

        if dry_run:
            print(f"[dry-run] Pass {pass_idx}: would remove {len(dups)} DUP files:")
            for rel in dups[:10]:
                print(f"  - {rel}")
            if len(dups) > 10:
                print(f"  ... and {len(dups) - 10} more")
            return 0

        removed_this_pass = 0
        for rel in dups:
            target = (repo_root / rel).resolve()
            if target.is_file() and target.is_relative_to(resolved_root):
                target.unlink()
                removed_this_pass += 1
                total_removed += 1

        print(f"Pass {pass_idx}: removed {removed_this_pass} DUP files (total: {total_removed}).")
        subprocess.run(
            ["python3", str(reconciler), "--write", "--refresh-sidecar"],
            cwd=str(repo_root),
            check=True,
        )
    else:
        print("ERROR: Exceeded maximum deduplication passes.", file=sys.stderr)
        return 1

    pruned_dirs = prune_empty_dirs(repo_root / "sources")
    if pruned_dirs:
        print(f"Pruned {pruned_dirs} empty directories under sources/.")

    subprocess.run(["python3", str(reconciler)], cwd=str(repo_root), check=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Deduplicate byte-identical folded files.")
    parser.add_argument(
        "--repo-root",
        default=str(Path.home() / "pa_health_repos" / "PA_Health_Folded_2026"),
        help="Path to PA_Health_Folded_2026 repository root",
    )
    parser.add_argument("--max-passes", type=int, default=25, help="Maximum deduplication passes")
    parser.add_argument("--dry-run", action="store_true", help="Preview removals without modifying files")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).expanduser().resolve()
    if not repo_root.is_dir():
        print(f"ERROR: Repository root not found: {repo_root}", file=sys.stderr)
        return 1

    return run_dedup(repo_root, max_passes=args.max_passes, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
