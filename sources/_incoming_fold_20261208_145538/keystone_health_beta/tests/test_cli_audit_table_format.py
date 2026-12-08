from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def _audit(tmp_path: Path, *extra: str) -> subprocess.CompletedProcess:
    claims = tmp_path / "claims.jsonl"
    claims.write_text(json.dumps({
        "claim_id": "PA-CLAIM-001", "cpt_code": "99213",
        "rating_area": "RA4", "billed_amount": 200.0,
    }) + "\n", encoding="utf-8")
    rates = tmp_path / "rates.json"
    rates.write_text(json.dumps({"99213": 100.0}), encoding="utf-8")
    env = os.environ.copy()
    env["KH_NO_TELEMETRY"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC), env.get("PYTHONPATH", "")]))
    code = "import sys; from keystone_beta.cli import main; sys.exit(main())"
    return subprocess.run(
        [sys.executable, "-c", code, "audit", "--claims", str(claims), "--rates", str(rates),
         "--ledger", str(tmp_path / "ledger.jsonl"), *extra],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
    )


def test_table_format(tmp_path: Path) -> None:
    proc = _audit(tmp_path, "--format", "table")
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    for col in ("CLAIM_ID", "CPT", "FMV", "BILLED", "VAR%", "TIER", "RISK"):
        assert col in lines[0]
    row = next(ln for ln in lines if "PA-CLAIM-001" in ln)
    assert "99213" in row and "CRITICAL_OVERCHARGE" in row and row.endswith("RED")
    assert (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").strip()


def test_default_format_is_still_json(tmp_path: Path) -> None:
    proc = _audit(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["total_claims"] == 1
