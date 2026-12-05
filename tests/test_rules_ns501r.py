from __future__ import annotations

from dataclasses import dataclass
import pytest

from src.rules_ns501r import NoSurprisesActRule
from src.sol_rule import FindingSeverity


@dataclass
class _ClaimRecord:
    claim_id: str = "INV-PA-884920"
    consumer_cost_share_demanded: float = 0.0
    is_emergency_service: bool = False
    is_oon_ancillary_at_in_network_facility: bool = False
    is_nonprofit_501r_hospital: bool = False
    fap_screened_or_120_days_elapsed: bool = True


def test_nsa_rule_inv_pa_884920_triggers_violation_and_template_c() -> None:
    rule = NoSurprisesActRule()
    record = _ClaimRecord(
        claim_id="INV-PA-884920",
        consumer_cost_share_demanded=2150.00,
        is_emergency_service=True,
        is_oon_ancillary_at_in_network_facility=False,
    )

    finding = rule.evaluate(record)

    assert finding is not None
    assert finding.rule_id == "NSA_BALANCE_BILL_CHECK"
    assert finding.severity == FindingSeverity.VIOLATION
    assert finding.recommended_template_id == "TEMPLATE_C"
    assert finding.metadata["consumer_cost_share_demanded"] == 2150.00


def test_nsa_rule_parity_default_triggers_on_one_cent() -> None:
    rule = NoSurprisesActRule()
    record = _ClaimRecord(
        consumer_cost_share_demanded=0.01,
        is_emergency_service=True,
    )

    finding = rule.evaluate(record)

    assert finding is not None
    assert finding.recommended_template_id == "TEMPLATE_C"


def test_nsa_rule_configured_min_demand_suppresses_sub_threshold() -> None:
    rule = NoSurprisesActRule()
    rule.configure({"min_demand_amount": 1.0})
    record = _ClaimRecord(
        consumer_cost_share_demanded=0.50,
        is_emergency_service=True,
    )

    assert rule.evaluate(record) is None


def test_nsa_rule_non_protected_claim_returns_none() -> None:
    rule = NoSurprisesActRule()
    record = _ClaimRecord(
        consumer_cost_share_demanded=2150.00,
        is_emergency_service=False,
        is_oon_ancillary_at_in_network_facility=False,
    )

    assert rule.evaluate(record) is None


def test_nsa_rule_emergency_and_ancillary_legs_independently() -> None:
    rule = NoSurprisesActRule()

    emergency_only = _ClaimRecord(
        consumer_cost_share_demanded=120.00,
        is_emergency_service=True,
        is_oon_ancillary_at_in_network_facility=False,
    )
    ancillary_only = _ClaimRecord(
        consumer_cost_share_demanded=120.00,
        is_emergency_service=False,
        is_oon_ancillary_at_in_network_facility=True,
    )

    assert rule.evaluate(emergency_only) is not None
    assert rule.evaluate(ancillary_only) is not None


def test_nsa_rule_rejects_negative_min_demand_invariant() -> None:
    rule = NoSurprisesActRule(min_demand_amount=-0.01)

    with pytest.raises(ValueError):
        rule.validate_invariants("no_surprises_act_check", "test")
