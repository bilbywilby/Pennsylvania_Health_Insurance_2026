"""EOB reconciler comparing billed charges, EOB allowed/cost-share, and CPT benchmarks."""

from __future__ import annotations
import os
import tempfile

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def classify_variance_pct(pct: float) -> str:
    """Classify percentage variance using forensic_standards (15% and 40% cutoffs)."""
    if pct < 15.0:
        return "pass"
    if pct <= 40.0:
        return "potential_audit"
    return "critical"


def _compute_pct(amount: float, baseline: float) -> float | None:
    if baseline <= 0.0:
        return None
    return round(((amount - baseline) / baseline) * 100.0, 2)


def _severity_rank(flag: str) -> int:
    return {"pass": 0, "potential_audit": 1, "critical": 2}.get(flag, 1)


@dataclass
class EOBLineItem:
    """Normalized claim + EOB line item for forensic reconciliation."""

    line_id: str
    cpt_code: str
    billed_amount: float
    eob_allowed_amount: float
    plan_paid_amount: float
    patient_cost_share: float
    is_out_of_network: bool = False
    is_emergency: bool = False
    nsa_protected_override: bool | None = None
    context: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any], index: int = 0) -> EOBLineItem:
        return cls(
            line_id=str(raw.get("line_id") or f"line_{index + 1}"),
            cpt_code=str(raw.get("cpt_code", "")).strip(),
            billed_amount=float(raw.get("billed_amount", 0.0)),
            eob_allowed_amount=float(raw.get("eob_allowed_amount", 0.0)),
            plan_paid_amount=float(raw.get("plan_paid_amount", 0.0)),
            patient_cost_share=float(raw.get("patient_cost_share", 0.0)),
            is_out_of_network=bool(raw.get("is_out_of_network", False)),
            is_emergency=bool(raw.get("is_emergency", False)),
            nsa_protected_override=(
                bool(raw["nsa_protected"])
                if "nsa_protected" in raw and raw["nsa_protected"] is not None
                else None
            ),
            context=str(raw.get("context", "")),
        )


