from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def _run_cli_audit(tmp_path: Path, billed_amount: float, fmv_rate: float = 100.0) -> tuple[dict, list[dict]]:
    claims_file = tmp_path / "claims.jsonl"
    rates_file = tmp_path / "rates.json"
    ledger_file = tmp_path / "ledger.jsonl"

    claims_file.write_text(
        json.dumps(
            {
                "claim_id": "VAR-BOUNDARY-001",
                "cpt_code": "99213",
                "rating_area": "RA4",
                "modifier_factor": 1.0,
                "billed_amount": billed_amount,
                "secondary_cpt_codes": [],
                "modifiers": [],
                "is_emergency": False,
                "out_of_network": False,
                "balance_billed": False,
                "nonprofit_hospital": False,
                "first_statement_date": None,
                "due_date": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rates_file.write_text(json.dumps({"99213": fmv_rate}), encoding="utf-8")

    env = os.environ.copy()
    env["KH_NO_TELEMETRY"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(SRC), env.get("PYTHONPATH", "")])
    )
    code = "import sys; from keystone_beta.cli import main; sys.exit(main())"
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            "audit",
            "--claims",
            str(claims_file),
            "--rates",
            str(rates_file),
            "--ledger",
            str(ledger_file),
            "--as-of",
            "2026-12-01",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    rows = [
        json.loads(line)
        for line in ledger_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return summary, rows


@pytest.mark.parametrize(
    ("billed_amount", "expected_var", "expected_risk"),
    [
        (114.99, 14.99, "GREEN"),
        (115.00, 15.0, "YELLOW"),
        (140.00, 40.0, "YELLOW"),
        (140.01, 40.01, "RED"),
    ],
    ids=[
        "below-15pct-pass",
        "exact-15pct-lower-audit",
        "exact-40pct-upper-audit",
        "above-40pct-critical-overcharge",
    ],
)
def test_variance_15_and_40_percent_boundaries(
    tmp_path: Path,
    billed_amount: float,
    expected_var: float,
    expected_risk: str,
) -> None:
    summary, rows = _run_cli_audit(tmp_path, billed_amount=billed_amount, fmv_rate=100.0)
    assert summary["total_claims"] == 1
    assert len(rows) == 1

    finding = rows[0]
    assert finding["risk_level"] == expected_risk
    assert float(finding["variance_pct"]) == pytest.approx(expected_var, abs=1e-2)
