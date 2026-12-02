from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional, Sequence


QUANT_CENTS = Decimal("0.01")
SRC_DIR = Path(__file__).resolve().parent
AUDITOR_PATH = SRC_DIR / "forensic_pricing_auditor.py"


def load_auditor(module_name: str = "forensic_pricing_auditor"):
    """Load forensic_pricing_auditor and register it in sys.modules."""
    spec = importlib.util.spec_from_file_location(module_name, AUDITOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load auditor from {AUDITOR_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _atomic_write_json(target_path: Path, payload: dict[str, Any], mode: int = 0o600) -> Path:
    """Atomically write formatted JSON with 0600 permissions."""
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


def run_batch_audit(
    claims_dir: Path,
    pfs_csv_path: Path,
    ncci_path: Path,
    modifier: Decimal | int | float | str = Decimal("1.0000"),
    auditor_module: Any = None,
) -> dict[str, Any]:
    """Audit all *.json claim files in claims_dir and aggregate totals and tiers."""
    auditor = auditor_module if auditor_module is not None else load_auditor()
    pfs_table = auditor.load_pfs_csv(pfs_csv_path)
    ncci_rules = auditor.load_ncci_rules(ncci_path)

    claim_files = sorted(p for p in claims_dir.glob("*.json") if p.is_file())
    grand_billed = Decimal("0.00")
    grand_fmv = Decimal("0.00")
    tier_counts: dict[str, int] = {
        "Pass": 0,
        "Potential Audit": 0,
        "Critical Overcharge": 0,
    }
    records: list[dict[str, Any]] = []

    for cpath in claim_files:
        claim = auditor.load_claim_json(cpath)
        line_audits = auditor.audit_claim_payload(claim, pfs_table, ncci_rules, modifier=modifier)
        c_billed = auditor.quantize_cents(sum((a.billed_amount for a in line_audits), Decimal("0.00")))
        c_fmv = auditor.quantize_cents(sum((a.fmv_total for a in line_audits), Decimal("0.00")))
        c_var = (
            auditor.compute_variance_pct(c_billed, c_fmv)
            if c_fmv > Decimal("0.00")
            else Decimal("0.00")
        )
        c_tier = auditor.classify_variance_tier(c_var) if c_fmv > Decimal("0.00") else "Pass"
        tier_counts[c_tier] = tier_counts.get(c_tier, 0) + 1
        grand_billed += c_billed
        grand_fmv += c_fmv

        records.append({
            "file": cpath.name,
            "claim_id": str(claim.get("claim_id", "")),
            "line_count": len(line_audits),
            "billed_total": f"{c_billed.quantize(QUANT_CENTS):.2f}",
            "fmv_total": f"{c_fmv.quantize(QUANT_CENTS):.2f}",
            "overcharge_vs_fmv": f"{auditor.quantize_cents(c_billed - c_fmv):.2f}",
            "variance_pct": f"{c_var:.2f}",
            "tier": c_tier,
        })

    grand_billed_q = auditor.quantize_cents(grand_billed)
    grand_fmv_q = auditor.quantize_cents(grand_fmv)
    return {
        "claims_audited": len(records),
        "tier_counts": tier_counts,
        "totals": {
            "total_billed": f"{grand_billed_q:.2f}",
            "total_fmv": f"{grand_fmv_q:.2f}",
            "total_overcharge_vs_fmv": f"{auditor.quantize_cents(grand_billed_q - grand_fmv_q):.2f}",
        },
        "claims": records,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="batch_audit_claims",
        description="Batch-audit claim JSON fixtures against PFS and NCCI rules",
    )
    parser.add_argument("--claims-dir", required=True, help="Directory containing claim *.json files")
    parser.add_argument("--pfs", required=True, help="Path to PFS CSV")
    parser.add_argument("--ncci", required=True, help="Path to NCCI TSV")
    parser.add_argument("--out", required=True, help="Output summary JSON path")
    parser.add_argument("--modifier", default="1.0000", help="FMV modifier multiplier")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    summary = run_batch_audit(
        claims_dir=Path(args.claims_dir),
        pfs_csv_path=Path(args.pfs),
        ncci_path=Path(args.ncci),
        modifier=args.modifier,
    )
    _atomic_write_json(Path(args.out), summary, mode=0o600)
    print(f"Audited {summary['claims_audited']} claims -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