@dataclass
class EOBReconciler:
    """Reconciles EOB allowed and patient cost-share amounts against billed charges and CPT DB."""

    db_path: Path | None = None
    state_key: str = "eob_reconciliation"
    lines_key: str = "eob_lines"
    tolerance_usd: float = 0.02
    fallback_benchmarks: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _load_benchmarks(self, codes: set[str]) -> dict[str, dict[str, Any]]:
        benchmarks: dict[str, dict[str, Any]] = {
            k.strip(): dict(v) for k, v in self.fallback_benchmarks.items()
        }
        if not codes or self.db_path is None or not self.db_path.is_file():
            return benchmarks

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            placeholders = ",".join("?" for _ in sorted(codes))
            query = (
                "SELECT cpt_code, description, category, median_charge, p75_charge, "
                "p90_charge, nsa_protected, source, as_of "
                f"FROM cpt_benchmarks WHERE cpt_code IN ({placeholders})"
            )
            for row in conn.execute(query, sorted(codes)).fetchall():
                benchmarks[str(row["cpt_code"])] = {
                    "description": row["description"],
                    "category": row["category"],
                    "median_charge": float(row["median_charge"]),
                    "p75_charge": float(row["p75_charge"]) if row["p75_charge"] is not None else None,
                    "p90_charge": float(row["p90_charge"]) if row["p90_charge"] is not None else None,
                    "nsa_protected": bool(row["nsa_protected"]),
                    "source": row["source"],
                    "as_of": row["as_of"],
                }
        except sqlite3.Error:
            return benchmarks
        finally:
            conn.close()

        return benchmarks

    def reconcile_line(
        self,
        line: EOBLineItem,
        benchmark: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        reason_codes: list[str] = []
        flags: list[str] = []

        median = float(benchmark["median_charge"]) if benchmark and benchmark.get("median_charge") is not None else None
        nsa_protected = (
            line.nsa_protected_override
            if line.nsa_protected_override is not None
            else bool(benchmark.get("nsa_protected", False)) if benchmark else False
        )

        billed_vs_median_pct = _compute_pct(line.billed_amount, median) if median is not None else None
        allowed_vs_median_pct = (
            _compute_pct(line.eob_allowed_amount, median) if median is not None else None
        )
        billed_to_allowed_delta = round(line.billed_amount - line.eob_allowed_amount, 2)
        covered_sum = round(line.plan_paid_amount + line.patient_cost_share, 2)
        unaccounted_balance = round(line.eob_allowed_amount - covered_sum, 2)
        cost_share_over_allowed = round(line.patient_cost_share - line.eob_allowed_amount, 2)

        if benchmark is None or median is None:
            reason_codes.append("MISSING_BENCHMARK")
            flags.append("potential_audit")
        else:
            if billed_vs_median_pct is not None:
                b_flag = classify_variance_pct(billed_vs_median_pct)
                flags.append(b_flag)
                if b_flag != "pass":
                    reason_codes.append("HIGH_BILLED_VARIANCE")

            if allowed_vs_median_pct is not None:
                a_flag = classify_variance_pct(allowed_vs_median_pct)
                flags.append(a_flag)
                if a_flag != "pass":
                    reason_codes.append("HIGH_ALLOWED_VARIANCE")

        if cost_share_over_allowed > self.tolerance_usd:
            reason_codes.append("COST_SHARE_EXCEEDS_ALLOWED")
            flags.append("critical")

        if abs(unaccounted_balance) > self.tolerance_usd:
            reason_codes.append("ALLOWED_PAYMENT_MISMATCH")
            flags.append("potential_audit")

        if (line.is_out_of_network or line.is_emergency or nsa_protected) and (
            billed_to_allowed_delta > self.tolerance_usd or cost_share_over_allowed > self.tolerance_usd
        ):
            reason_codes.append("NSA_BALANCE_BILL_RISK")
            flags.append("critical")

        overall_flag = max(flags, key=_severity_rank) if flags else "pass"

        return {
            "line_id": line.line_id,
            "cpt_code": line.cpt_code,
            "flag": overall_flag,
            "reason_codes": sorted(set(reason_codes)),
            "billed_amount": round(line.billed_amount, 2),
            "eob_allowed_amount": round(line.eob_allowed_amount, 2),
            "plan_paid_amount": round(line.plan_paid_amount, 2),
            "patient_cost_share": round(line.patient_cost_share, 2),
            "benchmark_median": median,
            "benchmark_source": benchmark.get("source") if benchmark else None,
            "nsa_protected": nsa_protected,
            "billed_vs_median_pct": billed_vs_median_pct,
            "allowed_vs_median_pct": allowed_vs_median_pct,
            "billed_to_allowed_delta": billed_to_allowed_delta,
            "cost_share_over_allowed": cost_share_over_allowed,
            "unaccounted_balance": unaccounted_balance,
            "context": line.context,
        }

    def reconcile_lines(self, raw_lines: list[dict[str, Any] | EOBLineItem]) -> dict[str, Any]:
        parsed = [
            item if isinstance(item, EOBLineItem) else EOBLineItem.from_dict(item, idx)
            for idx, item in enumerate(raw_lines)
        ]
        codes = {item.cpt_code for item in parsed if item.cpt_code}
        benchmarks = self._load_benchmarks(codes)

        results = [
            self.reconcile_line(item, benchmarks.get(item.cpt_code))
            for item in parsed
        ]

        counts = {"pass": 0, "potential_audit": 0, "critical": 0}
        for entry in results:
            flag = str(entry["flag"])
            counts[flag] = counts.get(flag, 0) + 1

        total_billed = round(sum(r["billed_amount"] for r in results), 2)
        total_allowed = round(sum(r["eob_allowed_amount"] for r in results), 2)
        total_cost_share = round(sum(r["patient_cost_share"] for r in results), 2)
        total_billed_to_allowed_delta = round(sum(r["billed_to_allowed_delta"] for r in results), 2)
        discrepancy_count = sum(1 for r in results if r["reason_codes"])

        return {
            "ok": counts["critical"] == 0,
            "line_count": len(results),
            "discrepancy_count": discrepancy_count,
            "counts": counts,
            "totals": {
                "billed_amount": total_billed,
                "eob_allowed_amount": total_allowed,
                "patient_cost_share": total_cost_share,
                "billed_to_allowed_delta": total_billed_to_allowed_delta,
            },
            "lines": results,
        }

    def process(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = dict(state)
        raw_lines = next_state.get(self.lines_key, [])
        if not isinstance(raw_lines, list):
            raw_lines = []

        summary = self.reconcile_lines(raw_lines)
        next_state[self.state_key] = summary

        warnings = list(next_state.get("warnings", []))
        for line_res in summary["lines"]:
            if line_res["flag"] != "pass":
                reasons = ",".join(line_res["reason_codes"]) or "VARIANCE"
                warnings.append(
                    f"{self.state_key}:{line_res['line_id']}:{line_res['cpt_code']}:{line_res['flag']}:{reasons}"
                )
        next_state["warnings"] = warnings
        return next_state

# --- KEYSTONE_EOB_CLI_FORMATTER ---


import argparse as _argparse
import json as _json
import sys as _sys
from decimal import Decimal, ROUND_HALF_UP


def money(amount: str | int | float | Decimal) -> Decimal:
    """Quantize a monetary amount to cents with ROUND_HALF_UP.

    Accepts str, int, float, or Decimal and returns a Decimal quantized to 0.01.
    Ties round half away from zero: money("1.005") -> Decimal("1.01"),
    money("-1.005") -> Decimal("-1.01"). Raises decimal.InvalidOperation
    for unparseable input.
    """
    return Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def format_eob_report_json(report: dict[str, Any], indent: int | None = 2) -> str:
    """Serialize an EOB reconciliation report deterministically as JSON."""
    return _json.dumps(
        report,
        sort_keys=True,
        indent=indent,
        separators=(",", ": ") if indent is not None else (",", ":"),
        ensure_ascii=False,
    ) + chr(10)


def format_eob_report_jsonl(report: dict[str, Any], include_summary: bool = True) -> str:
    """Serialize an EOB reconciliation report deterministically as JSONL records."""
    records: list[str] = []
    if include_summary:
        summary_record = {
            "record_type": "summary",
            "ok": report.get("ok"),
            "line_count": report.get("line_count"),
            "discrepancy_count": report.get("discrepancy_count"),
            "counts": report.get("counts", {}),
            "totals": report.get("totals", {}),
        }
        records.append(
            _json.dumps(summary_record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        )

    for line_entry in report.get("lines", []):
        row = {"record_type": "line", **line_entry}
        records.append(
            _json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        )

    return (chr(10).join(records) + chr(10)) if records else ""


def _load_eob_input_lines(input_path: Path) -> list[dict[str, Any]]:
    raw_text = input_path.read_text(encoding="utf-8").strip()
    if not raw_text:
        return []
    if input_path.suffix.lower() == ".jsonl":
        items: list[dict[str, Any]] = []
        for idx, raw_line in enumerate(raw_text.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            parsed = _json.loads(stripped)
            if not isinstance(parsed, dict):
                raise ValueError(f"JSONL line {idx} must be a JSON object")
            items.append(parsed)
        return items

    payload = _json.loads(raw_text)
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        if isinstance(payload.get("eob_lines"), list):
            return [item for item in payload["eob_lines"] if isinstance(item, dict)]
        if isinstance(payload.get("lines"), list):
            return [item for item in payload["lines"] if isinstance(item, dict)]
    raise ValueError("Input JSON must be a list of line items or an object containing eob_lines")


def main(argv: list[str] | None = None) -> int:
    parser = _argparse.ArgumentParser(
        prog="eob_reconciler",
        description="Reconcile EOB lines against billed charges and CPT benchmarks.",
    )
    parser.add_argument("--input", required=True, help="Path to input .json or .jsonl EOB lines")
    parser.add_argument("--db", default=None, help="Optional path to cpt_benchmarks.db SQLite file")
    parser.add_argument(
        "--format",
        choices=("json", "jsonl"),
        default="json",
        help="Deterministic output format (default: json)",
    )
    parser.add_argument(
        "--no-summary",
        action="store_true",
        help="Omit the summary header record when emitting JSONL",
    )
    parser.add_argument(
        "--fail-on-critical",
        action="store_true",
        help="Return exit code 4 when any line is flagged critical",
    )
    parser.add_argument("--out", default=None, help="Optional output file path (writes atomically)")
    args = parser.parse_args(argv)

    input_path = Path(args.input)
    if not input_path.is_file():
        _sys.stderr.write(f"ERROR: input file not found: {input_path}" + chr(10))
        return 2

    try:
        raw_lines = _load_eob_input_lines(input_path)
    except (OSError, ValueError, _json.JSONDecodeError) as exc:
        _sys.stderr.write(f"ERROR: failed to load input lines: {exc}" + chr(10))
        return 2

    db_path = Path(args.db) if args.db else None
    reconciler = EOBReconciler(db_path=db_path)
    report = reconciler.reconcile_lines(raw_lines)

    if args.format == "jsonl":
        rendered = format_eob_report_jsonl(report, include_summary=not args.no_summary)
    else:
        rendered = format_eob_report_json(report, indent=2)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_out = tempfile.mkstemp(prefix=".tmp_eob_out_", dir=str(out_path.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(rendered.encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_out, 0o600)
            os.replace(tmp_out, out_path)
        except Exception:
            Path(tmp_out).unlink(missing_ok=True)
            raise
    else:
        _sys.stdout.write(rendered)

    if args.fail_on_critical and not report["ok"]:
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
