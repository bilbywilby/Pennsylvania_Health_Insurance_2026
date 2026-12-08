#!/usr/bin/env python3
"""Minimal harness to run sample claims through keystone-beta audit and assert JSONL output."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REQUIRED_KEYS = {"claim_id", "cpt_code"}


def resolve_cli_command(cli_bin: str | None) -> list[str]:
    candidate = cli_bin or os.environ.get("KH_CLI_BIN") or "keystone-beta"
    found = shutil.which(candidate)
    if found:
        return [found]
    path_obj = Path(candidate)
    if path_obj.exists() and os.access(path_obj, os.X_OK):
        return [str(path_obj.resolve())]
    raise FileNotFoundError(f"CLI executable not found: {candidate}")


def parse_jsonl_text(text: str, source_label: str) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON on line {line_no} of {source_label}: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"Line {line_no} in {source_label} is not a JSON object")
        missing = REQUIRED_KEYS - set(obj.keys())
        if missing:
            raise ValueError(f"Line {line_no} missing required keys: {sorted(missing)}")
        records.append(obj)
    return records


def parse_jsonl_file(jsonl_path: Path) -> list[dict[str, object]]:
    if not jsonl_path.exists():
        raise FileNotFoundError(f"Expected JSONL output file at {jsonl_path}")
    return parse_jsonl_text(jsonl_path.read_text(encoding="utf-8"), str(jsonl_path))


def run_harness(
    fixture_path: Path,
    work_dir: Path,
    cli_bin: str | None = None,
    rates_path: Path | None = None,
) -> list[dict[str, object]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    rates = rates_path or (Path(__file__).resolve().parent / "fixtures" / "sample_rates.json")

    cmd = [
        *resolve_cli_command(cli_bin),
        "audit",
        "--claims",
        str(fixture_path),
        "--rates",
        str(rates),
    ]

    env = os.environ.copy()
    env["KH_NO_TELEMETRY"] = "1"
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")

    proc = subprocess.run(
        cmd,
        cwd=str(work_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"CLI exited with {proc.returncode}\nCMD: {' '.join(cmd)}\nSTDERR: {proc.stderr.strip()}"
        )

    jsonl_candidates = sorted(work_dir.rglob("*.jsonl"))
    if jsonl_candidates:
        return parse_jsonl_file(jsonl_candidates[0])

    json_lines = [ln for ln in proc.stdout.splitlines() if ln.lstrip().startswith("{")]
    if json_lines:
        return parse_jsonl_text("\n".join(json_lines), "stdout")

    raise ValueError(
        f"No JSONL records produced in {work_dir} or stdout.\nSTDOUT: {proc.stdout.strip()}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run community playground JSONL verification.")
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path(__file__).resolve().parent / "fixtures" / "sample_claims.jsonl",
    )
    parser.add_argument(
        "--rates",
        type=Path,
        default=Path(__file__).resolve().parent / "fixtures" / "sample_rates.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(os.environ.get("TMPDIR", "/tmp")) / "kh_playground_run",
    )
    parser.add_argument("--cli-bin", default=None)
    args = parser.parse_args()

    try:
        rows = run_harness(args.fixture, args.out_dir, cli_bin=args.cli_bin, rates_path=args.rates)
        expected_count = sum(
            1 for line in args.fixture.read_text(encoding="utf-8").splitlines() if line.strip()
        )
        if len(rows) != expected_count:
            raise AssertionError(f"Expected {expected_count} JSONL records, got {len(rows)}")
    except Exception as exc:
        print(f"Playground check failed: {exc}", file=sys.stderr)
        return 1

    print(f"Verified {len(rows)} JSONL records from {args.fixture.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
