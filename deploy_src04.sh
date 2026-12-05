#!/usr/bin/env bash
set -euo pipefail
umask 077

mkdir -p src fixtures tests
chmod 0700 src fixtures tests

cat << 'PYEOF' > src/schema.py
import hashlib
import hmac
import json
import os
from dataclasses import dataclass, field, asdict
from datetime import date
from enum import Enum, auto
from typing import Optional, Dict, Any

class ProviderType(Enum):
    NONPROFIT = auto()
    FORPROFIT = auto()
    GOVERNMENT = auto()
    UNKNOWN = auto()

class CollectorRole(Enum):
    ORIGINAL_CREDITOR = auto()
    THIRD_PARTY_COLLECTOR = auto()

class ClaimStatus(Enum):
    PENDING = auto()
    TIME_BARRED = auto()
    VIOLATION_FOUND = auto()
    COMPLIANT = auto()

class ReviewStatus(Enum):
    UNREVIEWED = auto()
    CONFIRMED_VIOLATION = auto()
    FALSE_POSITIVE = auto()
    ESCALATED_TO_COUNSEL = auto()

@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    patient_token: str
    provider_id: str
    provider_type: ProviderType
    date_of_service: date
    billed_amount: float
    paid_amount: float
    is_emergency: bool
    is_out_of_network: bool
    has_financial_assistance_applied: bool
    collector_role: CollectorRole = CollectorRole.ORIGINAL_CREDITOR
    last_payment_date: Optional[date] = None
    written_ack_date: Optional[date] = None
    collection_fee_added: float = 0.0
    contract_authorizes_fee: bool = False
    threatened_unlawful_action: bool = False
    disputed_in_writing: bool = False
    verification_provided: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        data = asdict(self)
        data["date_of_service"] = self.date_of_service.isoformat()
        data["last_payment_date"] = self.last_payment_date.isoformat() if self.last_payment_date else None
        data["written_ack_date"] = self.written_ack_date.isoformat() if self.written_ack_date else None
        data["provider_type"] = self.provider_type.name
        data["collector_role"] = self.collector_role.name
        return json.dumps(data)

class PIISanitizer:
    def __init__(self, salt: Optional[bytes] = None):
        resolved_salt = salt or os.environ.get("KEYSTONE_HMAC_SALT", "").encode("utf-8")
        if len(resolved_salt) < 16:
            raise ValueError("KEYSTONE_HMAC_SALT must be at least 16 bytes.")
        self._salt = resolved_salt

    def sanitize(self, value: str) -> str:
        if not value:
            return "NULL_TOKEN"
        return hmac.new(
            self._salt,
            msg=value.strip().lower().encode("utf-8"),
            digestmod=hashlib.sha256,
        ).hexdigest()
PYEOF

cat << 'PYEOF' > src/audit_engine.py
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
PYEOF

cat << 'JSON' > fixtures/fceua_track_b.json
{
    "claim_id": "FCEUA-TB-004",
    "pii": {
        "name": "Alice Vance",
        "ssn": "000-00-0004",
        "dob": "1988-09-12"
    },
    "provider_id": "PROV-PA-CLINIC",
    "provider_type": "FORPROFIT",
    "collector_role": "ORIGINAL_CREDITOR",
    "date_of_service": "2024-04-10",
    "billed_amount": 2400.00,
    "paid_amount": 1200.00,
    "is_emergency": false,
    "is_out_of_network": false,
    "has_financial_assistance_applied": false,
    "collection_fee_added": 450.00,
    "contract_authorizes_fee": false,
    "threatened_unlawful_action": true,
    "disputed_in_writing": true,
    "verification_provided": false
}
JSON

cat << 'PYEOF' > tests/test_audit_pipeline.py
import json
import os
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from src.schema import PIISanitizer, ClaimRecord, ProviderType, CollectorRole, ReviewStatus
from src.audit_engine import AuditEngine

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"

def _audit_single_fixture(args: tuple[str, bytes]) -> tuple[str, str, list[str], bool, ReviewStatus]:
    fname, salt = args
    sanitizer = PIISanitizer(salt)
    engine = AuditEngine()
    raw_data = json.loads((FIXTURES_DIR / fname).read_text(encoding="utf-8"))
    raw_ssn = raw_data["pii"]["ssn"]
    token = sanitizer.sanitize(raw_ssn)

    record = ClaimRecord(
        claim_id=raw_data["claim_id"],
        patient_token=token,
        provider_id=raw_data["provider_id"],
        provider_type=ProviderType[raw_data["provider_type"]],
        collector_role=CollectorRole[raw_data.get("collector_role", "ORIGINAL_CREDITOR")],
        date_of_service=date.fromisoformat(raw_data["date_of_service"]),
        billed_amount=raw_data["billed_amount"],
        paid_amount=raw_data["paid_amount"],
        is_emergency=raw_data["is_emergency"],
        is_out_of_network=raw_data["is_out_of_network"],
        has_financial_assistance_applied=raw_data["has_financial_assistance_applied"],
        collection_fee_added=raw_data.get("collection_fee_added", 0.0),
        contract_authorizes_fee=raw_data.get("contract_authorizes_fee", False),
        threatened_unlawful_action=raw_data.get("threatened_unlawful_action", False),
        disputed_in_writing=raw_data.get("disputed_in_writing", False),
        verification_provided=raw_data.get("verification_provided", True),
    )
    res = engine.audit_claim(record, as_of=date(2026, 12, 4))
    serialized = repr(res) + record.to_json()
    assert raw_ssn not in serialized
    assert len(token) == 64
    return (
        res.claim_id,
        res.status.name,
        [v.rule_id for v in res.violations],
        res.is_time_barred,
        res.review_status,
    )

def test_src04_parallel_audit_and_fceua_track_b():
    salt = os.urandom(32)
    fixture_files = sorted(f.name for f in FIXTURES_DIR.glob("*.json"))
    assert "fceua_track_b.json" in fixture_files

    with ProcessPoolExecutor(max_workers=2) as pool:
        results = dict(
            (cid, (status, rules, barred, rev))
            for cid, status, rules, barred, rev in pool.map(
                _audit_single_fixture, [(f, salt) for f in fixture_files]
            )
        )

    assert results["ZOMBIE-001"][2] == ["PA-SOL-01"]
    assert results["ZOMBIE-001"][3] is True
    assert "NSA-01" in results["NSA-TRAP-002"][1]
    assert "IRS-501r-01" in results["NP-GAP-003"][1]

    fceua_status, fceua_rules, fceua_barred, fceua_rev = results["FCEUA-TB-004"]
    assert fceua_status == "VIOLATION_FOUND"
    assert fceua_barred is False
    assert fceua_rev == ReviewStatus.UNREVIEWED
    assert set(fceua_rules) == {"FCEUA-FEE-01", "FCEUA-DECEPT-02", "FCEUA-VERIF-03"}

if __name__ == "__main__":
    test_src04_parallel_audit_and_fceua_track_b()
    print("[OK] SRC-04 FCEUA Track B + Parallel ProcessPool audit verified.")
PYEOF

chmod 0600 src/*.py fixtures/*.json tests/*.py
