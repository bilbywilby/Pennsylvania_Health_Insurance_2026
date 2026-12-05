from __future__ import annotations

from dataclasses import dataclass
import pytest

from src.rules_ns501r import CharityCare501rRule
from src.sol_rule import FindingSeverity


@dataclass
class _HospitalClaim:
    claim_id: str = "INV-PA-884920"
    is_nonprofit_501r_hospital: bool = False
    eca_initiated: bool = False
    fap_screened_or_120_days_elapsed: bool = True


def test_501r_premature_eca_triggers_violation_and_template_d() -> None:
    rule = CharityCare501rRule()
    record = _HospitalClaim(
        is_nonprofit_501r_hospital=True,
        eca_initiated=True,
        fap_screened_or_120_days_elapsed=False,
    )

    finding = rule.evaluate(record)

    assert finding is not None
    assert finding.rule_id == "501R_CHARITY_CHECK"
    assert finding.severity == FindingSeverity.VIOLATION
    assert finding.recommended_template_id == "TEMPLATE_D"


def test_501r_screened_or_elapsed_returns_none() -> None:
    rule = CharityCare501rRule()
    record = _HospitalClaim(
        is_nonprofit_501r_hospital=True,
        eca_initiated=True,
        fap_screened_or_120_days_elapsed=True,
    )

    assert rule.evaluate(record) is None


def test_501r_for_profit_facility_returns_none() -> None:
    rule = CharityCare501rRule()
    record = _HospitalClaim(
        is_nonprofit_501r_hospital=False,
        eca_initiated=True,
        fap_screened_or_120_days_elapsed=False,
    )

    assert rule.evaluate(record) is None


def test_501r_no_eca_initiated_returns_none() -> None:
    rule = CharityCare501rRule()
    record = _HospitalClaim(
        is_nonprofit_501r_hospital=True,
        eca_initiated=False,
        fap_screened_or_120_days_elapsed=False,
    )

    assert rule.evaluate(record) is None


def test_501r_rejects_invalid_moratorium_and_window_invariants() -> None:
    with pytest.raises(ValueError):
        CharityCare501rRule(moratorium_days=0).validate_invariants("charity_care_501r_check", "test")

    with pytest.raises(ValueError):
        CharityCare501rRule(moratorium_days=120, fap_application_window_days=90).validate_invariants(
            "charity_care_501r_check", "test"
        )
