import argparse
import fnmatch
import os
import shutil
import subprocess
from pathlib import Path
from typing import List


DEFAULT_CANDIDATES = [
    "Keystone_Health",
    "keystone",
    "keystone-health-advocate-pa-medical-rights-wiki-forensic-tool",
    "keystone_pdf_text",
    "keystone_sync.py",
    "keystone_triage.sh",
    "keystone_verify.sh",
    "keystone_fix.sh",
    "keystone_fix2.sh",
    "keystone_fix3.sh",
    "keystone_fix4.sh",
    "bootstrap_keystone.sh",
    "bootstrap_keystone_env.sh",
    "ship_nsa_dispute_kit.sh",
    "pa_aca_briefing_py2027_final.html",
    "pa_nov2026_review",
    "pa_ra_onepagers",
]

EXCLUDED_PATTERNS = [
    "*.bundle",
    "*.tar.gz",
    "*.tgz",
    "*.zip",
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*pii*",
    "*phi*",
]


def is_excluded_path(path: Path) -> bool:
    name_lower = path.name.lower()
    path_lower = str(path).lower()
    for pat in EXCLUDED_PATTERNS:
        pat_lower = pat.lower()
        if fnmatch.fnmatchcase(name_lower, pat_lower) or fnmatch.fnmatchcase(path_lower, pat_lower):
            return True
    return False


def collect_candidates(home_dir: Path, dest_repo: Path, extra_names: List[str] | None = None) -> List[Path]:
    names = list(DEFAULT_CANDIDATES)
    if extra_names:
        for item in extra_names:
            if item and item not in names:
                names.append(item)

    found: List[Path] = []
    dest_resolved = dest_repo.expanduser().resolve()
    for name in names:
        src = (home_dir / name).expanduser()
        if not src.exists():
            continue
        src_resolved = src.resolve()
        if src_resolved == dest_resolved or dest_resolved in src_resolved.parents:
            continue
        if is_excluded_path(src):
            continue
        found.append(src)
    return found


def fold_candidates(
    home_dir: Path,
    dest_repo: Path,
    dry_run: bool = True,
    extra_names: List[str] | None = None,
) -> List[str]:
    fold_dir = dest_repo / "folded_inbox"
    actions: List[str] = []
    for src in collect_candidates(home_dir, dest_repo, extra_names=extra_names):
        target = fold_dir / src.name
        if dry_run:
            actions.append(f"[DRY_RUN] {src} -> {target}")
        else:
            fold_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(target))
            actions.append(f"[MOVED] {src} -> {target}")
    return actions


def run_git_sync(dest_repo: Path, commit_msg: str, do_push: bool = False) -> None:
    subprocess.run(["git", "-C", str(dest_repo), "add", "-A"], check=True)
    diff_rc = subprocess.run(
        ["git", "-C", str(dest_repo), "diff", "--cached", "--quiet"],
        check=False,
    ).returncode
    if diff_rc != 0:
        subprocess.run(
            ["git", "-C", str(dest_repo), "commit", "-m", commit_msg],
            check=True,
        )
    if do_push:
        branch = subprocess.check_output(
            ["git", "-C", str(dest_repo), "rev-parse", "--abbrev-ref", "HEAD"],
            text=True,
        ).strip()
        subprocess.run(["git", "-C", str(dest_repo), "push", "-u", "origin", branch], check=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fold Keystone & PA health files into PA_Health_Folded_2026")
    parser.add_argument(
        "--home-dir",
        default=os.environ.get("HOME", str(Path.home())),
        help="Home directory to scan (default: $HOME)",
    )
    parser.add_argument(
        "--dest-repo",
        default=str(Path(os.environ.get("HOME", str(Path.home()))) / "pa_health_repos/PA_Health_Folded_2026"),
        help="Target folded repository path",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually move files (default is dry-run preview)",
    )
    parser.add_argument(
        "--git-sync",
        action="store_true",
        help="Stage and commit folded changes in --dest-repo (requires --apply)",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Push current branch to origin after committing (requires --apply and --git-sync)",
    )
    parser.add_argument(
        "--extra",
        nargs="*",
        default=[],
        help="Additional relative names under --home-dir to check",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    home_dir = Path(args.home_dir).expanduser()
    dest_repo = Path(args.dest_repo).expanduser()

    dry_run = not args.apply
    lines = fold_candidates(home_dir, dest_repo, dry_run=dry_run, extra_names=args.extra)
    for line in lines:
        print(line)
    print(f"Matched items: {len(lines)} (dry_run={dry_run})")

    if args.apply and args.git_sync:
        if not (dest_repo / ".git").is_dir():
            print(f"Missing git repository: {dest_repo}")
            return 1
        run_git_sync(
            dest_repo,
            commit_msg="chore(pa-folded): fold Keystone and PA health files",
            do_push=args.push,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
