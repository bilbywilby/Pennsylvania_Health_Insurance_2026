import calendar
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional, Protocol
from src.schema import ClaimRecord, ProviderType, ClaimStatus, ReviewStatus


def _add_years_clamped(d: date, years: int) -> date:
    target_year = d.year + years
    max_day = calendar.monthrange(target_year, d.month)[1]
    return date(target_year, d.month, min(d.day, max_day))


@dataclass(frozen=True)
class AuditViolation:
    rule_id: str
    severity: str
    message: str
    statute: str


@dataclass(frozen=True)
class AuditResult:
    claim_id: str
    status: ClaimStatus
    violations: List[AuditViolation] = field(default_factory=list)
    is_time_barred: bool = False
    review_status: ReviewStatus = ReviewStatus.UNREVIEWED
    reviewer_notes: str = ""


class AuditRule(Protocol):
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        ...


class PASOLRule:
    """42 Pa.C.S. § 5525(a) 4-year SOL with calendar leap clamping and restart anchors."""
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        anchors = [record.date_of_service]
        if record.last_payment_date:
            anchors.append(record.last_payment_date)
        if record.written_ack_date:
            anchors.append(record.written_ack_date)
        accrual_start = max(anchors)
        sol_limit = _add_years_clamped(accrual_start, 4)
        if as_of > sol_limit:
            return AuditViolation(
                rule_id="PA-SOL-01",
                severity="CRITICAL",
                message=f"Claim expired on {sol_limit.isoformat()} (accrual anchor {accrual_start.isoformat()}).",
                statute="42 Pa.C.S. § 5525(a)",
            )
        return None


class NSACostSharingRule:
    """No Surprises Act (42 U.S.C. § 300gg-111) emergency OON balance billing check."""
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        if record.is_emergency and record.is_out_of_network and record.billed_amount > record.paid_amount:
            return AuditViolation(
                rule_id="NSA-01",
                severity="CRITICAL",
                message="Emergency OON claim shows unadjusted balance above paid amount.",
                statute="42 U.S.C. § 300gg-111",
            )
        return None


class NonProfit501rRule:
    """IRS 26 U.S.C. § 501(r)(6) FAP screening check prior to collection."""
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        if record.provider_type == ProviderType.NONPROFIT and not record.has_financial_assistance_applied:
            return AuditViolation(
                rule_id="IRS-501r-01",
                severity="WARNING",
                message="Non-profit facility claim lacks documented FAP eligibility determination.",
                statute="26 U.S.C. § 501(r)",
            )
        return None


class FCEUAUnauthorizedFeeRule:
    """FCEUA Track B: Uncontracted collection fee / surcharge added by creditor or collector."""
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        if record.collection_fee_added > 0 and not record.contract_authorizes_fee:
            return AuditViolation(
                rule_id="FCEUA-FEE-01",
                severity="CRITICAL",
                message=f"Added ${record.collection_fee_added:.2f} collection fee without express agreement authorization.",
                statute="73 P.S. § 2270.4(b)(6)(i) / UTPCPL 73 P.S. § 201-2(4)",
            )
        return None


class FCEUADeceptiveThreatRule:
    """FCEUA Track B: Threatening action that cannot legally be taken (e.g., suing on time-barred debt)."""
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        if record.threatened_unlawful_action:
            return AuditViolation(
                rule_id="FCEUA-DECEPT-02",
                severity="CRITICAL",
                message="Creditor/collector threatened action prohibited by law or unintended.",
                statute="73 P.S. § 2270.4(b)(5)(v)",
            )
        return None


class FCEUAUnverifiedDisputeRule:
    """FCEUA Track B: Continuing collection activity on written dispute without verification."""
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        if record.disputed_in_writing and not record.verification_provided:
            return AuditViolation(
                rule_id="FCEUA-VERIF-03",
                severity="WARNING",
                message="Collection continued on written dispute without furnishing debt verification.",
                statute="73 P.S. § 2270.4(b)(5) / 73 P.S. § 2270.5",
            )
        return None


class MPFSHeuristicRule:
    """Medicare Physician Fee Schedule variance screen (>300% billed-to-paid ratio)."""
    def evaluate(self, record: ClaimRecord, as_of: date) -> Optional[AuditViolation]:
        if record.paid_amount > 0 and (record.billed_amount / record.paid_amount) > 3.0:
            return AuditViolation(
                rule_id="PRICE-VAR-01",
                severity="INFO",
                message="Billed charge exceeds 300% of paid benchmark.",
                statute="MPFS Variance Heuristic",
            )
        return None


class AuditEngine:
    def __init__(self) -> None:
        self.rules: List[AuditRule] = [
            PASOLRule(),
            NSACostSharingRule(),
            NonProfit501rRule(),
            FCEUAUnauthorizedFeeRule(),
            FCEUADeceptiveThreatRule(),
            FCEUAUnverifiedDisputeRule(),
            MPFSHeuristicRule(),
        ]

    def audit_claim(self, record: ClaimRecord, as_of: Optional[date] = None) -> AuditResult:
        eval_date = as_of or date.today()
        violations: List[AuditViolation] = []
        is_time_barred = False

        for rule in self.rules:
            violation = rule.evaluate(record, eval_date)
            if violation:
                violations.append(violation)
                if violation.rule_id == "PA-SOL-01":
                    is_time_barred = True

        status = ClaimStatus.COMPLIANT
        if is_time_barred:
            status = ClaimStatus.TIME_BARRED
        elif any(v.severity == "CRITICAL" for v in violations):
            status = ClaimStatus.VIOLATION_FOUND

        return AuditResult(
            claim_id=record.claim_id,
            status=status,
            violations=violations,
            is_time_barred=is_time_barred,
        )
