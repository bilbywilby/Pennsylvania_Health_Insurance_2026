from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from src.schema import ClaimRecord

NSA_EFF = date(2022, 5, 1)
PA_SOL_YEARS = 4
FAP_WINDOW_DAYS = 120


@dataclass(frozen=True)
class ActionItem:
    rule_id: str
    action: str
    statute: str
    text: str
    leverage: str


class ResponseGenerator:
    def generate(
        self,
        record: ClaimRecord,
        as_of: date,
        violations: list[str],
    ) -> list[ActionItem]:
        items: list[ActionItem] = []
        sol_dead = record.date_of_service + timedelta(days=PA_SOL_YEARS * 365)
        service_label = "emergency" if record.is_emergency else "ancillary"
        unpaid_balance = max(0.0, float(record.billed_amount) - float(record.paid_amount))

        if "PA-SOL-01" in violations and as_of > sol_dead:
            items.append(
                ActionItem(
                    rule_id="PA-SOL-01",
                    action="STATUTORY_DISPUTE",
                    statute="42 Pa.C.S. § 5525(a); 73 P.S. § 2270.4",
                    text=(
                        "NOTICE OF TIME-BARRED DEBT\n\n"
                        f"The underlying obligation accrued {record.date_of_service.isoformat()}. "
                        f"The {PA_SOL_YEARS}-year limitations period expired {sol_dead.isoformat()}. "
                        "Any collection activity constitutes a violation of the "
                        "Fair Credit Extension Uniformity Act (73 P.S. § 2270.4) and the "
                        "Unfair Trade Practices and Consumer Protection Law (73 P.S. § 201-1 et seq.).\n\n"
                        "Demand: (1) immediate cessation of all collection activity, "
                        "(2) deletion of any credit bureau reporting, "
                        "(3) written confirmation of account closure."
                    ),
                    leverage=(
                        "HIGH — debt uncollectible in court; further collection triggers "
                        "UTPCPL treble damages exposure"
                    ),
                )
            )

        if "NSA-01" in violations:
            items.append(
                ActionItem(
                    rule_id="NSA-01",
                    action="FEDERAL_DEMAND",
                    statute="42 U.S.C. §§ 300gg-131, 300gg-132 (provider prohibitions); 42 U.S.C. § 300gg-111 (plan/issuer rules); 45 C.F.R. §§ 149.410, 149.420 (45 C.F.R. § 149.30 definitions)",
                    text=(
                        "NO SURPRISES ACT VIOLATION NOTICE\n\n"
                        f"This claim involves {service_label} out-of-network services "
                        f"dated {record.date_of_service.isoformat()}. "
                        "Balance billing the patient is prohibited under the No Surprises Act. "
                        "The provider must bill no more than in-network cost-sharing and "
                        "settle directly with the insurer.\n\n"
                        f"Demand: (1) rescind the balance of ${unpaid_balance:.2f}, "
                        "(2) correct all credit bureau reporting, "
                        "(3) file a CMS No Surprises dispute if unresolved within 30 days."
                    ),
                    leverage=(
                        "CRITICAL — federal regulatory violation; CMS enforcement + "
                        "statutory billing protections"
                    ),
                )
            )

        if "IRS-501r-01" in violations:
            fap_deadline = record.date_of_service + timedelta(days=FAP_WINDOW_DAYS)
            items.append(
                ActionItem(
                    rule_id="IRS-501r-01",
                    action="ADMIN_HOLD",
                    statute="26 U.S.C. § 501(r); 26 C.F.R. § 1.501(r)-6",
                    text=(
                        "SECTION 501(r) COMPLIANCE DEMAND\n\n"
                        "As a hospital organization subject to IRC § 501(r) for services "
                        f"rendered {record.date_of_service.isoformat()}, you must: "
                        "(a) provide written Financial Assistance Policy (FAP) notification and "
                        f"a {FAP_WINDOW_DAYS}-day application/notification window "
                        f"(through {fap_deadline.isoformat()}), "
                        "(b) limit amounts billed to FAP-eligible patients to Amounts Generally Billed (AGB), and "
                        "(c) halt Extraordinary Collection Actions (ECAs) until required notices and determinations are complete.\n\n"
                        "Demand: (1) place an immediate administrative and ECA hold on the account, "
                        "(2) supply the FAP application, plain-language summary, and AGB calculation, "
                        "(3) adjust any balance exceeding AGB or FAP eligibility."
                    ),
                    leverage=(
                        "HIGH — tax-exempt status and ECA compliance exposure under IRC § 501(r) "
                        "and IRS Form 13909 referral"
                    ),
                )
            )

        return items
