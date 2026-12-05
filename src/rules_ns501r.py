from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from src.sol_rule import AuditFinding, BaseAuditRule, FindingSeverity


@dataclass
class NoSurprisesActRule(BaseAuditRule):
    rule_id: str = "NSA_BALANCE_BILL_CHECK"
    statute_citation: str = "45 C.F.R. § 149.30 et seq."
    # 0.0 matches v2's procedural trigger; set 1.00 in YAML to suppress sub-dollar noise.
    min_demand_amount: float = 0.0

    def validate_invariants(self, config_key: str | None = None, source_label: str | None = None) -> None:
        if self.min_demand_amount < 0:
            raise ValueError(
                f"Invalid min_demand_amount ({self.min_demand_amount}) for rule "
                f"{self.rule_id} ({config_key or 'unknown'} from {source_label or 'config'}): must be >= 0."
            )

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        demanded = float(getattr(record, "consumer_cost_share_demanded", 0.0) or 0.0)
        is_emergency = bool(getattr(record, "is_emergency_service", False))
        is_ancillary = bool(getattr(record, "is_oon_ancillary_at_in_network_facility", False))
        protected = is_emergency or is_ancillary

        if not protected or demanded <= self.min_demand_amount:
            return None

        return AuditFinding(
            rule_id=self.rule_id,
            title="Improper Out-of-Network Balance Bill (No Surprises Act)",
            severity=FindingSeverity.VIOLATION,
            statute_citation=self.statute_citation,
            summary=(
                f"Balance bill of ${demanded:,.2f} on an NSA-protected service "
                f"(emergency and/or OON ancillary at in-network facility)."
            ),
            recommended_template_id="TEMPLATE_C",
            metadata={
                "consumer_cost_share_demanded": demanded,
                "min_demand_amount": self.min_demand_amount,
                "is_emergency_service": is_emergency,
                "is_oon_ancillary_at_in_network_facility": is_ancillary,
            },
        )


@dataclass
class CharityCare501rRule(BaseAuditRule):
    rule_id: str = "501R_CHARITY_CHECK"
    statute_citation: str = "26 U.S.C. § 501(r)(6) / Treas. Reg. § 1.501(r)-6"
    moratorium_days: int = 120
    fap_application_window_days: int = 240

    def validate_invariants(self, config_key: str | None = None, source_label: str | None = None) -> None:
        if self.moratorium_days < 1:
            raise ValueError(
                f"Invalid moratorium_days ({self.moratorium_days}) for rule "
                f"{self.rule_id} ({config_key or 'unknown'} from {source_label or 'config'}): must be >= 1."
            )
        if self.fap_application_window_days < self.moratorium_days:
            raise ValueError(
                f"Invalid fap_application_window_days ({self.fap_application_window_days}) < "
                f"moratorium_days ({self.moratorium_days}) for rule {self.rule_id}."
            )

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        # Parity port of v2 boolean trigger; date-window evaluation belongs in a separate change.
        is_501r = bool(getattr(record, "is_nonprofit_501r_hospital", False))
        eca_initiated = bool(getattr(record, "eca_initiated", False))
        screened_or_elapsed = bool(getattr(record, "fap_screened_or_120_days_elapsed", True))

        if not (is_501r and eca_initiated and not screened_or_elapsed):
            return None

        return AuditFinding(
            rule_id=self.rule_id,
            title="Premature ECA Before FAP Screening / Moratorium Window",
            severity=FindingSeverity.VIOLATION,
            statute_citation=self.statute_citation,
            summary=(
                f"ECA initiated by a 501(r) hospital before FAP screening or the "
                f"{self.moratorium_days}-day moratorium / {self.fap_application_window_days}-day "
                f"FAP application window elapsed."
            ),
            recommended_template_id="TEMPLATE_D",
            metadata={
                "moratorium_days": self.moratorium_days,
                "fap_application_window_days": self.fap_application_window_days,
                "is_nonprofit_501r_hospital": is_501r,
                "eca_initiated": eca_initiated,
                "fap_screened_or_120_days_elapsed": screened_or_elapsed,
            },
        )
