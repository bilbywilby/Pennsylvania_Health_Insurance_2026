"""Contract tests for the full evaluate() pipeline."""
from __future__ import annotations
from datetime import date
from keystone_beta.auditor import evaluate, add_years_exact, Finding


def test_green_clean_claim():
    f = evaluate(
        {"claim_id": "CLM-001", "cpt_code": "99213"},
        fmv=200.0, billed=210.0,
    )
    assert f.risk_level == "GREEN"
    assert f.variance_pct == 5.0
    assert f.moratorium_days is None


def test_red_overcharge():
    f = evaluate(
        {"claim_id": "CLM-002", "cpt_code": "99214"},
        fmv=350.0, billed=2850.0,
    )
    assert f.risk_level == "RED"
    assert f.variance_pct == 714.29
    assert f.pricing_tier == "ELEVATED"


def test_sol_expired():
    f = evaluate(
        {"claim_id": "CLM-003"},
        fmv=100.0, billed=105.0,
        breach_date=date(2021, 6, 1),
    )
    assert f.sol_expired is True
    assert f.sol_cutoff == "2025-06-01"
    assert f.risk_level == "RED"


def test_sol_leap_day_clamp():
    assert add_years_exact(date(2020, 2, 29), 4) == date(2024, 2, 29)
    assert add_years_exact(date(2020, 2, 29), 1) == date(2021, 2, 28)


def test_moratorium_violation():
    f = evaluate(
        {"claim_id": "CLM-004"},
        fmv=500.0, billed=510.0,
        first_bill_date=date(2026, 10, 5),
        eca_date=date(2026, 12, 4),
    )
    assert f.moratorium_days == 60
    assert f.moratorium_violation is True
    assert f.risk_level == "RED"


def test_nsa_disputed():
    f = evaluate(
        {"claim_id": "CLM-005", "nsa_applicable": True,
         "allowed_amount": 1400.0, "demanded_amount": 2150.0},
        fmv=1400.0, billed=5200.0,
    )
    assert f.nsa_flag is True
    assert f.disputed_balance == 2150.0
    assert f.risk_level == "RED"


def test_to_record_roundtrip():
    f = evaluate(
        {"claim_id": "CLM-006", "cpt_code": "99214"},
        fmv=350.0, billed=2850.0,
        breach_date=date(2020, 1, 15),
    )
    rec = f.to_record()
    assert rec["claim_id"] == "CLM-006"
    assert rec["risk_level"] == "RED"
    assert rec["sol_expired"] is True
    assert "seq" not in rec
    assert "audited_at" not in rec
