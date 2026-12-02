from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable, Optional, Sequence


QUANT_CENTS = Decimal("0.01")
QUANT_PCT = Decimal("0.01")
THRESHOLD_POTENTIAL_PCT = Decimal("15.00")
THRESHOLD_CRITICAL_PCT = Decimal("40.00")
MODIFIER_INDICATOR_LABELS = {
    "0": "Not allowed (bundled code cannot be unbundled with a modifier)",
    "1": "Allowed with appropriate modifier and clinical documentation",
    "9": "Not applicable to this pairing",
}


@dataclass(frozen=True)
class PfsBenchmarkRow:
    """Physician fee schedule benchmark row keyed by HCPCS code."""

    hcpcs: str
    service_name: str
    non_facility_rate: Decimal
    facility_rate: Decimal
    work_rvu: Decimal
    pe_non_fac_rvu: Decimal
    pe_fac_rvu: Decimal
    mp_rvu: Decimal


@dataclass(frozen=True)
class NcciPairingRule:
    """Procedure-to-procedure bundling pairing from NCCI data."""

    column_1: str
    column_2: str
    effective_date: str
    deletion_date: str
    modifier_indicator: str
    plain_note: str


@dataclass(frozen=True)
class ClaimLineAudit:
    """Audit result for a single billed claim line."""

    line_id: int
    hcpcs: str
    units: int
    billed_amount: Decimal
    allowed_amount: Decimal
    benchmark_rate: Decimal
    fmv_total: Decimal
    variance_pct: Decimal
    tier: str
    bundling_flags: tuple[str, ...]
    modifier_indicator: str = ""
    allowed_variance_pct: Optional[Decimal] = None


def to_decimal_amount(raw: Decimal | int | float | str, field_name: str = "amount") -> Decimal:
    """Convert numeric values to finite Decimal instances without floating-point drift."""
    if isinstance(raw, Decimal):
        val = raw
    elif isinstance(raw, bool):
        raise ValueError(f"{field_name} cannot be a boolean")
    elif isinstance(raw, int):
        val = Decimal(raw)
    elif isinstance(raw, float):
        if not raw == raw or raw in (float("inf"), float("-inf")):
            raise ValueError(f"{field_name} must be finite")
        val = Decimal(str(raw))
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            raise ValueError(f"{field_name} cannot be empty")
        try:
            val = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal value for {field_name}: {raw!r}") from exc
    else:
        raise ValueError(f"Unsupported type for {field_name}: {type(raw).__name__}")

    if not val.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return val


def quantize_cents(amount: Decimal) -> Decimal:
    """Round monetary values to two decimal places using ROUND_HALF_UP."""
    return amount.quantize(QUANT_CENTS, rounding=ROUND_HALF_UP)


def classify_modifier_indicator(indicator: str) -> str:
    """Map an NCCI modifier indicator ('0', '1', '9') to a plain audit description."""
    code = (indicator or "").strip()
    if code in MODIFIER_INDICATOR_LABELS:
        return MODIFIER_INDICATOR_LABELS[code]
    return f"Unknown or custom modifier indicator ({code or 'unset'})"


def calculate_fmv(
    base_rate: Decimal | int | float | str,
    modifier: Decimal | int | float | str = Decimal("1.0000"),
    units: int = 1,
) -> Decimal:
    """Compute Fair Market Value as FMV = Base * Modifier * units."""
    base = to_decimal_amount(base_rate, "base_rate")
    mod = to_decimal_amount(modifier, "modifier")
    if base < Decimal("0.00"):
        raise ValueError("base_rate cannot be negative")
    if mod <= Decimal("0.00"):
        raise ValueError("modifier must be positive")
    if units < 1:
        raise ValueError("units must be at least 1")
    return quantize_cents(base * mod * Decimal(units))


def classify_variance_tier(variance_pct: Decimal) -> str:
    """Classify percentage variance into Pass, Potential Audit, or Critical Overcharge."""
    if variance_pct < THRESHOLD_POTENTIAL_PCT:
        return "Pass"
    if variance_pct <= THRESHOLD_CRITICAL_PCT:
        return "Potential Audit"
    return "Critical Overcharge"


def compute_variance_pct(actual_amount: Decimal, benchmark_amount: Decimal) -> Decimal:
    """Compute signed percentage variance relative to benchmark_amount."""
    actual = to_decimal_amount(actual_amount, "actual_amount")
    bench = to_decimal_amount(benchmark_amount, "benchmark_amount")
    if bench <= Decimal("0.00"):
        raise ValueError("benchmark_amount must be positive")
    pct = ((actual - bench) / bench) * Decimal("100.00")
    return pct.quantize(QUANT_PCT, rounding=ROUND_HALF_UP)


def load_pfs_csv(csv_path: Path) -> dict[str, PfsBenchmarkRow]:
    """Load HCPCS fee schedule rows from sample_pfs.csv."""
    rows: dict[str, PfsBenchmarkRow] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for record in reader:
            code = (record.get("hcpcs") or "").strip()
            if not code:
                continue
            rows[code] = PfsBenchmarkRow(
                hcpcs=code,
                service_name=(record.get("service_name") or "").strip(),
                non_facility_rate=to_decimal_amount(record.get("non_facility_rate", "0.00"), "non_facility_rate"),
                facility_rate=to_decimal_amount(record.get("facility_rate", "0.00"), "facility_rate"),
                work_rvu=to_decimal_amount(record.get("work_rvu", "0.00"), "work_rvu"),
                pe_non_fac_rvu=to_decimal_amount(record.get("pe_non_fac_rvu", "0.00"), "pe_non_fac_rvu"),
                pe_fac_rvu=to_decimal_amount(record.get("pe_fac_rvu", "0.00"), "pe_fac_rvu"),
                mp_rvu=to_decimal_amount(record.get("mp_rvu", "0.00"), "mp_rvu"),
            )
    return rows


