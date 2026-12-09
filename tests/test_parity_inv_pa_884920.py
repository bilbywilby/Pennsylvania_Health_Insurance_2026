from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional
import pytest

from src.engine import (
    ForensicAuditEngine,
    V2_SEVERITY_MAP,
)
from src.rules_ns501r import CharityCare501rRule, NoSurprisesActRule
from src.sol_rule import AuditFinding, BaseAuditRule, FindingSeverity


@dataclass
class _ParityClaimRecord:
    claim_id: str
    consumer_cost_share_demanded: float
    is_emergency_service: bool
    is_oon_ancillary_at_in_network_facility: bool
    is_nonprofit_501r_hospital: bool
    fap_screened_or_120_days_elapsed: bool
    eca_initiated: bool = False
    sol_check_applies: bool = True


@dataclass
class _SolParityRule(BaseAuditRule):
    rule_id: str = "PA_SOL_CHECK"
    statute_citation: str = "42 Pa.C.S. § 5525(a)"
    sol_triggered: bool = True

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        if not self.sol_triggered:
            return None
        demanded = float(getattr(record, "consumer_cost_share_demanded", 0.0) or 0.0)
        return AuditFinding(
            rule_id=self.rule_id,
            title="Pennsylvania 4-Year Contract/Debt SOL Check",
            severity=FindingSeverity.WARNING,
            statute_citation=self.statute_citation,
            summary=f"Claim {getattr(record, 'claim_id', '')} evaluated for ${demanded:,.2f} balance.",
            recommended_template_id="TEMPLATE_A1",
            metadata={"claim_id": getattr(record, "claim_id", "")},
        )


def _v2_procedural_reference_audit(claim: _ParityClaimRecord) -> Dict[str, Any]:
    """Reference v2 parity output on INV-PA-884920 using v2 trigger fields."""
    findings: List[Dict[str, Any]] = []

    if claim.sol_check_applies:
        findings.append(
            {
                "rule_id": "PA_SOL_CHECK",
                "recommended_template": "TEMPLATE_A1",
                "v2_severity": "HIGH",
            }
        )

    if (
        claim.is_emergency_service or claim.is_oon_ancillary_at_in_network_facility
    ) and claim.consumer_cost_share_demanded > 0.0:
        findings.append(
            {
                "rule_id": "NSA_BALANCE_BILL_CHECK",
                "recommended_template": "TEMPLATE_C",
                "v2_severity": "CRITICAL",
            }
        )

    if (
        claim.is_nonprofit_501r_hospital
        and claim.eca_initiated
        and not claim.fap_screened_or_120_days_elapsed
    ):
        findings.append(
            {
                "rule_id": "501R_CHARITY_CHECK",
                "recommended_template": "TEMPLATE_D",
                "v2_severity": "CRITICAL",
            }
        )

    rank = {"CRITICAL": 0, "HIGH": 1, "INFO": 2}
    findings.sort(key=lambda item: rank[item["v2_severity"]])
    return {"findings": findings}


def _sample_claim() -> _ParityClaimRecord:
    return _ParityClaimRecord(
        claim_id="INV-PA-884920",
        consumer_cost_share_demanded=2150.00,
        is_emergency_service=True,
        is_oon_ancillary_at_in_network_facility=False,
        is_nonprofit_501r_hospital=True,
        fap_screened_or_120_days_elapsed=False,
        eca_initiated=True,
        sol_check_applies=True,
    )


def test_inv_pa_884920_parity_and_full_rule_trail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PA_AUDIT_HMAC_SECRET", "unit-test-hmac-secret")

    claim = _sample_claim()
    v2_report = _v2_procedural_reference_audit(claim)
    engine = ForensicAuditEngine(
        rules=[
            _SolParityRule(),
            NoSurprisesActRule(),
            CharityCare501rRule(),
        ]
    )
    new_report = engine.audit_claim(claim)

    assert len(new_report["findings"]) == len(v2_report["findings"]) == 3
    assert [f["recommended_template_id"] for f in new_report["findings"]] == [
        f["recommended_template"] for f in v2_report["findings"]
    ]
    assert [V2_SEVERITY_MAP[f["severity_enum"]] for f in new_report["findings"]] == [
        f["v2_severity"] for f in v2_report["findings"]
    ]
    assert len(new_report["rule_trail"]) == 3
    assert all(entry["status"] == "EVALUATED" for entry in new_report["rule_trail"])


