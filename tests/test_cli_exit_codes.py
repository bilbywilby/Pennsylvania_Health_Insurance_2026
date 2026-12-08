import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/golden"


def test_fail_on_violation_exits_4(tmp_path: Path):
    env = {**os.environ, "PYTHONPATH": str(ROOT),
           "PA_AUDIT_HMAC_SECRET": "golden-test-secret"}
    cmd = [
        sys.executable, "-m", "src.cli",
        "--config", str(FIXTURES / "rules_config.yaml"),
        "--claims", str(FIXTURES / "claims.jsonl"),
        "--out", str(tmp_path / "reports"),
        "--as-of", "2026-12-04", "--quiet", "--fail-on-violation",
    ]
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    assert proc.returncode == 4, f"rc={proc.returncode} {proc.stderr}"


def test_atomic_write_leaves_no_temp_part_files(tmp_path: Path):
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "PA_AUDIT_HMAC_SECRET": "golden-test-secret",
    }
    out = tmp_path / "reports"
    cmd = [
        sys.executable,
        "-m",
        "src.cli",
        "--config",
        str(FIXTURES / "rules_config.yaml"),
        "--claims",
        str(FIXTURES / "claims.jsonl"),
        "--out",
        str(out),
        "--as-of",
        "2026-12-04",
        "--quiet",
    ]
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    assert proc.returncode in (0, 4), f"rc={proc.returncode} {proc.stderr}"
    run_dirs = list(out.iterdir())
    assert len(run_dirs) == 1
    leftovers = list(run_dirs[0].glob(".tmp-*.part"))
    assert leftovers == []
