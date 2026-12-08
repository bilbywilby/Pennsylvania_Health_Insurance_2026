"""Forensic pricing, NCCI PTP, NSA, and PA medical debt risk engine."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any


@dataclass
class Finding:
    claim_id: str
    risk_level: str
    pricing_tier: str
    variance_pct: float
    fmv: float
    billed: float
    reasons: list[str] = field(default_factory=list)
    ncci_finding: dict | None = None
    nsa_flag: bool = False
    disputed_balance: float = 0.0
    sol_cutoff: str | None = None
    sol_expired: bool = False
    fap_deadline: str | None = None
    moratorium_days: int | None = None
    moratorium_violation: bool = False
    track: str = "A"
    audited_at: str = ""

    def to_record(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "claim_id": self.claim_id,
            "risk_level": self.risk_level,
            "pricing_tier": self.pricing_tier,
            "variance_pct": self.variance_pct,
            "fmv": self.fmv,
            "billed": self.billed,
            "reasons": self.reasons,
            "nsa_flag": self.nsa_flag,
            "track": self.track,
        }
        if self.disputed_balance:
            d["disputed_balance"] = self.disputed_balance
        if self.sol_cutoff:
            d["sol_cutoff"] = self.sol_cutoff
        if self.sol_expired:
            d["sol_expired"] = True
        if self.fap_deadline:
            d["fap_deadline"] = self.fap_deadline
        if self.moratorium_days is not None:
            d["moratorium_days"] = self.moratorium_days
        if self.moratorium_violation:
            d["moratorium_violation"] = True
        if self.ncci_finding:
            d["ncci_finding"] = self.ncci_finding
        return d


def add_years_exact(d: date, years: int) -> date:
    y = d.year + years
    if d.month == 2 and d.day == 29:
        if (y % 4 == 0 and y % 100 != 0) or (y % 400 == 0):
            return date(y, 2, 29)
        return date(y, 2, 28)
    return date(y, d.month, d.day)


def _parse_date(val):
    if val is None:
        return None
    if isinstance(val, date):
        return val
    try:
        return date.fromisoformat(str(val))
    except (ValueError, TypeError):
        return None


def evaluate(
    claim: dict[str, Any],
    fmv: float,
    billed: float,
    ncci_rules: list[dict] | None = None,
    breach_date: date | None = None,
    first_bill_date: date | None = None,
    eca_date: date | None = None,
    fap_applied: bool = False,
    track: str = "A",
) -> Finding:
    reasons: list[str] = []
    risk_rank = 0

    def bump(rank: int, reason: str) -> None:
        nonlocal risk_rank
        if rank > risk_rank:
            risk_rank = rank
        reasons.append(reason)

    variance_pct = ((billed - fmv) / fmv * 100) if fmv > 0 else 0.0
    if variance_pct > 40:
        bump(2, f"Variance {variance_pct:.2f}% exceeds 40% FMV threshold")
    elif variance_pct > 15:
        bump(1, f"Variance {variance_pct:.2f}% between 15-40% FMV")

    ncci_finding = None
    if ncci_rules:
        for rule in ncci_rules:
            if rule.get("cpt") == claim.get("cpt_code"):
                ncci_finding = rule
                if rule.get("severity") == "error":
                    bump(2, rule.get("reason", "NCCI PTP error"))
                else:
                    bump(1, rule.get("reason", "NCCI PTP warn"))
                break

    nsa_flag = False
    disputed_balance = 0.0
    if claim.get("nsa_applicable"):
        nsa_flag = True
        allowed = claim.get("allowed_amount", fmv)
        demanded = claim.get("demanded_amount", 0.0)
        if demanded > 0:
            disputed_balance = demanded
        else:
            disputed_balance = round(billed - allowed, 2)
        if disputed_balance >= 1.00:
            bump(2, f"NSA balance billing: ${disputed_balance:.2f} disputed")

    sol_cutoff = None
    sol_expired = False
    if breach_date:
        sol_cutoff = add_years_exact(breach_date, 4).isoformat()
        if date.today() > add_years_exact(breach_date, 4):
            sol_expired = True
            bump(2, f"Past 4yr PA SOL ({sol_cutoff})")
        elif (add_years_exact(breach_date, 4) - date.today()).days <= 90:
            bump(1, f"Approaching PA SOL ({sol_cutoff}) within 90d")

    moratorium_days = None
    moratorium_violation = False
    fap_deadline = None
    if first_bill_date and eca_date:
        moratorium_days = (eca_date - first_bill_date).days
        if not fap_applied and moratorium_days < 120:
            moratorium_violation = True
            bump(2, f"ECA at day {moratorium_days} < 120d moratorium")
        fap_deadline = (first_bill_date + timedelta(days=240)).isoformat()

    risk_map = {0: "GREEN", 1: "YELLOW", 2: "RED"}
    tier = "ELEVATED" if variance_pct > 15 else "STANDARD"

    return Finding(
        claim_id=claim.get("claim_id", "UNKNOWN"),
        risk_level=risk_map[risk_rank],
        pricing_tier=tier,
        variance_pct=round(variance_pct, 2),
        fmv=fmv,
        billed=billed,
        reasons=reasons,
        ncci_finding=ncci_finding,
        nsa_flag=nsa_flag,
        disputed_balance=disputed_balance,
        sol_cutoff=sol_cutoff,
        sol_expired=sol_expired,
        fap_deadline=fap_deadline,
        moratorium_days=moratorium_days,
        moratorium_violation=moratorium_violation,
        track=track,
    )


from dataclasses import asdict as _asdict

PA_RATING_AREA_GPCI: dict[str, float] = {
    "RA1": 0.96, "RA2": 0.97, "RA3": 0.99, "RA4": 1.00, "RA5": 1.01,
    "RA6": 0.98, "RA7": 1.04, "RA8": 1.02, "RA9": 1.03,
}


@dataclass(frozen=True)
class AuditFinding:
    """Priced-claim result (MPFS x GPCI path used by `kh audit`, report, TUI)."""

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
        return _asdict(self)

    to_record = to_dict


class MissingRateError(KeyError):
    """No MPFS base rate for a claim's CPT code (KeyError subclass for compatibility)."""

    def __init__(self, cpt_code: str):
        super().__init__(f"Missing MPFS base rate for CPT {cpt_code}")
        self.cpt_code = cpt_code

    def __str__(self) -> str:
        return str(self.args[0])


