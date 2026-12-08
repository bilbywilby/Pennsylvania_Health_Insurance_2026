import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/golden"

# Volatile fields excluded from deterministic report comparison.
# Add keys ONLY with a comment explaining why the value varies across runs.
VOLATILE_EXCLUDES: set[str] = set()


def _strip_volatile(obj):
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in obj.items() if k not in VOLATILE_EXCLUDES}
    if isinstance(obj, list):
        return [_strip_volatile(item) for item in obj]
    return obj


def _run_cli(tmp_path: Path, claims_file: Path, extra_args: list[str] | None = None, env_override: dict[str, str] | None = None):
    out = tmp_path / "reports"
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PA_AUDIT_HMAC_SECRET": "golden-test-secret"}
    if env_override:
        env.update(env_override)
    cmd = [
        sys.executable,
        "-m",
        "src.cli",
        "--config",
        str(FIXTURES / "rules_config.yaml"),
        "--claims",
        str(claims_file),
        "--out",
        str(out),
        "--as-of",
        "2026-12-04",
        "--quiet",
    ]
    if extra_args:
        cmd.extend(extra_args)
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    return proc, out


def test_golden_report_matches(tmp_path: Path):
    proc, out = _run_cli(tmp_path, FIXTURES / "claims.jsonl")
    assert proc.returncode == 0, proc.stderr
    run_dirs = list(out.iterdir())
    assert len(run_dirs) == 1
    actual = [
        _strip_volatile(json.loads(line))
        for line in (run_dirs[0] / "report.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    golden_path = FIXTURES / "report.jsonl.golden"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        golden_path.write_text("\n".join(json.dumps(row, sort_keys=True) for row in actual) + "\n", encoding="utf-8")
    assert golden_path.exists(), "golden missing: use UPDATE_GOLDEN=1"
    golden = [
        _strip_volatile(json.loads(line))
        for line in golden_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert actual == golden


def test_exit_codes_contract(tmp_path: Path):
    bad_claims = tmp_path / "bad.jsonl"
    good = (FIXTURES / "claims.jsonl").read_text(encoding="utf-8")
    bad_claims.write_text(good + "{not json}\n", encoding="utf-8")
    proc, out = _run_cli(tmp_path, bad_claims)
    assert proc.returncode == 3, proc.stderr
    run_dir = next(out.iterdir())
    failed_rows = [json.loads(line) for line in (run_dir / "failed.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(failed_rows) == 1


def test_missing_hmac_secret_before_out_dir(tmp_path: Path):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    env.pop("PA_AUDIT_HMAC_SECRET", None)
    out = tmp_path / "reports"
    proc = subprocess.run(
        [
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
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert not out.exists()


import pytest  # noqa: E402


@pytest.mark.parametrize("key,val", [
    ("is_emergency_servcie", True),  # deliberately misspelled: unknown-field rejection
    ("eca_initiated", "false"),
    ("consumer_cost_share_demanded", "2150"),
])
def test_parity_claim_bad_field_is_rejected(tmp_path: Path, key, val):
    first = (FIXTURES / "claims.jsonl").read_text(encoding="utf-8")
    row = json.loads(first.splitlines()[0])
    row[key] = val
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps(row) + chr(10), encoding="utf-8")
    proc, out = _run_cli(tmp_path, bad)
    assert proc.returncode == 3, proc.stderr
    run_dir = next(out.iterdir())
    failed = (run_dir / "failed.jsonl").read_text(encoding="utf-8")
    assert len(failed.splitlines()) == 1


def test_charity_care_rule_fap_window_days_none():
    from src.rules_ns501r import CharityCare501rRule

    rule = CharityCare501rRule(moratorium_days=120, fap_application_window_days=240, fap_window_days=None)
    rule.validate_invariants(config_key="charity_care_501r_check", source_label="test")
