"""Forensic pricing (FMV), NCCI PTP, No Surprises Act, and PA medical debt risk engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any

from keystone_beta.ncci import NCCIPTPChecker
from keystone_beta.scrubber import PIIScrubber

PA_RATING_AREA_GPCI: dict[str, float] = {
    "RA1": 0.96,
    "RA2": 0.97,
    "RA3": 0.99,
    "RA4": 1.00,
    "RA5": 1.01,
    "RA6": 0.98,
    "RA7": 1.04,
    "RA8": 1.02,
    "RA9": 1.03,
}

PA_SOL_YEARS = 4


@dataclass(frozen=True)
class AuditFinding:
    """Result of auditing a single medical claim or billing record."""

    claim_id: str
    rating_area: str
    gpci_multiplier: float
    cpt_code: str
    billed_amount: float
    fmv_benchmark: float
    variance_pct: float
    pricing_tier: str
    risk_level: str
    reasons: list[str]
    scrubbed_fields: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def add_years(d: date, years: int) -> date:
    """Add calendar years while clamping Feb 29 to Feb 28 in non-leap years."""
    try:
        return d.replace(year=d.year + years)
    except ValueError:
        return d.replace(month=2, day=28, year=d.year + years)


class KeystoneForensicAuditor:
    """Evaluates claim pricing against FMV, NCCI PTP rules, and statutory/billing risk."""

    def __init__(
        self,
        scrubber: PIIScrubber | None = None,
        as_of: date | None = None,
        ncci_checker: NCCIPTPChecker | None = None,
    ) -> None:
        self.scrubber = scrubber or PIIScrubber(secret="beta-local-default-key")
        self.as_of = as_of or date.today()
        self.ncci_checker = ncci_checker or NCCIPTPChecker()

    @staticmethod
    def get_gpci(rating_area: str) -> float:
        code = rating_area.strip().upper()
        if code not in PA_RATING_AREA_GPCI:
            raise ValueError(f"Unsupported PA rating area: {rating_area}")
        return PA_RATING_AREA_GPCI[code]

    @staticmethod
    def compute_fmv(base_rate: float, modifier: float, gpci: float) -> float:
        """Compute FMV = Base * Modifier * GPCI rounded to cents."""
        if base_rate < 0 or modifier <= 0 or gpci <= 0:
            raise ValueError("base_rate must be >= 0 and modifier/gpci must be > 0")
        return round(base_rate * modifier * gpci, 2)

    @staticmethod
    def classify_variance(variance_pct: float) -> str:
        """Classify variance using <15% PASS, 15-40% POTENTIAL_AUDIT, >40% CRITICAL_OVERCHARGE."""
        if variance_pct > 40.0:
            return "CRITICAL_OVERCHARGE"
        if variance_pct >= 15.0:
            return "POTENTIAL_AUDIT"
        return "PASS"

    def audit_claim(self, claim: dict[str, Any], mpfs_base_rates: dict[str, float]) -> AuditFinding:
        claim_id = str(claim["claim_id"])
        rating_area = str(claim.get("rating_area", "RA4")).upper()
        gpci = self.get_gpci(rating_area)
        cpt_code = str(claim["cpt_code"]).strip()
        modifier = float(claim.get("modifier_factor", 1.0))
        billed_amount = round(float(claim["billed_amount"]), 2)

        if cpt_code not in mpfs_base_rates:
            raise KeyError(f"Missing MPFS base rate for CPT {cpt_code}")

        fmv_benchmark = self.compute_fmv(mpfs_base_rates[cpt_code], modifier, gpci)
        variance_pct = (
            round(((billed_amount - fmv_benchmark) / fmv_benchmark) * 100.0, 2)
            if fmv_benchmark > 0
            else 0.0
        )
        pricing_tier = self.classify_variance(variance_pct)

        reasons: list[str] = []
        risk_rank = 0  # 0 = GREEN, 1 = YELLOW, 2 = RED

        def bump_risk(target_rank: int, reason: str) -> None:
            nonlocal risk_rank
            reasons.append(reason)
            if target_rank > risk_rank:
                risk_rank = target_rank

        if pricing_tier == "CRITICAL_OVERCHARGE":
            bump_risk(2, f"Variance {variance_pct:.2f}% exceeds 40% FMV threshold")
        elif pricing_tier == "POTENTIAL_AUDIT":
            bump_risk(1, f"Variance {variance_pct:.2f}% is between 15% and 40% FMV")

        # NCCI PTP pair and modifier evaluation
        for ncci_finding in self.ncci_checker.evaluate_claim(claim, self.as_of):
            if ncci_finding.status == "BUNDLING_VIOLATION":
                bump_risk(2, ncci_finding.reason)
            elif ncci_finding.status == "MODIFIER_REQUIRED":
                bump_risk(1, ncci_finding.reason)

        # No Surprises Act (45 CFR Part 149): emergency or OON facility care with balance billing flag
        is_emergency = bool(claim.get("is_emergency", False))
        is_oon = bool(claim.get("out_of_network", False))
        balance_billed = bool(claim.get("balance_billed", False))
        if (is_emergency or is_oon) and balance_billed:
            bump_risk(2, "Potential No Surprises Act (45 CFR Part 149) balance billing violation")

        # 501(r) Financial Assistance Policy window check (240 days post-first billing statement)
        if claim.get("nonprofit_hospital") and claim.get("first_statement_date"):
            stmt_date = date.fromisoformat(str(claim["first_statement_date"]))
            fap_deadline = stmt_date + timedelta(days=240)
            if self.as_of <= fap_deadline:
                bump_risk(1, f"Within 240-day IRS 501(r) FAP application window (ends {fap_deadline.isoformat()})")

        # PA 4-year statute of limitations (42 Pa.C.S. § 5525(a)) from due/default date
        if claim.get("due_date"):
            due = date.fromisoformat(str(claim["due_date"]))
            sol_cutoff = add_years(due, PA_SOL_YEARS)
            if self.as_of >= sol_cutoff:
                bump_risk(2, f"Past 4-year PA SOL (42 Pa.C.S. § 5525(a)) cutoff {sol_cutoff.isoformat()}")
            elif (sol_cutoff - self.as_of).days <= 90:
                bump_risk(1, f"Approaching 4-year PA SOL cutoff {sol_cutoff.isoformat()} within 90 days")

        risk_map = {0: "GREEN", 1: "YELLOW", 2: "RED"}
        scrubbed = self.scrubber.scrub_record(claim)

        return AuditFinding(
            claim_id=claim_id,
            rating_area=rating_area,
            gpci_multiplier=gpci,
            cpt_code=cpt_code,
            billed_amount=billed_amount,
            fmv_benchmark=fmv_benchmark,
            variance_pct=variance_pct,
            pricing_tier=pricing_tier,
            risk_level=risk_map[risk_rank],
            reasons=reasons,
            scrubbed_fields=scrubbed,
        )
