from __future__ import annotations

import csv
import json
import os
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from src.audit_engine import AuditEngine
from src.schema import ClaimRecord, PIISanitizer, ProviderType


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "t", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "f", "no", "n", "off", ""}:
        return False
    raise ValueError(f"Invalid boolean value: {value!r}")


def _parse_float(value: Any, field_name: str) -> float:
    if value is None or str(value).strip() == "":
        raise ValueError(f"Missing numeric field: {field_name}")
    return float(value)


def _parse_provider_type(value: Any) -> ProviderType:
    if isinstance(value, ProviderType):
        return value
    if value is None:
        raise ValueError("Missing provider_type")
    key = str(value).strip().upper()
    if key in ProviderType.__members__:
        return ProviderType[key]
    for member in ProviderType:
        if member.value.upper() == key:
            return member
    raise ValueError(f"Unknown provider_type: {value!r}")


def _extract_raw_pii(row: dict[str, Any]) -> str:
    pii_obj = row.get("pii")
    if isinstance(pii_obj, dict):
        for candidate_key in ("ssn", "patient_id", "mrn", "tax_id", "id"):
            val = pii_obj.get(candidate_key)
            if val is not None and str(val).strip() != "":
                return str(val).strip()
    for flat_key in ("ssn", "patient_ssn", "patient_token", "patient_id", "mrn"):
        val = row.get(flat_key)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    raise ValueError("Missing PII identifier (expected pii.ssn or patient/SSN field)")


def normalize_claim_row(row: dict[str, Any], sanitizer: PIISanitizer) -> ClaimRecord:
    raw_pii = _extract_raw_pii(row)
    patient_token = sanitizer.sanitize(raw_pii)

    claim_id = str(row.get("claim_id") or "").strip()
    if not claim_id:
        raise ValueError("Missing claim_id")

    provider_id = str(row.get("provider_id") or "").strip()
    if not provider_id:
        raise ValueError(f"Missing provider_id for claim {claim_id}")

    dos_raw = row.get("date_of_service")
    if not dos_raw:
        raise ValueError(f"Missing date_of_service for claim {claim_id}")
    dos = dos_raw if isinstance(dos_raw, date) else date.fromisoformat(str(dos_raw).strip())

    billed_amount = _parse_float(row.get("billed_amount"), "billed_amount")
    paid_amount = _parse_float(row.get("paid_amount", 0.0), "paid_amount")

    return ClaimRecord(
        claim_id=claim_id,
        patient_token=patient_token,
        provider_id=provider_id,
        provider_type=_parse_provider_type(row.get("provider_type")),
        date_of_service=dos,
        billed_amount=billed_amount,
        paid_amount=paid_amount,
        is_emergency=_parse_bool(row.get("is_emergency"), default=False),
        is_out_of_network=_parse_bool(row.get("is_out_of_network"), default=False),
        has_financial_assistance_applied=_parse_bool(
            row.get("has_financial_assistance_applied"), default=False
        ),
    )


def load_json_claims(path: Path, sanitizer: PIISanitizer) -> list[ClaimRecord]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        rows = payload.get("claims")
        if not isinstance(rows, list):
            raise ValueError(f"JSON object in {path} must contain a 'claims' list")
    elif isinstance(payload, list):
        rows = payload
    else:
        raise ValueError(f"Unsupported JSON root in {path}: {type(payload).__name__}")

    records: list[ClaimRecord] = []
    for idx, item in enumerate(rows):
        if not isinstance(item, dict):
            raise ValueError(f"Claim entry at index {idx} in {path} is not an object")
        records.append(normalize_claim_row(item, sanitizer))
    return records


def load_csv_claims(path: Path, sanitizer: PIISanitizer) -> list[ClaimRecord]:
    records: list[ClaimRecord] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"CSV file {path} is missing a header row")
        for row in reader:
            if not any((v or "").strip() for v in row.values()):
                continue
            records.append(normalize_claim_row(row, sanitizer))
    return records


def load_claims_from_path(target: Path, sanitizer: PIISanitizer) -> list[ClaimRecord]:
    if not target.exists():
        raise FileNotFoundError(f"Intake path does not exist: {target}")

    if target.is_file():
        suffix = target.suffix.lower()
        if suffix == ".json":
            return load_json_claims(target, sanitizer)
        if suffix == ".csv":
            return load_csv_claims(target, sanitizer)
        raise ValueError(f"Unsupported claim file format: {target.name}")

    records: list[ClaimRecord] = []
    for entry in sorted(target.iterdir()):
        if not entry.is_file():
            continue
        suffix = entry.suffix.lower()
        if suffix == ".json":
            records.extend(load_json_claims(entry, sanitizer))
        elif suffix == ".csv":
            records.extend(load_csv_claims(entry, sanitizer))
    return records