class KeystoneForensicAuditor:
    """Facade; the type of the 2nd argument selects the path.

    audit_claim(claim, {cpt: base_rate})        -> AuditFinding (priced path)
    audit_claim(claim, fmv=float, billed=float) -> Finding      (evaluate path)
    """

    def __init__(
        self,
        ncci_rules: list[dict] | None = None,
        *,
        as_of: date | None = None,
        ncci_checker: Any = None,
        scrubber: Any = None,
    ):
        self._ncci_rules = ncci_rules or []
        self.as_of = as_of or date.today()
        self.ncci_checker = ncci_checker
        self.scrubber = scrubber

    @staticmethod
    def get_gpci(rating_area: str) -> float:
        code = rating_area.strip().upper()
        if code not in PA_RATING_AREA_GPCI:
            raise ValueError(f"Unsupported PA rating area: {rating_area}")
        return PA_RATING_AREA_GPCI[code]

    RATE_KEYS = (
        "base_rate", "mpfs_base_rate", "fmv_base_rate",
        "allowed_amount", "rate", "amount", "value",
    )

    @staticmethod
    def _rate_table(raw):
        """Unwrap {"_provenance": ..., "rates": {...}} files; pass flat maps through."""
        inner = raw.get("rates")
        return inner if isinstance(inner, dict) else raw

    @classmethod
    def _scalar_rate(cls, entry, cpt):
        if isinstance(entry, (int, float)) and not isinstance(entry, bool):
            return float(entry)
        if isinstance(entry, dict):
            for key in cls.RATE_KEYS:
                val = entry.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    return float(val)
        raise ValueError(f"No numeric base rate for CPT {cpt}: {entry!r}")

    @staticmethod
    def compute_fmv(base_rate: float, modifier: float, gpci: float) -> float:
        if base_rate < 0 or modifier <= 0 or gpci <= 0:
            raise ValueError("base_rate must be >= 0 and modifier/gpci must be > 0")
        return round(base_rate * modifier * gpci, 2)

    @staticmethod
    def classify_variance(variance_pct: float) -> str:
        if variance_pct > 40.0:
            return "CRITICAL_OVERCHARGE"
        if variance_pct >= 15.0:
            return "POTENTIAL_AUDIT"
        return "PASS"

    def _audit_priced(self, claim: dict, mpfs_base_rates: dict) -> AuditFinding:
        if self.ncci_checker is None:
            from keystone_beta.ncci import NCCIPTPChecker
            self.ncci_checker = NCCIPTPChecker()
        if self.scrubber is None:
            from keystone_beta.scrubber import PIIScrubber
            self.scrubber = PIIScrubber()

        claim_id = str(claim["claim_id"])
        rating_area = str(claim.get("rating_area", "RA4")).upper()
        gpci = self.get_gpci(rating_area)
        cpt_code = str(claim["cpt_code"]).strip()
        modifier = float(claim.get("modifier_factor", 1.0))
        billed_amount = round(float(claim["billed_amount"]), 2)
        mpfs_base_rates = self._rate_table(mpfs_base_rates)

        if cpt_code not in mpfs_base_rates:
            raise MissingRateError(cpt_code)

        fmv_benchmark = self.compute_fmv(self._scalar_rate(mpfs_base_rates[cpt_code], cpt_code), modifier, gpci)
        variance_pct = (
            round(((billed_amount - fmv_benchmark) / fmv_benchmark) * 100.0, 2)
            if fmv_benchmark > 0
            else 0.0
        )
        pricing_tier = self.classify_variance(variance_pct)

        reasons: list[str] = []
        risk_rank = 0  # 0 GREEN, 1 YELLOW, 2 RED

        def bump_risk(target_rank: int, reason: str) -> None:
            nonlocal risk_rank
            reasons.append(reason)
            if target_rank > risk_rank:
                risk_rank = target_rank

        if pricing_tier == "CRITICAL_OVERCHARGE":
            bump_risk(2, f"Variance {variance_pct:.2f}% exceeds 40% FMV threshold")
        elif pricing_tier == "POTENTIAL_AUDIT":
            bump_risk(1, f"Variance {variance_pct:.2f}% is between 15% and 40% FMV")

        for edit in self.ncci_checker.evaluate_claim(claim, self.as_of):
            if edit.status == "BUNDLING_VIOLATION":
                bump_risk(2, edit.reason)
            elif edit.status == "MODIFIER_REQUIRED":
                bump_risk(1, edit.reason)

        is_emergency = bool(claim.get("is_emergency", False))
        is_oon = bool(claim.get("out_of_network", False))
        if (is_emergency or is_oon) and bool(claim.get("balance_billed", False)):
            bump_risk(2, "Potential No Surprises Act (45 CFR Part 149) balance billing violation")

        if claim.get("nonprofit_hospital") and claim.get("first_statement_date"):
            stmt_date = date.fromisoformat(str(claim["first_statement_date"]))
            fap_deadline = stmt_date + timedelta(days=240)
            if self.as_of <= fap_deadline:
                bump_risk(1, f"Within 240-day IRS 501(r) FAP application window (ends {fap_deadline.isoformat()})")

        if claim.get("due_date"):
            due = date.fromisoformat(str(claim["due_date"]))
            sol_cutoff = add_years(due, PA_SOL_YEARS)
            if self.as_of >= sol_cutoff:
                bump_risk(2, f"Past 4-year PA SOL (42 Pa.C.S. § 5525(a)) cutoff {sol_cutoff.isoformat()}")
            elif (sol_cutoff - self.as_of).days <= 90:
                bump_risk(1, f"Approaching 4-year PA SOL cutoff {sol_cutoff.isoformat()} within 90 days")

        return AuditFinding(
            claim_id=claim_id,
            rating_area=rating_area,
            gpci_multiplier=gpci,
            cpt_code=cpt_code,
            billed_amount=billed_amount,
            fmv_benchmark=fmv_benchmark,
            variance_pct=variance_pct,
            pricing_tier=pricing_tier,
            risk_level={0: "GREEN", 1: "YELLOW", 2: "RED"}[risk_rank],
            reasons=reasons,
            scrubbed_fields=self.scrubber.scrub_record(claim),
        )

    def audit_claim(self, claim: dict, fmv: float | dict = 0.0,
                    billed: float = 0.0, **kw) -> Finding | AuditFinding:
        if isinstance(fmv, dict):
            return self._audit_priced(claim, fmv)
        if fmv == 0.0 and "fmv" in claim:
            fmv = float(claim["fmv"])
        if fmv == 0.0 and "allowed_amount" in claim:
            fmv = float(claim["allowed_amount"])
        if billed == 0.0 and "billed" in claim:
            billed = float(claim["billed"])
        if billed == 0.0 and "billed_amount" in claim:
            billed = float(claim["billed_amount"])
        return evaluate(
            claim, fmv, billed,
            ncci_rules=self._ncci_rules,
            breach_date=_parse_date(
                claim.get("breach_date") or kw.get("breach_date")),
            first_bill_date=_parse_date(
                claim.get("first_bill_date") or kw.get("first_bill_date")),
            eca_date=_parse_date(
                claim.get("eca_date") or kw.get("eca_date")),
            fap_applied=claim.get(
                "fap_applied", kw.get("fap_applied", False)),
            track=claim.get("track", kw.get("track", "A")),
        )

    audit = audit_claim
    evaluate = audit_claim
    classify = audit_claim
    run = audit_claim

PA_SOL_YEARS = 4


def add_years(d: date, years: int = PA_SOL_YEARS) -> date:
    return add_years_exact(d, years)
