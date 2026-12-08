#!/usr/bin/env python3
"""Generate CHANGELOG.md entries and GitHub release notes from git history and PR labels."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

SECTION_ORDER = ("Added", "Fixed", "Changed", "Security", "Known Issues")

LABEL_TO_SECTION = {
    "enhancement": "Added",
    "feature": "Added",
    "feat": "Added",
    "bug": "Fixed",
    "fix": "Fixed",
    "bugfix": "Fixed",
    "chore": "Changed",
    "refactor": "Changed",
    "docs": "Changed",
    "ci": "Changed",
    "security": "Security",
    "known-issue": "Known Issues",
    "known-issues": "Known Issues",
}

CONVENTIONAL_PREFIX_TO_SECTION = {
    "feat": "Added",
    "fix": "Fixed",
    "perf": "Changed",
    "refactor": "Changed",
    "chore": "Changed",
    "docs": "Changed",
    "ci": "Changed",
    "sec": "Security",
    "security": "Security",
}


def run_git(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def get_previous_tag(repo: Path, current_tag: str | None) -> str | None:
    tags_raw = run_git(["tag", "--sort=-creatordate"], repo).splitlines()
    tags = [t.strip() for t in tags_raw if t.strip()]
    if current_tag and current_tag in tags:
        idx = tags.index(current_tag)
        return tags[idx + 1] if idx + 1 < len(tags) else None
    return tags[0] if tags else None


def load_pr_labels(labels_json: Path | None) -> dict[str, list[str]]:
    if labels_json is None:
        env_json = os.environ.get("PR_LABELS_JSON", "").strip()
        if not env_json:
            return {}
        data = json.loads(env_json)
    else:
        data = json.loads(labels_json.read_text(encoding="utf-8"))

    normalized: dict[str, list[str]] = {}
    if isinstance(data, dict):
        for pr_num, labels in data.items():
            key = str(pr_num).lstrip("#")
            if isinstance(labels, list):
                normalized[key] = [str(lbl).lower().strip() for lbl in labels]
    return normalized


def classify_commit(
    subject: str,
    body: str,
    pr_labels_map: dict[str, list[str]],
) -> tuple[str, str, str | None]:
    pr_match = re.search(r"\(#(\d+)\)\s*$", subject)
    pr_num = pr_match.group(1) if pr_match else None

    labels: list[str] = []
    if pr_num and pr_num in pr_labels_map:
        labels.extend(pr_labels_map[pr_num])

    trailer_matches = re.findall(r"(?im)^(?:pr-labels|labels):\s*(.+)$", body)
    for raw in trailer_matches:
        for item in raw.split(","):
            cleaned = item.strip().lower()
            if cleaned:
                labels.append(cleaned)

    section: str | None = None
    for lbl in labels:
        if lbl in LABEL_TO_SECTION:
            section = LABEL_TO_SECTION[lbl]
            break

    clean_subject = re.sub(r"\s*\(#\d+\)\s*$", "", subject).strip()
    conv_match = re.match(r"^([a-zA-Z0-9_-]+)(?:\([^)]+\))?!?:\s*(.+)$", clean_subject)
    if conv_match:
        prefix = conv_match.group(1).lower()
        summary = conv_match.group(2).strip()
        if section is None:
            section = CONVENTIONAL_PREFIX_TO_SECTION.get(prefix, "Changed")
    else:
        summary = clean_subject
        if section is None:
            section = "Changed"

    pr_suffix = f" (#{pr_num})" if pr_num else ""
    return section, f"{summary}{pr_suffix}", pr_num


def collect_entries(
    repo: Path,
    since_ref: str | None,
    until_ref: str,
    pr_labels_map: dict[str, list[str]],
) -> dict[str, list[str]]:
    rev_range = f"{since_ref}..{until_ref}" if since_ref else until_ref
    sep = "\x1e"
    fsep = "\x1f"
    raw = run_git(
        ["log", rev_range, "--no-merges", f"--format=%H{fsep}%s{fsep}%b{sep}"],
        repo,
    )

    grouped: dict[str, list[str]] = defaultdict(list)
    seen: set[str] = set()

    for record in raw.split(sep):
        record = record.strip()
        if not record:
            continue
        parts = record.split(fsep)
        if len(parts) < 2:
            continue
        commit_hash = parts[0].strip()
        subject = parts[1].strip()
        body = parts[2].strip() if len(parts) > 2 else ""

        if commit_hash.startswith("chore(release):"):
            continue

        section, line_item, _ = classify_commit(subject, body, pr_labels_map)
        dedupe_key = f"{section}:{line_item}"
        if dedupe_key not in seen:
            seen.add(dedupe_key)
            grouped[section].append(line_item)

    return grouped


def render_release_entry(version: str, release_date: str, grouped: dict[str, list[str]]) -> str:
    lines = [f"## [{version}] - {release_date}", ""]
    has_any = False
    for section in SECTION_ORDER:
        items = grouped.get(section, [])
        if not items:
            continue
        has_any = True
        lines.append(f"### {section}")
        for item in items:
            lines.append(f"- {item}")
        lines.append("")

    if not has_any:
        lines.append("### Changed")
        lines.append("- Maintenance and release packaging updates.")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def update_changelog(changelog_path: Path, entry_block: str) -> None:
    header = "# Changelog\n\nAll notable changes to this project are documented in this file.\n\n"
    if not changelog_path.exists():
        changelog_path.write_text(header + entry_block + "\n", encoding="utf-8")
        return

    existing = changelog_path.read_text(encoding="utf-8")
    version_heading = entry_block.splitlines()[0]
    if version_heading in existing:
        return

    if existing.startswith("# Changelog"):
        parts = existing.split("\n\n", 2)
        if len(parts) == 3:
            body = parts[2].lstrip("\n")
            updated = f"{parts[0]}\n\n{parts[1]}\n\n{entry_block}\n{body}"
            changelog_path.write_text(updated, encoding="utf-8")
            return

    changelog_path.write_text(header + entry_block + "\n" + existing.lstrip("\n"), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate CHANGELOG.md and release notes.")
    parser.add_argument("--version", required=True, help="Target version or tag (for example, 0.9.0b1 or v0.9.0b1)")
    parser.add_argument("--from-ref", default="", help="Override starting git tag/ref")
    parser.add_argument("--to-ref", default="HEAD", help="Ending git ref (default: HEAD)")
    parser.add_argument("--date", default=date.today().isoformat(), help="Release date (YYYY-MM-DD)")
    parser.add_argument("--changelog", type=Path, default=Path("CHANGELOG.md"))
    parser.add_argument("--release-notes-out", type=Path, default=Path("dist/RELEASE_NOTES.md"))
    parser.add_argument("--pr-labels-json", type=Path, default=None, help="Optional JSON mapping PR number -> label list")
    parser.add_argument("--repo", type=Path, default=Path("."))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    clean_ver = args.version.lstrip("v")
    since_ref = args.from_ref.strip() or get_previous_tag(args.repo, args.version)

    try:
        pr_labels_map = load_pr_labels(args.pr_labels_json)
        grouped = collect_entries(args.repo, since_ref, args.to_ref, pr_labels_map)
        entry_block = render_release_entry(clean_ver, args.date, grouped)
        update_changelog(args.changelog, entry_block)

        args.release_notes_out.parent.mkdir(parents=True, exist_ok=True)
        args.release_notes_out.write_text(entry_block, encoding="utf-8")
    except Exception as exc:
        print(f"Error generating changelog: {exc}", file=sys.stderr)
        return 1

    print(f"Updated {args.changelog} and wrote {args.release_notes_out} for {clean_ver}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
