#!/usr/bin/env python3
"""Keystone Health batch audit CLI.

Usage:
  PYTHONPATH=. .venv-ci/bin/python -m src.cli \
      --config rules_config.yaml --claims claims.jsonl --out reports/ \
      --as-of 2026-12-04 [--jurisdiction PA] [--strict] [--fail-on-violation] [--quiet]

Exit codes:
  0  success (violations found do not affect exit code unless --fail-on-violation)
  1  configuration error (ConfigValidationError)
  2  input error (missing claims file, missing HMAC secret, bad --as-of, strict parse failure)
  3  partial failure — at least one claim failed to parse/evaluate; batch continued
  4  violations found and --fail-on-violation set
Stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from dataclasses import fields as dataclass_fields, is_dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from src.plugin_loader import ConfigValidationError, YAMLPluginLoader
from src.engine import ForensicAuditEngine, resolve_hmac_secret
from src.sol_rule import FindingSeverity

EXIT_OK, EXIT_CONFIG, EXIT_INPUT, EXIT_PARTIAL, EXIT_VIOLATIONS = 0, 1, 2, 3, 4
VIOLATION_SEVERITIES = {FindingSeverity.VIOLATION}


def _atomic_write(path: Path, text: str) -> None:
    """Write via temp file + os.replace in same dir: no torn reports ever."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _next_run_dir(base: Path) -> Path:
    """UTC timestamped run dir; ordinal suffix on same-second collision.
    Never overwrites an existing run — in a forensic tool that's evidence destruction."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate, ordinal = base / stamp, 1
    while candidate.exists():
        ordinal += 1
        candidate = base / f"{stamp}-{ordinal}"
    candidate.mkdir(parents=True)
    return candidate


def _resolve_claim_record_cls():
    from src import engine as engine_mod
    from src import schema as schema_mod
    from src import sol_rule as sol_mod

    for mod in (engine_mod, schema_mod, sol_mod):
        for name in ("MedicalClaimRecord", "ClaimRecord"):
            cls = getattr(mod, name, None)
            if cls is not None:
                return cls
    return None


_RULE_RECORD_KEYS = {
    "consumer_cost_share_demanded",
    "is_emergency_service",
    "is_oon_ancillary_at_in_network_facility",
    "is_nonprofit_501r_hospital",
    "fap_screened_or_120_days_elapsed",
    "eca_initiated",
    "sol_check_applies",
    "breach_date",
    "audit_as_of_date",
    "tolling_pause_days",
}


_PARITY_BOOL = {
    "is_emergency_service", "is_oon_ancillary_at_in_network_facility",
    "is_nonprofit_501r_hospital", "fap_screened_or_120_days_elapsed",
    "eca_initiated", "sol_check_applies",
}
_PARITY_NUM = {"consumer_cost_share_demanded"}


def _build_record(payload, line_no, as_of_date=None):
    """Parity claims keep field presence; strict names and types."""
    from types import SimpleNamespace

    keys = _PARITY_BOOL | _PARITY_NUM
    if "claim_id" in payload and (set(payload) & keys):
        bad = set(payload) - keys - {"claim_id"}
        if bad:
            raise ValueError(
                f"line {line_no}: unknown claim fields: {sorted(bad)}"
            )
        for k in _PARITY_BOOL & set(payload):
            if payload[k] is not None and not isinstance(payload[k], bool):
                raise ValueError(
                    f"line {line_no}: {k} must be true, false or null"
                )
        v = payload.get("consumer_cost_share_demanded")
        if v is not None and (
            isinstance(v, bool) or not isinstance(v, (int, float))
        ):
            raise ValueError(
                f"line {line_no}: consumer_cost_share_demanded "
                "must be a number or null"
            )
        return SimpleNamespace(**payload)

    record_cls = _resolve_claim_record_cls()
    if record_cls is None:
        return payload
    if is_dataclass(record_cls):
        allowed = {f.name for f in dataclass_fields(record_cls)}
    else:
        allowed = set(getattr(record_cls, "__annotations__", {}))
    if allowed:
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(
                f"line {line_no}: unknown claim fields: {sorted(unknown)}"
            )
        return record_cls(**{k: v for k, v in payload.items() if k in allowed})
    return record_cls(**payload)


def _audit_one(engine: ForensicAuditEngine, record: Any, line_no: int) -> dict[str, Any]:
    result = engine.audit_claim(record)
    findings = []
    for f in result.get("findings", []):
        findings.append(f.__dict__ if hasattr(f, "__dict__") and not isinstance(f, dict) else f)
    violations = sum(
        1
        for f in findings
        if str(f.get("severity", "")).upper() in {s.value for s in VIOLATION_SEVERITIES}
        or str(f.get("severity", "")).upper() == "CRITICAL"
    )
    return {
        "line_number": line_no,
        "claim_ref": result.get("claim_ref") or getattr(record, "invoice_id", f"line-{line_no}"),
        "findings": findings,
        "rule_trail": result.get("rule_trail", []),
        "violation_count": violations,
    }


def _write_run_artifacts(
    run_dir: Path,
    as_of: str,
    jurisdiction: str,
    config_path: Path,
    config_sha: str,
    evaluated: int,
    skipped_off: int,
    failed: int,
    violations_total: int,
    report_lines: list[str],
    failed_lines: list[str],
    exit_code: int,
    quiet: bool,
) -> None:
    summary = {
        "run_id": run_dir.name,
        "as_of": as_of,
        "jurisdiction": jurisdiction,
        "config_path": str(config_path),
        "config_sha256": config_sha,
        "counts": {
            "evaluated": evaluated,
            "skipped_configured_off": skipped_off,
            "failed": failed,
            "violations": violations_total,
        },
        "exit_code": exit_code,
    }
    _atomic_write(run_dir / "summary.json", json.dumps(summary, indent=2, sort_keys=True) + "\n")
    _atomic_write(run_dir / "report.jsonl", "\n".join(report_lines) + ("\n" if report_lines else ""))
    _atomic_write(run_dir / "failed.jsonl", "\n".join(failed_lines) + ("\n" if failed_lines else ""))
    os.chmod(run_dir, 0o700)
    for p in run_dir.iterdir():
        os.chmod(p, 0o600)
    if not quiet:
        print(
            f"run {run_dir.name}: {evaluated} evaluated, {failed} failed, "
            f"{violations_total} violations -> {run_dir}/summary.json"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="keystone-health audit",
        description="Batch forensic audit of medical claims (PA rules engine).",
        epilog="HMAC secret is read exclusively from PA_AUDIT_HMAC_SECRET. "
        "Exit codes: 0 ok, 1 config, 2 input, 3 partial, 4 violations w/ --fail-on-violation.",
    )
    parser.add_argument("--config", required=True, help="rules_config.yaml (or .json)")
    parser.add_argument("--claims", required=True, help="JSONL file, one claim object per line")
    parser.add_argument("--out", required=True, help="reports base directory")
    parser.add_argument(
        "--as-of",
        default=date.today().isoformat(),
        help="audit as-of date YYYY-MM-DD (fix for reproducible runs)",
    )
    parser.add_argument("--jurisdiction", default="PA", help="recorded in summary; config-driven")
    parser.add_argument("--fail-on-violation", action="store_true")
    parser.add_argument("--strict", action="store_true", help="fail fast on first malformed record")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    # Gate 1: HMAC secret BEFORE any output directory exists (exit 2)
    try:
        resolve_hmac_secret()
    except ValueError as e:
        print(f"INPUT ERROR: {e}", file=sys.stderr)
        return EXIT_INPUT

    try:
        datetime.strptime(args.as_of, "%Y-%m-%d")
    except ValueError:
        print(f"INPUT ERROR: invalid --as-of {args.as_of!r} (want YYYY-MM-DD)", file=sys.stderr)
        return EXIT_INPUT

    # Gate 2: config load (exit 1)
    config_path = Path(args.config).expanduser()
    try:
        rules = YAMLPluginLoader().load_from_yaml_path(config_path)
    except ConfigValidationError as e:
        print(f"CONFIG ERROR: {e}", file=sys.stderr)
        return EXIT_CONFIG

    engine = ForensicAuditEngine(rules=rules)

    # Gate 3: claims file readable (exit 2)
    claims_path = Path(args.claims).expanduser()
    if not claims_path.exists():
        print(f"INPUT ERROR: claims file not found: {claims_path}", file=sys.stderr)
        return EXIT_INPUT
    config_sha = hashlib.sha256(config_path.read_bytes()).hexdigest()

    run_dir = _next_run_dir(Path(args.out).expanduser())
    evaluated = skipped_off = failed = violations_total = 0
    report_lines: list[str] = []
    failed_lines: list[str] = []
    strict_abort = False

    with open(claims_path, encoding="utf-8") as f:
        for line_no, raw in enumerate(f, start=1):
            if not raw.strip():
                continue
            try:
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError("claim must be a JSON object")
                record = _build_record(payload, line_no)
                entry = _audit_one(engine, record, line_no)
                evaluated += 1
                violations_total += entry["violation_count"]
                report_lines.append(json.dumps(entry, sort_keys=True, default=str))
            except Exception as e:
                failed_lines.append(
                    json.dumps(
                        {
                            "line_number": str(line_no),
                            "error_type": type(e).__name__,
                            "error": str(e),
                        },
                        sort_keys=True,
                    )
                )
                failed += 1
                if args.strict:
                    print(
                        f"INPUT ERROR: strict mode, first malformed record at line {line_no}: {e}",
                        file=sys.stderr,
                    )
                    strict_abort = True
                    break

    for line in report_lines:
        trail = json.loads(line)["rule_trail"]
        skipped_off += sum(1 for item in trail if item.get("status") == "SKIPPED_CONFIGURED_OFF")

    if strict_abort:
        exit_code = EXIT_INPUT
    elif failed:
        exit_code = EXIT_PARTIAL
    elif args.fail_on_violation and violations_total > 0:
        exit_code = EXIT_VIOLATIONS
    else:
        exit_code = EXIT_OK

    _write_run_artifacts(
        run_dir=run_dir,
        as_of=args.as_of,
        jurisdiction=args.jurisdiction,
        config_path=config_path,
        config_sha=config_sha,
        evaluated=evaluated,
        skipped_off=skipped_off,
        failed=failed,
        violations_total=violations_total,
        report_lines=report_lines,
        failed_lines=failed_lines,
        exit_code=exit_code,
        quiet=args.quiet,
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
