import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile

LEDGER_MD = "CITATIONS.md"
LEDGER_JSON = "citations.json"
STALE_DAYS = 180

STYLE_PATTERNS = {
    "bracket": re.compile(r"(?<!\[)\[(CIT-\d+)\](?!\])"),
    "paren": re.compile(r"(?<!\()\((CIT-\d+)\)(?!\))"),
    "bare": re.compile(r"(?<![\[\(\w-])(CIT-\d+)(?![\]\)\w-])"),
    "all": re.compile(
        r"(?:\[(CIT-\d+)\]|\((CIT-\d+)\)|(?<![\[\(\w-])(CIT-\d+)(?![\]\)\w-]))"
    ),
}


def get_citation_regex(style: str = "bracket") -> re.Pattern:
    if style not in STYLE_PATTERNS:
        raise ValueError(f"Unsupported citation style: {style}")
    return STYLE_PATTERNS[style]


def extract_citations(text: str, style: str = "bracket") -> list[str]:
    pattern = get_citation_regex(style)
    citations: list[str] = []
    for match in pattern.findall(text):
        if isinstance(match, tuple):
            token = next((part for part in match if part), "")
        else:
            token = match
        if token:
            citations.append(token)
    return citations


def _atomic_write_text(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _acquire_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _release_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def get_ledger_ids(target_dir) -> set[str] | None:
    target_path = Path(target_dir)
    json_path = target_path / LEDGER_JSON

    if json_path.exists():
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return set(data.keys())
        except json.JSONDecodeError:
            print(f"Warning: {LEDGER_JSON} is invalid JSON. Falling back to {LEDGER_MD}.")

    md_path = target_path / LEDGER_MD
    if md_path.exists():
        content = md_path.read_text(encoding="utf-8", errors="replace")
        return set(extract_citations(content, style="all"))

    return None


def scan_repo_citations(target_dir, style: str = "bracket"):
    target_path = Path(target_dir)
    citations_map = defaultdict(list)
    all_found: set[str] = set()

    for md_file in sorted(target_path.rglob("*.md")):
        if md_file.name in (LEDGER_MD, LEDGER_JSON):
            continue
        rel_path = str(md_file.relative_to(target_path))
        lines = md_file.read_text(encoding="utf-8", errors="replace").splitlines()

        in_code_block = False
        for line_no, line in enumerate(lines, start=1):
            if line.strip().startswith("```"):
                in_code_block = not in_code_block
                continue
            if in_code_block:
                continue

            found = extract_citations(line, style=style)
            if not found:
                continue

            snippet = " ".join(line.strip().split())
            if len(snippet) > 120:
                snippet = snippet[:117] + "..."
            for cit_id in found:
                all_found.add(cit_id)
                citations_map[cit_id].append((rel_path, line_no, snippet))

    return all_found, citations_map


def seed_ledger(target: Path, all_found: set[str], ledger_ids: set[str]) -> int:
    new_ids = sorted(all_found - ledger_ids)
    if not new_ids:
        return 0

    lock_fd = _acquire_lock(target / ".citations.lock")
    try:
        json_path = target / LEDGER_JSON
        registry: dict[str, dict[str, str]] = {}
        if json_path.exists():
            try:
                loaded = json.loads(json_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    registry = loaded
            except json.JSONDecodeError:
                registry = {}

        today = datetime.now().strftime("%Y-%m-%d")
        for cit in new_ids:
            registry[cit] = {
                "description": "TODO: add description",
                "url": "",
                "last_verified": today,
                "status": "pending",
            }

        _atomic_write_text(json_path, json.dumps(registry, indent=2) + "\n", mode=0o600)

        md_path = target / LEDGER_MD
        existing_md = ""
        if md_path.exists() and md_path.stat().st_size > 0:
            existing_md = md_path.read_text(encoding="utf-8", errors="replace")
            if not existing_md.endswith("\n"):
                existing_md += "\n"
        new_lines = "".join(f"- [{cit}] TODO: add source reference\n" for cit in new_ids)
        _atomic_write_text(md_path, existing_md + new_lines, mode=0o600)

        ledger_ids.update(new_ids)
        return len(new_ids)
    finally:
        _release_lock(lock_fd)


def run_audit(args) -> None:
    style = getattr(args, "style", "bracket")
    target = Path(args.path)
    all_found, citations_map = scan_repo_citations(target, style=style)
    ledger_ids = get_ledger_ids(target)

    if getattr(args, "seed", False):
        current_ids = set() if ledger_ids is None else set(ledger_ids)
        seeded_count = seed_ledger(target, all_found, current_ids)
        if seeded_count > 0:
            print(f"Seeded {seeded_count} citations into {LEDGER_JSON} and {LEDGER_MD}.")
        ledger_ids = current_ids

    if ledger_ids is None:
        print(f"Error: No ledger found ({LEDGER_MD} or {LEDGER_JSON}) in {target}")
        sys.exit(1)

    orphans = all_found - ledger_ids
    deadwood = ledger_ids - all_found

    if not orphans and not deadwood:
        print("All citations are synchronized.")
        sys.exit(0)

    if orphans:
        print("\nOrphaned Citations (used in Markdown, missing from registry):")
        for cit in sorted(orphans):
            for rel_path, line_no, snippet in sorted(citations_map[cit]):
                print(f"  - {cit} -> {rel_path}:L{line_no}: {snippet}")

    if deadwood:
        print("\nDeadwood Citations (in registry, unused in Markdown):")
        for cit in sorted(deadwood):
            print(f"  - {cit}")

    sys.exit(1)


def run_verify(args) -> None:
    target = Path(args.path)
    stale_days = getattr(args, "stale_days", STALE_DAYS)
    json_path = target / LEDGER_JSON
    if not json_path.exists():
        print(f"Error: {LEDGER_JSON} not found. Cannot perform stale check.")
        sys.exit(1)

    data = json.loads(json_path.read_text(encoding="utf-8"))
    stale: list[tuple[str, str]] = []
    now = datetime.now()

    for cit_id, meta in data.items():
        if not isinstance(meta, dict):
            stale.append((cit_id, "Invalid metadata entry"))
            continue
        last_date_str = meta.get("last_verified")
        if not last_date_str:
            stale.append((cit_id, "Never verified"))
            continue
        try:
            last_date = datetime.strptime(last_date_str, "%Y-%m-%d")
            if now - last_date > timedelta(days=stale_days):
                stale.append((cit_id, f"Last verified {last_date_str}"))
        except ValueError:
            stale.append((cit_id, "Invalid date format"))

    if not stale:
        print("All citations are fresh.")
        sys.exit(0)

    print(f"\nStale Citations (not verified in {stale_days} days):")
    for cit_id, reason in sorted(stale):
        print(f"  - {cit_id}: {reason}")
    sys.exit(1)


def run_discover(args) -> None:
    style = getattr(args, "style", "bracket")
    all_found, _ = scan_repo_citations(Path(args.path), style=style)
    if not all_found:
        print("No citations found.")
    else:
        print("\n".join(sorted(all_found)))


def run_seed(args) -> None:
    style = getattr(args, "style", "bracket")
    target = Path(args.path)
    all_found, _ = scan_repo_citations(target, style=style)
    ledger_ids = get_ledger_ids(target) or set()

    seeded_count = seed_ledger(target, all_found, ledger_ids)
    if seeded_count == 0:
        print("No new citations to seed.")
        return

    print(f"Seeded {seeded_count} citations into {LEDGER_JSON} and {LEDGER_MD}.")


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("path", help="Target repository directory")
    parser.add_argument(
        "--style",
        choices=["bracket", "paren", "bare", "all"],
        default="bracket",
        help="Citation match style: bracket ([CIT-N]), paren ((CIT-N)), bare (CIT-N), or all (default: bracket)",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Keystone Citation Toolkit")
    subparsers = parser.add_subparsers(dest="command", required=True)

    audit_p = subparsers.add_parser("audit", help="Audit citations against registry")
    add_common_args(audit_p)
    audit_p.add_argument(
        "--seed",
        action="store_true",
        help="Seed missing citations into registry before auditing",
    )
    audit_p.set_defaults(func=run_audit)

    verify_p = subparsers.add_parser("verify", help="Check for stale citations in registry")
    verify_p.add_argument("path", help="Target repository directory")
    verify_p.add_argument(
        "--stale-days",
        type=int,
        default=STALE_DAYS,
        help=f"Staleness threshold in days (default: {STALE_DAYS})",
    )
    verify_p.set_defaults(func=run_verify)

    disc_p = subparsers.add_parser("discover", help="List all citations in repo")
    add_common_args(disc_p)
    disc_p.set_defaults(func=run_discover)

    seed_p = subparsers.add_parser("seed", help="Seed missing citations into registry")
    add_common_args(seed_p)
    seed_p.set_defaults(func=run_seed)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
