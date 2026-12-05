"""FCEUA Track B (73 P.S. § 2270.4) — original creditor violations."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from src.schema import ClaimRecord, ProviderType

PA_SOL_YEARS = 4
NSA_EFF_DATE = date(2022, 5, 1)


@dataclass(frozen=True)
class FCEUAViolation:
    rule_id: str
    severity: str  # "CRITICAL" | "HIGH" | "MEDIUM"
    message: str
    statute: str


def check_fceua_track_b(
    record: ClaimRecord,
    as_of: date,
    is_third_party_collector: bool = False,
    first_post_discharge_bill_date: Optional[date] = None,
    eca_initiated_date: Optional[date] = None,
    seal_language_present: bool = False,
) -> list[FCEUAViolation]:
    """Evaluate FCEUA Track B violations for first-party hospital collection."""
    if is_third_party_collector:
        return []  # FDCPA covers 3rd parties, not FCEUA Track B

    violations: list[FCEUAViolation] = []
    sol_deadline = record.date_of_service + timedelta(
        days=PA_SOL_YEARS * 365
    )

    # 2270.4(b)(5)(v): Threatening legal action on time-barred debt
    if as_of > sol_deadline:
        violations.append(FCEUAViolation(
            rule_id="FCEUA-2270.4(b)(5)(v)",
            severity="CRITICAL",
            message=(
                f"Collection activity on time-barred debt "
                f"(SOL expired {sol_deadline.isoformat()})"
            ),
            statute="73 P.S. § 2270.4(b)(5)(v)",
        ))

    # 2270.4(b)(5)(ii): Misrepresenting character/amount of debt
    # NSA-barred balance billing = misrepresentation
    if (
        record.is_emergency
        and record.is_out_of_network
        and record.date_of_service >= NSA_EFF_DATE
    ):
        violations.append(FCEUAViolation(
            rule_id="FCEUA-2270.4(b)(5)(ii)",
            severity="CRITICAL",
            message=(
                "NSA-barred balance billed to patient "
                "(misrepresentation of legal obligation)"
            ),
            statute="73 P.S. § 2270.4(b)(5)(ii); 42 U.S.C. § 300gg-111",
        ))

    # 2270.4(b)(6)(i): Collecting unauthorized amounts
    # Flag if paid < billed and no FAP applied on nonprofit
    if (
        record.provider_type == ProviderType.NONPROFIT
        and not record.has_financial_assistance_applied
        and record.billed_amount > 0
    ):
        violations.append(FCEUAViolation(
            rule_id="FCEUA-2270.4(b)(6)(i)",
            severity="HIGH",
            message=(
                "Chargemaster-rate billing without FAP screening "
                "(unauthorized amount collection)"
            ),
            statute="73 P.S. § 2270.4(b)(6)(i); 26 C.F.R. § 1.501(r)-6",
        ))

    # SEAL boilerplate challenge (>4 yr + seal language)
    if seal_language_present and as_of > sol_deadline:
        violations.append(FCEUAViolation(
            rule_id="FCEUA-SEAL-CHALLENGE",
            severity="HIGH",
            message=(
                "Provider invoking 20-year seal exception on "
                "consumer adhesion contract — challenge under § 5529"
            ),
            statute="42 Pa.C.S. § 5529; 73 P.S. § 2270.4(b)(5)(ii)",
        ))

    return violations   