@dataclass
class ProviderSummary:
    provider_id: str
    claim_count: int = 0
    flagged_claim_count: int = 0
    total_billed: float = 0.0
    total_paid: float = 0.0
    total_unpaid_balance: float = 0.0
    rule_counts: dict[str, int] = field(default_factory=dict)

    @property
    def violation_rate(self) -> float:
        if self.claim_count == 0:
            return 0.0
        return self.flagged_claim_count / self.claim_count


@dataclass
class RuleSummary:
    rule_id: str
    occurrence_count: int = 0
    affected_claim_count: int = 0
    providers: set[str] = field(default_factory=set)
    associated_unpaid_balance: float = 0.0


@dataclass
class AggregatedAuditReport:
    total_claims: int
    flagged_claims: int
    total_billed: float
    total_paid: float
    total_unpaid_balance: float
    by_provider: dict[str, ProviderSummary]
    by_rule: dict[str, RuleSummary]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_claims": self.total_claims,
            "flagged_claims": self.flagged_claims,
            "total_billed": round(self.total_billed, 2),
            "total_paid": round(self.total_paid, 2),
            "total_unpaid_balance": round(self.total_unpaid_balance, 2),
            "by_provider": {
                pid: {
                    "provider_id": p.provider_id,
                    "claim_count": p.claim_count,
                    "flagged_claim_count": p.flagged_claim_count,
                    "violation_rate": round(p.violation_rate, 4),
                    "total_billed": round(p.total_billed, 2),
                    "total_paid": round(p.total_paid, 2),
                    "total_unpaid_balance": round(p.total_unpaid_balance, 2),
                    "rule_counts": dict(sorted(p.rule_counts.items())),
                }
                for pid, p in sorted(self.by_provider.items())
            },
            "by_rule": {
                rid: {
                    "rule_id": r.rule_id,
                    "occurrence_count": r.occurrence_count,
                    "affected_claim_count": r.affected_claim_count,
                    "provider_count": len(r.providers),
                    "providers": sorted(r.providers),
                    "associated_unpaid_balance": round(r.associated_unpaid_balance, 2),
                }
                for rid, r in sorted(self.by_rule.items())
            },
        }


class ClaimIntakeAuditor:
    def __init__(self, sanitizer: PIISanitizer, engine: AuditEngine | None = None) -> None:
        self.sanitizer = sanitizer
        self.engine = engine or AuditEngine()

    def load_batch(self, target: str | Path) -> list[ClaimRecord]:
        return load_claims_from_path(Path(target), self.sanitizer)

    def aggregate(self, records: list[ClaimRecord]) -> AggregatedAuditReport:
        provider_map: dict[str, ProviderSummary] = {}
        rule_map: dict[str, RuleSummary] = {}
        provider_rule_tallies: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

        total_billed = 0.0
        total_paid = 0.0
        total_unpaid = 0.0
        flagged_claims = 0

        for record in records:
            unpaid = max(0.0, float(record.billed_amount) - float(record.paid_amount))
            billed = float(record.billed_amount)
            paid = float(record.paid_amount)

            total_billed += billed
            total_paid += paid
            total_unpaid += unpaid

            p_sum = provider_map.setdefault(
                record.provider_id, ProviderSummary(provider_id=record.provider_id)
            )
            p_sum.claim_count += 1
            p_sum.total_billed += billed
            p_sum.total_paid += paid
            p_sum.total_unpaid_balance += unpaid

            result = self.engine.audit_claim(record)
            unique_rules = {v.rule_id for v in result.violations}
            if unique_rules:
                flagged_claims += 1
                p_sum.flagged_claim_count += 1

            for v in result.violations:
                rid = v.rule_id
                provider_rule_tallies[record.provider_id][rid] += 1
                r_sum = rule_map.setdefault(rid, RuleSummary(rule_id=rid))
                r_sum.occurrence_count += 1
                r_sum.providers.add(record.provider_id)

            for rid in unique_rules:
                r_sum = rule_map[rid]
                r_sum.affected_claim_count += 1
                r_sum.associated_unpaid_balance += unpaid

        for pid, tallies in provider_rule_tallies.items():
            provider_map[pid].rule_counts = dict(sorted(tallies.items()))

        return AggregatedAuditReport(
            total_claims=len(records),
            flagged_claims=flagged_claims,
            total_billed=total_billed,
            total_paid=total_paid,
            total_unpaid_balance=total_unpaid,
            by_provider=provider_map,
            by_rule=rule_map,
        )

    def audit_path(self, target: str | Path) -> tuple[list[ClaimRecord], AggregatedAuditReport]:
        records = self.load_batch(target)
        report = self.aggregate(records)
        return records, report


def write_report_atomic(report: AggregatedAuditReport, output_path: str | Path) -> Path:
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".intake_report_", suffix=".json", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report.to_dict(), handle, indent=2)
            handle.write("\n")
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, dest)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return dest
