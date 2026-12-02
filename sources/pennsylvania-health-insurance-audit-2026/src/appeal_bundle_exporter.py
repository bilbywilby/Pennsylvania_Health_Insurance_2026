from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional, Sequence


QUANT_CENTS = Decimal("0.01")
MONEY_RE = re.compile(r"^-?\d+\.\d{2}$")
SRC_DIR = Path(__file__).resolve().parent
AUDITOR_PATH = SRC_DIR / "forensic_pricing_auditor.py"


def load_pricing_auditor(module_name: str = "forensic_pricing_auditor"):
    """Dynamically load forensic_pricing_auditor.py and register it in sys.modules."""
    spec = importlib.util.spec_from_file_location(module_name, AUDITOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load pricing auditor from {AUDITOR_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def atomic_write_json(target_path: Path, payload: dict[str, Any], mode: int = 0o600) -> Path:
    """Atomically write formatted JSON with LF endings and strict file permissions."""
    resolved = target_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    old_umask = os.umask(0o077)
    tmp_path: Optional[Path] = None
    try:
        fd, raw_tmp = tempfile.mkstemp(
            prefix=f".{resolved.name}.",
            suffix=".tmp",
            dir=str(resolved.parent),
        )
        tmp_path = Path(raw_tmp)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, resolved)
        tmp_path = None
    finally:
        os.umask(old_umask)
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return resolved


def _load_existing_issues(existing_bundle_path: Optional[Path]) -> list[dict[str, Any]]:
    """Preserve prior appeal issues from an existing appeal_bundle.json if available."""
    if existing_bundle_path is None or not existing_bundle_path.is_file():
        return []
    raw = json.loads(existing_bundle_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return []
    issues = raw.get("issues")
    if not isinstance(issues, list):
        return []
    return [item for item in issues if isinstance(item, dict)]


def validate_appeal_bundle_payload(payload: dict[str, Any]) -> None:
    """Validate required fields, types, and two-decimal currency formatting."""
    required_top = {
        "claim_id",
        "reason_code",
        "is_facility",
        "pricing_summary",
        "line_audits",
        "issues",
    }
    missing = required_top - set(payload.keys())
    if missing:
        raise ValueError(f"Appeal bundle missing required keys: {sorted(missing)}")

    summary = payload.get("pricing_summary")
    if not isinstance(summary, dict):
        raise ValueError("pricing_summary must be a dictionary")

    money_keys = (
        "total_billed",
        "total_allowed",
        "total_fmv",
        "total_overcharge_vs_fmv",
        "claim_variance_pct",
    )
    for key in money_keys:
        val = summary.get(key)
        if not isinstance(val, str) or not MONEY_RE.match(val):
            raise ValueError(f"pricing_summary.{key} must be a 2-decimal string, got {val!r}")

    if not isinstance(summary.get("claim_tier"), str) or not summary["claim_tier"].strip():
        raise ValueError("pricing_summary.claim_tier must be a non-empty string")

    if not isinstance(payload.get("line_audits"), list):
        raise ValueError("line_audits must be a list")

    if not isinstance(payload.get("issues"), list):
        raise ValueError("issues must be a list")


def build_appeal_bundle_payload(
    claim_path: Path,
    pfs_csv_path: Path,
    ncci_path: Path,
    existing_bundle_path: Optional[Path] = None,
    modifier: Decimal | int | float | str = Decimal("1.0000"),
    auditor_module: Any = None,
) -> dict[str, Any]:
    """Build and validate structured appeal bundle JSON payload from claim, PFS, and NCCI fixtures."""
    auditor = auditor_module if auditor_module is not None else load_pricing_auditor()
    claim = auditor.load_claim_json(claim_path)
    pfs_table = auditor.load_pfs_csv(pfs_csv_path)
    ncci_rules = auditor.load_ncci_rules(ncci_path)
    line_audits: Sequence[Any] = auditor.audit_claim_payload(
        claim=claim,
        pfs_table=pfs_table,
        ncci_rules=ncci_rules,
        modifier=modifier,
    )

    total_billed = Decimal("0.00")
    total_allowed = Decimal("0.00")
    total_fmv = Decimal("0.00")
    audited_lines: list[dict[str, Any]] = []

    for audit in line_audits:
        total_billed += audit.billed_amount
        total_allowed += audit.allowed_amount
        total_fmv += audit.fmv_total
        overcharge_vs_fmv = auditor.quantize_cents(audit.billed_amount - audit.fmv_total)
        audited_lines.append(
            {
                "line_id": audit.line_id,
                "hcpcs": audit.hcpcs,
                "units": audit.units,
                "billed_amount": f"{audit.billed_amount.quantize(QUANT_CENTS):.2f}",
                "allowed_amount": f"{audit.allowed_amount.quantize(QUANT_CENTS):.2f}",
                "benchmark_rate": f"{audit.benchmark_rate.quantize(QUANT_CENTS):.2f}",
                "fmv_total": f"{audit.fmv_total.quantize(QUANT_CENTS):.2f}",
                "overcharge_vs_fmv": f"{overcharge_vs_fmv:.2f}",
                "variance_pct": f"{audit.variance_pct:.2f}",
                "tier": audit.tier,
                "modifier_indicator": audit.modifier_indicator,
                "bundling_flags": list(audit.bundling_flags),
            }
        )

    total_billed_q = auditor.quantize_cents(total_billed)
    total_allowed_q = auditor.quantize_cents(total_allowed)
    total_fmv_q = auditor.quantize_cents(total_fmv)
    claim_variance_pct = (
        auditor.compute_variance_pct(total_billed_q, total_fmv_q)
        if total_fmv_q > Decimal("0.00")
        else Decimal("0.00")
    )
    claim_tier = (
        auditor.classify_variance_tier(claim_variance_pct)
        if total_fmv_q > Decimal("0.00")
        else "Pass"
    )

    existing_issues = _load_existing_issues(existing_bundle_path)
    payload = {
        "claim_id": str(claim.get("claim_id", "")),
        "reason_code": str(claim.get("reason_code", "")),
        "is_facility": bool(claim.get("is_facility", False)),
        "pricing_summary": {
            "total_billed": f"{total_billed_q:.2f}",
            "total_allowed": f"{total_allowed_q:.2f}",
            "total_fmv": f"{total_fmv_q:.2f}",
            "total_overcharge_vs_fmv": f"{auditor.quantize_cents(total_billed_q - total_fmv_q):.2f}",
            "claim_variance_pct": f"{claim_variance_pct:.2f}",
            "claim_tier": claim_tier,
        },
        "line_audits": audited_lines,
        "issues": existing_issues,
    }
    validate_appeal_bundle_payload(payload)
    return payload


def export_appeal_bundle(
    output_path: Path,
    claim_path: Path,
    pfs_csv_path: Path,
    ncci_path: Path,
    existing_bundle_path: Optional[Path] = None,
    modifier: Decimal | int | float | str = Decimal("1.0000"),
) -> Path:
    """Build, validate, and atomically write appeal_bundle.json to output_path."""
    payload = build_appeal_bundle_payload(
        claim_path=claim_path,
        pfs_csv_path=pfs_csv_path,
        ncci_path=ncci_path,
        existing_bundle_path=existing_bundle_path,
        modifier=modifier,
    )
    return atomic_write_json(output_path, payload, mode=0o600)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="appeal_bundle_exporter",
        description="Export audited claim appeal_bundle.json from claim, PFS, and NCCI fixtures",
    )
    parser.add_argument("--claim", required=True, help="Path to claim JSON fixture")
    parser.add_argument("--pfs", required=True, help="Path to PFS benchmark CSV")
    parser.add_argument("--ncci", required=True, help="Path to NCCI rules TSV")
    parser.add_argument("--out", required=True, help="Destination path for appeal_bundle.json")
    parser.add_argument("--existing-bundle", default="", help="Optional existing appeal_bundle.json")
    parser.add_argument("--modifier", default="1.0000", help="FMV geographic/modifier multiplier")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    existing = Path(args.existing_bundle) if args.existing_bundle.strip() else None
    written = export_appeal_bundle(
        output_path=Path(args.out),
        claim_path=Path(args.claim),
        pfs_csv_path=Path(args.pfs),
        ncci_path=Path(args.ncci),
        existing_bundle_path=existing,
        modifier=args.modifier,
    )
    print(f"Exported appeal bundle to {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
