#!/usr/bin/env python3
"""Bump project version in pyproject.toml and PKG_NAME in verify_and_package.sh."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bump project version and package archive name.")
    parser.add_argument("--part", choices=("major", "minor", "patch"), default="patch")
    parser.add_argument("--prerelease", default="", help="Optional suffix such as b1 or rc1")
    parser.add_argument("--pyproject", type=Path, default=Path("pyproject.toml"))
    parser.add_argument("--pkg-script", type=Path, default=Path("verify_and_package.sh"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.pyproject.exists():
        sys.exit(f"Missing {args.pyproject}")

    proj_text = args.pyproject.read_text(encoding="utf-8")
    match = re.search(r'(?m)^(version\s*=\s*")([^"]+)(")', proj_text)
    if not match:
        sys.exit("Version field not found in pyproject.toml")

    old_version = match.group(2)
    base_str = re.sub(r"(a|b|rc|dev)\d+$", "", old_version)
    parts = [int(x) for x in base_str.split(".")]
    if len(parts) != 3:
        sys.exit(f"Expected MAJOR.MINOR.PATCH base version, got: {old_version}")

    major, minor, patch = parts
    if args.part == "major":
        major, minor, patch = major + 1, 0, 0
    elif args.part == "minor":
        minor, patch = minor + 1, 0
    else:
        patch += 1

    new_base = f"{major}.{minor}.{patch}"
    new_version = f"{new_base}{args.prerelease}" if args.prerelease else new_base

    updated_proj, count = re.subn(
        r'(?m)^(version\s*=\s*")([^"]+)(")',
        rf"\g<1>{new_version}\g<3>",
        proj_text,
        count=1,
    )
    if count != 1:
        sys.exit("Failed to update version uniquely in pyproject.toml")
    args.pyproject.write_text(updated_proj, encoding="utf-8")

    if args.pkg_script.exists():
        sh_text = args.pkg_script.read_text(encoding="utf-8")
        archive_name = f"keystone_health_beta-{new_version}.tar.gz"
        updated_sh, sh_count = re.subn(
            r'(?m)^(PKG_NAME=")[^"]+(")',
            rf"\g<1>{archive_name}\g<2>",
            sh_text,
            count=1,
        )
        if sh_count == 1:
            args.pkg_script.write_text(updated_sh, encoding="utf-8")

    print(f"Bumped version: {old_version} -> {new_version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
