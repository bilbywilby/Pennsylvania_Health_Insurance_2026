from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT.parent / "src"

CLAIM = {
    "claim_id": "SYN-0001", "cpt_code": "99213", "rating_area": "RA4",
    "modifier_factor": 1.0, "billed_amount": 200.0,
    "secondary_cpt_codes": [], "modifiers": [],
    "is_emergency": False, "out_of_network": False, "balance_billed": False,
    "nonprofit_hospital": False, "first_statement_date": None, "due_date": None,
}


def run_audit(claims: Path, rates: Path, cwd: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["KH_NO_TELEMETRY"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC), env.get("PYTHONPATH", "")]))
    code = "import sys; from keystone_beta.cli import main; sys.exit(main())"
    return subprocess.run(
        [sys.executable, "-c", code, "audit", "--claims", str(claims), "--rates", str(rates),
         "--ledger", str(cwd / "ledger.jsonl"),
         "--as-of", "2026-12-01"],
        cwd=cwd, env=env, capture_output=True, text=True, check=False,
    )


@pytest.mark.parametrize(
    "rates",
    [
        {"99213": 100.0},
        {"99213": {"base_rate": 100.0}},
        {"_provenance": {"status": "x"}, "rates": {"99213": 100.0}},
    ],
    ids=["scalar", "dict-entry", "wrapped"],
)
def test_audit_accepts_scalar_and_dict_rates(tmp_path: Path, rates: dict) -> None:
    claims = tmp_path / "claims.jsonl"
    claims.write_text(json.dumps(CLAIM) + "\n", encoding="utf-8")
    rates_file = tmp_path / "rates.json"
    rates_file.write_text(json.dumps(rates), encoding="utf-8")
    proc = run_audit(claims, rates_file, tmp_path)
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["total_claims"] == 1
    assert summary["total_claims"] >= 1
    assert summary["red"] + summary["yellow"] + summary["green"] == summary["total_claims"]
    rows = [json.loads(ln) for ln in (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(rows) == summary["total_claims"]
    assert all("claim_id" in r and "risk_level" in r for r in rows)
    assert (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").strip()


def test_sample_fixture_roundtrip(tmp_path: Path) -> None:
    claims = ROOT / "fixtures" / "sample_claims.jsonl"
    rates = ROOT / "fixtures" / "sample_rates.json"
    table = json.loads(rates.read_text(encoding="utf-8")).get("rates") or {}
    if not table:
        pytest.skip("sample_rates.json awaiting verified CMS rates")
    proc = run_audit(claims, rates, tmp_path)
    assert proc.returncode == 0, proc.stderr