def test_engine_records_skipped_configured_off_in_trail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PA_AUDIT_HMAC_SECRET", "unit-test-hmac-secret")

    disabled_501r = CharityCare501rRule()
    disabled_501r.configure({"enabled": False})

    engine = ForensicAuditEngine(
        rules=[
            NoSurprisesActRule(),
            disabled_501r,
        ]
    )
    claim = _sample_claim()
    report = engine.audit_claim(claim)
    trail_by_rule = {entry["rule_id"]: entry["status"] for entry in report["rule_trail"]}

    assert trail_by_rule["NSA_BALANCE_BILL_CHECK"] == "EVALUATED"
    assert trail_by_rule["501R_CHARITY_CHECK"] == "SKIPPED_CONFIGURED_OFF"


@dataclass
class _BoomRule(BaseAuditRule):
    rule_id: str = "BOOM_RULE"
    statute_citation: str = "45 C.F.R. §§ 149.410, 149.420"

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        raise RuntimeError("simulated evaluator failure")


def test_engine_records_error_in_trail_and_continues_healthy_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PA_AUDIT_HMAC_SECRET", "unit-test-hmac-secret")

    engine = ForensicAuditEngine(
        rules=[_BoomRule(), NoSurprisesActRule()],
        raise_on_rule_error=False,
    )
    claim = _sample_claim()
    report = engine.audit_claim(claim)
    trail_by_id = {entry["rule_id"]: entry for entry in report["rule_trail"]}

    assert trail_by_id["BOOM_RULE"]["status"] == "ERROR"
    assert trail_by_id["BOOM_RULE"]["error_type"] == "RuntimeError"
    assert "simulated evaluator failure" in trail_by_id["BOOM_RULE"]["error"]
    assert trail_by_id["NSA_BALANCE_BILL_CHECK"]["status"] == "EVALUATED"
    assert len(report["findings"]) == 1
    assert report["findings"][0]["rule_id"] == "NSA_BALANCE_BILL_CHECK"


def test_engine_dispatches_registered_template_renderers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PA_AUDIT_HMAC_SECRET", "unit-test-hmac-secret")

    called_with: List[tuple[str, str]] = []

    def _render_template_c(finding_dict: Dict[str, Any], claim_record: Any) -> str:
        cid = getattr(claim_record, "claim_id", "")
        called_with.append(("TEMPLATE_C", cid))
        return f"NOTICE[TEMPLATE_C]: claim={cid} rule={finding_dict['rule_id']}"

    engine = ForensicAuditEngine(
        rules=[NoSurprisesActRule()],
        template_renderers={"TEMPLATE_C": _render_template_c},
    )
    claim = _sample_claim()
    report = engine.audit_claim(claim)
    rendered_notices = [
        engine.template_renderers[f["recommended_template_id"]](f, claim)
        for f in report["findings"]
        if f.get("recommended_template_id") in engine.template_renderers
    ]

    assert called_with == [("TEMPLATE_C", "INV-PA-884920")]
    assert len(rendered_notices) == 1
    assert rendered_notices[0].startswith("NOTICE[TEMPLATE_C]: claim=INV-PA-884920")


def test_render_finding_missing_or_none_template_explicit_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PA_AUDIT_HMAC_SECRET", "unit-test-hmac-secret")

    from src.engine import TemplateNotFoundError

    engine = ForensicAuditEngine(rules=[], template_renderers={})

    missing_finding = AuditFinding(
        rule_id="RULE_UNREGISTERED",
        title="Missing Template",
        severity=FindingSeverity.WARNING,
        statute_citation="42 Pa.C.S. § 5525(a)",
        summary="Test missing renderer.",
        recommended_template_id="TEMPLATE_NO_SUCH_ID",
        metadata={},
    )
    none_finding = AuditFinding(
        rule_id="RULE_NO_TEMPLATE",
        title="No Template",
        severity=FindingSeverity.INFO,
        statute_citation="42 Pa.C.S. § 5525(a)",
        summary="Test None template id.",
        recommended_template_id=None,
        metadata={},
    )

    with pytest.raises(TemplateNotFoundError, match="TEMPLATE_NO_SUCH_ID"):
        engine.render_finding(missing_finding, on_missing="raise")

    with pytest.raises(TemplateNotFoundError, match="recommended_template_id"):
        engine.render_finding(none_finding, on_missing="raise")

    assert engine.render_finding(missing_finding, on_missing="ignore") is None
    assert engine.render_finding(none_finding, on_missing="ignore") is None