def load_ncci_rules(ncci_path: Path) -> list[NcciPairingRule]:
    """Load NCCI procedure-to-procedure rules from tab-delimited fixture."""
    rules: list[NcciPairingRule] = []
    with ncci_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        for record in reader:
            c1 = (record.get("Column_1") or "").strip()
            c2 = (record.get("Column_2") or "").strip()
            if not c1 or not c2:
                continue
            rules.append(
                NcciPairingRule(
                    column_1=c1,
                    column_2=c2,
                    effective_date=(record.get("Effective_Date") or "").strip(),
                    deletion_date=(record.get("Deletion_Date") or "").strip(),
                    modifier_indicator=(record.get("Modifier_Indicator") or "").strip(),
                    plain_note=(record.get("Plain_Note") or "").strip(),
                )
            )
    return rules


def find_active_bundling_flags(
    hcpcs_codes: Sequence[str],
    rules: Iterable[NcciPairingRule],
) -> tuple[str, ...]:
    """Return NCCI pairing warnings when two billed HCPCS codes appear on the same claim."""
    code_set = {code.strip() for code in hcpcs_codes if code and code.strip()}
    flags: list[str] = []
    for rule in rules:
        if rule.deletion_date:
            continue
        if rule.column_1 in code_set and rule.column_2 in code_set:
            mod_desc = classify_modifier_indicator(rule.modifier_indicator)
            note_part = f" {rule.plain_note}" if rule.plain_note else ""
            flags.append(
                f"{rule.column_1}+{rule.column_2} (mod={rule.modifier_indicator}: {mod_desc}):{note_part}".rstrip()
            )
    return tuple(flags)


def audit_claim_payload(
    claim: dict[str, object],
    pfs_table: dict[str, PfsBenchmarkRow],
    ncci_rules: Sequence[NcciPairingRule],
    modifier: Decimal | int | float | str = Decimal("1.0000"),
) -> list[ClaimLineAudit]:
    """Audit claim lines against PFS rates, variance tiers, and NCCI pairings."""
    is_facility = bool(claim.get("is_facility", False))
    raw_lines = claim.get("lines")
    if not isinstance(raw_lines, list):
        raise ValueError("Claim payload must include a 'lines' list")

    billed_codes = [
        str(item.get("hcpcs", "")).strip()
        for item in raw_lines
        if isinstance(item, dict)
    ]
    active_rules = [
        r for r in ncci_rules
        if not r.deletion_date and r.column_1 in set(billed_codes) and r.column_2 in set(billed_codes)
    ]
    bundling_flags = find_active_bundling_flags(billed_codes, active_rules)

    results: list[ClaimLineAudit] = []
    for item in raw_lines:
        if not isinstance(item, dict):
            raise ValueError("Each claim line must be a mapping")
        line_id = int(to_decimal_amount(item.get("line_id", 0), "line_id"))
        hcpcs = str(item.get("hcpcs", "")).strip()
        units = int(to_decimal_amount(item.get("units", 1), "units"))
        billed_amt = quantize_cents(to_decimal_amount(item.get("billed_amount", "0.00"), "billed_amount"))
        allowed_amt = quantize_cents(to_decimal_amount(item.get("allowed_amount", "0.00"), "allowed_amount"))

        pfs_row = pfs_table.get(hcpcs)
        if pfs_row is not None:
            bench_rate = pfs_row.facility_rate if is_facility else pfs_row.non_facility_rate
        else:
            bench_rate = allowed_amt if allowed_amt > Decimal("0.00") else billed_amt

        fmv_total = calculate_fmv(bench_rate, modifier=modifier, units=units)
        variance_pct = compute_variance_pct(billed_amt, fmv_total)
        tier = classify_variance_tier(variance_pct)
        allowed_var_pct = (
            compute_variance_pct(allowed_amt, fmv_total)
            if fmv_total > Decimal("0.00")
            else None
        )

        matched_rules = [
            r for r in active_rules
            if hcpcs and hcpcs in (r.column_1, r.column_2)
        ]
        line_flags = tuple(
            flag for flag in bundling_flags
            if hcpcs and hcpcs in flag.split(" (mod=", 1)[0].split("+")
        )
        line_mod_indicator = matched_rules[0].modifier_indicator if matched_rules else ""

        results.append(
            ClaimLineAudit(
                line_id=line_id,
                hcpcs=hcpcs,
                units=units,
                billed_amount=billed_amt,
                allowed_amount=allowed_amt,
                benchmark_rate=bench_rate,
                fmv_total=fmv_total,
                variance_pct=variance_pct,
                tier=tier,
                bundling_flags=line_flags,
                modifier_indicator=line_mod_indicator,
                allowed_variance_pct=allowed_var_pct,
            )
        )
    return results


def load_claim_json(claim_path: Path) -> dict[str, object]:
    """Load and validate a JSON claim fixture."""
    payload = json.loads(claim_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Claim JSON root must be an object")
    return payload
