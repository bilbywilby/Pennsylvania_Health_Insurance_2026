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

    assert results["ZOMBIE-001"][1] == ["PA-SOL-01"]
    assert results["ZOMBIE-001"][2] is True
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
