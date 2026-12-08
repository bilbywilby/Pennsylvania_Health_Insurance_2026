"""Batch claim ingestion across JSON, JSONL, CSV, TSV, TXT, and XML for Keystone Health Forensic Navigator beta."""

from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

MAX_CLAIMS_BYTES = 50 * 1024 * 1024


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


def _coerce_scalar(val: str | None) -> Any:
    if val is None:
        return None
    s = val.strip()
    if s == "" or s.lower() == "null":
        return None
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return s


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


def _parse_json_claims(raw_text: str, source_path: Path) -> list[dict[str, Any]]:
    payload = json.loads(raw_text)
    rows = payload.get("claims", payload) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError(
            f"JSON claims input in {source_path} must be a list or an object with a 'claims' list"
        )
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(rows, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"JSON claims item {idx} in {source_path} must be a JSON object")
        normalized.append(_normalize_claim(item))
    return normalized


def _parse_jsonl_claims(raw_text: str, source_path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid JSONL claims line {line_no} in {source_path}: {exc}"
            ) from exc
        if not isinstance(item, dict):
            raise ValueError(
                f"JSONL claims line {line_no} in {source_path} must be a JSON object"
            )
        records.append(_normalize_claim(item))
    return records


def _detect_delimiter(raw_text: str, suffix: str) -> str:
    if suffix == ".tsv":
        return "\t"
    if suffix == ".csv":
        return ","
    sample = "\n".join(raw_text.splitlines()[:10])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        return dialect.delimiter
    except csv.Error:
        return "\t" if "\t" in sample else ","


def _parse_delimited_claims(
    raw_text: str, source_path: Path, delimiter: str
) -> list[dict[str, Any]]:
    reader = csv.DictReader(raw_text.splitlines(), delimiter=delimiter)
    if reader.fieldnames is None:
        raise ValueError(f"Delimited claims file missing header row: {source_path}")
    records: list[dict[str, Any]] = []
    for row in reader:
        if not any((v or "").strip() for v in row.values()):
            continue
        cleaned = {
            k.strip(): _coerce_scalar(v)
            for k, v in row.items()
            if k is not None and k.strip()
        }
        records.append(_normalize_claim(cleaned))
    return records


def _parse_xml_claims(raw_text: str, source_path: Path) -> list[dict[str, Any]]:
    root = ET.fromstring(raw_text)
    candidates = [
        elem
        for elem in root.iter()
        if elem is not root
        and elem.tag.lower().rstrip("s") in {"claim", "record", "row", "item"}
    ]
    if not candidates:
        candidates = [child for child in root if len(child) > 0 or child.attrib]

    records: list[dict[str, Any]] = []
    for idx, elem in enumerate(candidates, start=1):
        item: dict[str, Any] = {k: _coerce_scalar(v) for k, v in elem.attrib.items()}
        for child in elem:
            key = child.tag.strip()
            if not key:
                continue
            item[key] = _coerce_scalar(child.text)
        if not item:
            raise ValueError(f"XML claim entry {idx} in {source_path} contains no fields")
        records.append(_normalize_claim(item))

    if not records:
        raise ValueError(f"No claim entries found in XML file: {source_path}")
    return records


def _parse_yaml_claims(raw_text: str, source_path: Path) -> list[dict[str, Any]]:
    try:
        import yaml  # type: ignore[import-not-found]
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"YAML claims file {source_path} requires PyYAML to be installed"
        ) from exc

    payload = yaml.safe_load(raw_text)
    rows = payload.get("claims", payload) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError(
            f"YAML claims input in {source_path} must be a list or an object with a 'claims' list"
        )
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(rows, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"YAML claims item {idx} in {source_path} must be a mapping")
        normalized.append(_normalize_claim(item))
    return normalized


def _infer_and_parse_claims(raw_text: str, source_path: Path) -> list[dict[str, Any]]:
    stripped = raw_text.lstrip()
    if not stripped:
        raise ValueError(f"Claims batch file is empty: {source_path}")

    if stripped.startswith("<"):
        return _parse_xml_claims(raw_text, source_path)

    if stripped.startswith(("{", "[")):
        try:
            return _parse_json_claims(raw_text, source_path)
        except (json.JSONDecodeError, ValueError):
            return _parse_jsonl_claims(raw_text, source_path)

    delimiter = _detect_delimiter(raw_text, "")
    return _parse_delimited_claims(raw_text, source_path, delimiter)


def load_claims_batch(source_path: Path) -> list[dict[str, Any]]:
    """Load claim records from JSON, JSONL/NDJSON, CSV/TSV/TXT, XML, or YAML and normalize types."""
    path = Path(source_path)
    if not path.exists():
        raise FileNotFoundError(f"Claims batch file not found: {path}")
    if not path.is_file():
        raise ValueError(f"Claims batch path is not a regular file: {path}")

    size = path.stat().st_size
    if size > MAX_CLAIMS_BYTES:
        raise ValueError(
            f"Claims batch file exceeds maximum allowed size ({size} > {MAX_CLAIMS_BYTES} bytes): {path}"
        )

    raw_bytes = path.read_bytes()
    if b"\x00" in raw_bytes[:4096]:
        raise ValueError(f"Binary or null-byte content is not supported for claims batch: {path}")

    raw_text = raw_bytes.decode("utf-8")
    suffix = path.suffix.lower()

    if suffix == ".json":
        return _parse_json_claims(raw_text, path)

    if suffix in {".jsonl", ".ndjson"}:
        return _parse_jsonl_claims(raw_text, path)

    if suffix in {".csv", ".tsv", ".txt"}:
        delimiter = _detect_delimiter(raw_text, suffix)
        return _parse_delimited_claims(raw_text, path, delimiter)

    if suffix == ".xml":
        return _parse_xml_claims(raw_text, path)

    if suffix in {".yaml", ".yml"}:
        return _parse_yaml_claims(raw_text, path)

    return _infer_and_parse_claims(raw_text, path)
