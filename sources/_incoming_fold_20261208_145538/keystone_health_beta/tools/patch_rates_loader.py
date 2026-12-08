#!/usr/bin/env python3
"""Load .json or .csv rate tables for `keystone-beta audit`."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

STRING_COLUMNS = frozenset({"cpt_code", "modifier", "ncci_parent"})


def _coerce_csv_value(key: str, val: str | None) -> Any:
    if val is None:
        return None
    s = val.strip()
    if s == "" or s.lower() == "null":
        return None
    if key in STRING_COLUMNS:
        return s
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return s


def load_rates_file(rates_path: Path) -> Any:
    """Load rates from a .json or .csv file."""
    path = Path(rates_path)
    if not path.exists():
        raise FileNotFoundError(f"Rates file not found: {path}")

    suffix = path.suffix.lower()
    raw_text = path.read_text(encoding="utf-8")

    if suffix == ".json":
        return json.loads(raw_text)

    if suffix == ".csv":
        reader = csv.DictReader(raw_text.splitlines())
        if reader.fieldnames is None:
            raise ValueError(f"CSV rates file missing header row: {path}")
        rows: list[dict[str, Any]] = []
        for row in reader:
            if not any((v or "").strip() for v in row.values()):
                continue
            cleaned = {
                k.strip(): _coerce_csv_value(k.strip(), v)
                for k, v in row.items()
                if k is not None
            }
            rows.append(cleaned)
        return rows

    raise ValueError(f"Unsupported --rates file extension: {suffix}")
