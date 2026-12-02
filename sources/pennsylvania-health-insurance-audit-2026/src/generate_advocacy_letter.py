from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Dict, Iterable, List


def utc_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def validate_iso_date(value: str) -> str:
    parsed = datetime.strptime(value, "%Y-%m-%d")
    return parsed.strftime("%Y-%m-%d")


def parse_details(pairs: Iterable[str]) -> Dict[str, str]:
    details: Dict[str, str] = {}
    for item in pairs:
        if "=" not in item:
            raise ValueError(f"Invalid detail (expected key=value): {item!r}")
        key, val = item.split("=", 1)
        clean_key = key.strip()
        if not clean_key:
            raise ValueError(f"Empty detail key in item: {item!r}")
        details[clean_key] = val.strip()
    return details


def render_letter(recipient: str, subject: str, letter_date: str, details: Dict[str, str]) -> str:
    lines: List[str] = [
        f"Date: {validate_iso_date(letter_date)}",
        f"To: {recipient}",
        f"Subject: {subject}",
        "",
    ]
    for key in sorted(details):
        lines.append(f"- {key}: {details[key]}")
    return "\n".join(lines).rstrip() + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate Pennsylvania health advocacy letter.")
    parser.add_argument("--recipient", required=True, help="Recipient agency, insurer, or provider")
    parser.add_argument("--subject", required=True, help="Letter subject line")
    parser.add_argument("--date", dest="letter_date", default=None, help="ISO date YYYY-MM-DD (defaults to UTC today)")
    parser.add_argument("--detail", action="append", default=[], help="Repeatable key=value detail entry")
    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    effective_date = validate_iso_date(args.letter_date) if args.letter_date else validate_iso_date(utc_today_str())
    details = parse_details(args.detail)
    print(render_letter(args.recipient, args.subject, effective_date, details), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
