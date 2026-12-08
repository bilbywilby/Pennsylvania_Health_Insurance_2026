"""Tests for .json and .csv --rates loading."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from patch_rates_loader import load_rates_file  # noqa: E402


def test_load_rates_json(tmp_path: Path) -> None:
    p = tmp_path / "rates.json"
    p.write_text('{"99213": {"allowed_amount": 92.5}}', encoding="utf-8")
    data = load_rates_file(p)
    assert data["99213"]["allowed_amount"] == 92.5


def test_load_rates_csv(tmp_path: Path) -> None:
    p = tmp_path / "rates.csv"
    p.write_text(
        "cpt_code,allowed_amount,modifier,ncci_parent\n"
        "99213,92.50,,\n"
        "27447,1380.00,59,\n",
        encoding="utf-8",
    )
    rows = load_rates_file(p)
    assert len(rows) == 2
    assert rows[0]["cpt_code"] == "99213"
    assert rows[0]["allowed_amount"] == 92.5
    assert rows[0]["modifier"] is None
    assert rows[1]["modifier"] == "59"


def test_load_rates_unsupported_suffix(tmp_path: Path) -> None:
    p = tmp_path / "rates.txt"
    p.write_text("not json or csv", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported --rates file extension"):
        load_rates_file(p)
