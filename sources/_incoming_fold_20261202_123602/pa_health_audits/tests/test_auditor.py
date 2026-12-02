import json
from pathlib import Path
import pytest

from pa_health_audits.auditor import audit_claim_line, compute_fmv, scrub_pii_line


def test_compute_fmv_and_tiers():
    assert compute_fmv(100.0, 1.0) == 100.0
    finding_ok = audit_claim_line("R-1", 100.0, 110.0, 1.0)
    assert finding_ok.tier == "PASS"

    finding_mid = audit_claim_line("R-2", 100.0, 125.0, 1.0)
    assert finding_mid.tier == "POTENTIAL_AUDIT"

    finding_crit = audit_claim_line("R-3", 100.0, 450.0, 1.25)
    assert finding_crit.fmv == 125.0
    assert finding_crit.variance_pct == 260.0
    assert finding_crit.tier == "CRITICAL_OVERCHARGE"


def test_scrub_pii_deterministic():
    line = "Claim SSN 123-45-6789 NPI 1234567890 Email patient@example.org"
    first = scrub_pii_line(line, "test-salt")
    second = scrub_pii_line(line, "test-salt")
    assert first == second
    assert "123-45-6789" not in first
    assert "patient@example.org" not in first
    assert "[SSN:" in first
    assert "[EMAIL:" in first


def test_py2027_dataset_schema():
    data_path = Path(__file__).resolve().parents[1] / "data" / "py2027" / "pa_rate_review_2027.json"
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    assert payload["plan_year"] == 2027
    assert payload["individual_market"]["approved_pct"] == pytest.approx(15.97)
    assert payload["small_group_market"]["approved_pct"] == pytest.approx(10.28)
    assert payload["denied_increases_usd"] == 94700000
    assert payload["pennie_enrollment"]["september_2026"] == 417000
    assert payload["oop_maximum_2027_usd"]["self_only"] == 12000
    assert payload["oop_maximum_2027_usd"]["family"] == 24000
