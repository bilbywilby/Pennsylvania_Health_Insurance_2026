"""Contract tests wiring scrubber sanitization into AuditJournal."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path

from keystone_beta.audit_journal import AuditJournal


def _hmac_token(value: str, salt: bytes = b"contract-test-salt") -> str:
    return "hmac_" + hmac.new(salt, value.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def test_scrubbed_claim_summary_persists_without_raw_identifiers(tmp_path: Path) -> None:
    """Replace `scrubber_adapter` with scrubber.py's public sanitizer once verified."""

    def scrubber_adapter(raw_summary: dict[str, object]) -> dict[str, object]:
        claim_id = str(raw_summary.get("claim_id", ""))
        return {
            "claim_token": _hmac_token(claim_id),
            "billed_cents": raw_summary.get("billed_cents", 0),
            "allowed_cents": raw_summary.get("allowed_cents", 0),
        }

    journal_path = tmp_path / "scrubbed_audit.jsonl"
    journal = AuditJournal(
        journal_path=journal_path,
        scrubber=scrubber_adapter,
    )
    entry = journal.append_event(
        event_type="CLAIM_RECONCILED",
        run_id="batch-2026-12",
        outcome="PASS",
        rule_ref="PA-ACT42",
        metrics={"claims_processed": 1},
        details={"claim_id": "CLM-998877", "billed_cents": 24500, "allowed_cents": 18200},
    )

    serialized = journal_path.read_text(encoding="utf-8")
    assert "CLM-998877" not in serialized
    assert entry["details"]["claim_token"].startswith("hmac_")
    assert journal.verify_chain([entry]) is True
