from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from src.sol_rule import AuditFinding, BaseAuditRule, FindingSeverity


@dataclass
class NoSurprisesActRule(BaseAuditRule):
    rule_id: str = "NSA_BALANCE_BILL_CHECK"
    statute_citation: str = "45 C.F.R. §§ 149.410, 149.420"
    min_demand_amount: float = 0.0

    def validate_invariants(self, config_key: str | None = None, source_label: str | None = None) -> None:
        if self.min_demand_amount < 0.0:
            raise ValueError(
                f"Invalid min_demand_amount ({self.min_demand_amount}) for rule "
                f"{self.rule_id} ({config_key or 'unknown'} from {source_label or 'config'}): must be >= 0."
            )

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        demanded_raw = getattr(record, "consumer_cost_share_demanded", None)
        is_emergency = getattr(record, "is_emergency_service", None)
        is_ancillary = getattr(record, "is_oon_ancillary_at_in_network_facility", None)

        if demanded_raw is None or is_emergency is None or is_ancillary is None:
            return AuditFinding(
                rule_id=self.rule_id,
                title="No Surprises Act Input Review Required",
                severity=FindingSeverity.WARNING,
                statute_citation=self.statute_citation,
                summary=(
                    f"Claim {getattr(record, 'claim_id', '')} has incomplete NSA statutory fields "
                    "(consumer_cost_share_demanded, is_emergency_service, or "
                    "is_oon_ancillary_at_in_network_facility); routed for manual review."
                ),
                recommended_template_id="TEMPLATE_C",
                metadata={
                    "claim_id": getattr(record, "claim_id", ""),
                    "routing_status": "REVIEW_REQUIRED_MISSING_STATUTORY_INPUT",
                },
            )

        if isinstance(demanded_raw, bool):
            raise ValueError("consumer_cost_share_demanded must be numeric or null")
        demanded = float(demanded_raw)

        if (bool(is_emergency) or bool(is_ancillary)) and demanded > self.min_demand_amount:
            return AuditFinding(
                rule_id=self.rule_id,
                title="Potential No Surprises Act Balance Bill Violation",
                severity=FindingSeverity.VIOLATION,
                statute_citation=self.statute_citation,
                summary=(
                    f"Claim {getattr(record, 'claim_id', '')} demands ${demanded:,.2f} "
                    "for protected emergency or OON ancillary services."
                ),
                recommended_template_id="TEMPLATE_C",
                metadata={
                    "claim_id": getattr(record, "claim_id", ""),
                    "consumer_cost_share_demanded": demanded,
                },
            )
        return None


@dataclass
class CharityCare501rRule(BaseAuditRule):
    rule_id: str = "501R_CHARITY_CHECK"
    statute_citation: str = "26 U.S.C. § 501(r)(4), (6); Treas. Reg. § 1.501(r)-6"
    moratorium_days: int = 120
    fap_application_window_days: int = 240
    fap_window_days: int | None = None

    def validate_invariants(self, config_key: str | None = None, source_label: str | None = None) -> None:
        if self.moratorium_days <= 0:
            raise ValueError(
                f"Invalid moratorium_days ({self.moratorium_days}) for rule "
                f"{self.rule_id} ({config_key or 'unknown'} from {source_label or 'config'}): must be > 0."
            )
        window_days = self.fap_application_window_days if self.fap_window_days is None else self.fap_window_days
        if window_days < self.moratorium_days:
            raise ValueError(
                f"Invalid fap_application_window_days ({window_days}) < moratorium_days ({self.moratorium_days}) for rule "
                f"{self.rule_id} ({config_key or 'unknown'} from {source_label or 'config'})."
            )

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        is_501r = getattr(record, "is_nonprofit_501r_hospital", None)
        eca_initiated = getattr(record, "eca_initiated", None)
        screened_or_elapsed = getattr(record, "fap_screened_or_120_days_elapsed", None)

        if is_501r is None or eca_initiated is None or screened_or_elapsed is None:
            return AuditFinding(
                rule_id=self.rule_id,
                title="IRC 501(r) Charity Care Input Review Required",
                severity=FindingSeverity.WARNING,
                statute_citation=self.statute_citation,
                summary=(
                    f"Claim {getattr(record, 'claim_id', '')} has incomplete 501(r) statutory fields "
                    "(is_nonprofit_501r_hospital, eca_initiated, or "
                    "fap_screened_or_120_days_elapsed); routed for manual review."
                ),
                recommended_template_id="TEMPLATE_D",
                metadata={
                    "claim_id": getattr(record, "claim_id", ""),
                    "routing_status": "REVIEW_REQUIRED_MISSING_STATUTORY_INPUT",
                },
            )

        if bool(is_501r) and bool(eca_initiated) and not bool(screened_or_elapsed):
            return AuditFinding(
                rule_id=self.rule_id,
                title="Potential IRC 501(r) Premature ECA Violation",
                severity=FindingSeverity.VIOLATION,
                statute_citation=self.statute_citation,
                summary=(
                    f"Claim {getattr(record, 'claim_id', '')} initiated ECA without FAP screening "
                    "or elapsed statutory window."
                ),
                recommended_template_id="TEMPLATE_D",
                metadata={
                    "claim_id": getattr(record, "claim_id", ""),
                    "moratorium_days": self.moratorium_days,
                },
            )
        return None
