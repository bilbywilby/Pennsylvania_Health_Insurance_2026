"""Batch JSON and CSV claim ingestion for Keystone Health Forensic Navigator beta."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _parse_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if not value:
        return []
    raw = str(value).strip()
    if raw.startswith("["):
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    sep = "|" if "|" in raw else ";"
    return [part.strip() for part in raw.split(sep) if part.strip()]


def _normalize_claim(row: dict[str, Any]) -> dict[str, Any]:
    claim: dict[str, Any] = dict(row)
    if "modifier_factor" in claim and claim["modifier_factor"] not in (None, ""):
        claim["modifier_factor"] = float(claim["modifier_factor"])
    else:
        claim["modifier_factor"] = 1.0

    claim["billed_amount"] = float(claim["billed_amount"])
    claim["secondary_cpt_codes"] = _parse_list(claim.get("secondary_cpt_codes"))
    claim["modifiers"] = _parse_list(claim.get("modifiers"))
    claim["is_emergency"] = _parse_bool(claim.get("is_emergency"))
    claim["out_of_network"] = _parse_bool(claim.get("out_of_network"))
    claim["balance_billed"] = _parse_bool(claim.get("balance_billed"))
    claim["nonprofit_hospital"] = _parse_bool(claim.get("nonprofit_hospital"))

    for date_key in ("due_date", "first_statement_date"):
        val = claim.get(date_key)
        if val is None or str(val).strip() == "":
            claim[date_key] = None
        else:
            claim[date_key] = str(val).strip()

    return claim


def load_claims_batch(source_path: Path) -> list[dict[str, Any]]:
    """Load claim records from a JSON array/object or CSV file and normalize types."""
    if not source_path.exists():
        raise FileNotFoundError(f"Claims batch file not found: {source_path}")

    suffix = source_path.suffix.lower()
    if suffix == ".json":
        payload = json.loads(source_path.read_text(encoding="utf-8"))
        rows = payload.get("claims", payload) if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise ValueError("JSON claims input must be a list or an object with a 'claims' list")
        return [_normalize_claim(item) for item in rows]

    if suffix == ".csv":
        with source_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            return [_normalize_claim(dict(row)) for row in reader if any((v or "").strip() for v in row.values())]

    raise ValueError(f"Unsupported batch claims file format: {source_path.suffix}")
