from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def test_missing_rate_is_a_clean_error(tmp_path: Path) -> None:
    claims = tmp_path / "claims.jsonl"
    claims.write_text(json.dumps({
        "claim_id": "SYN-9", "cpt_code": "99213",
        "rating_area": "RA4", "billed_amount": 200.0,
    }) + "\n", encoding="utf-8")
    rates = tmp_path / "rates.json"
    rates.write_text(json.dumps({"27447": 1000.0}), encoding="utf-8")

    env = os.environ.copy()
    env["KH_NO_TELEMETRY"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC), env.get("PYTHONPATH", "")]))
    code = "import sys; from keystone_beta.cli import main; sys.exit(main())"
    proc = subprocess.run(
        [sys.executable, "-c", code, "audit", "--claims", str(claims),
         "--rates", str(rates), "--ledger", str(tmp_path / "ledger.jsonl")],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 3, proc.stderr
    assert "Traceback" not in proc.stderr
    err = json.loads(proc.stderr.strip().splitlines()[-1])
    assert err["error"] == "missing_rate"
    assert err["cpt_code"] == "99213"
    assert err["claim_id"] == "SYN-9"
