"""Contract tests for AuditJournal using isolated tmp_path fixtures."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from keystone_beta.audit_journal import (
    AuditJournal,
    AuditJournalError,
    GENESIS_HASH,
)


def test_append_and_verify_hash_chain(tmp_path: Path) -> None:
    journal = AuditJournal(journal_path=tmp_path / "audit" / "events.jsonl")

    first = journal.append_event(
        event_type="CLAIM_AUDIT",
        run_id="run-001",
        outcome="PASS",
        rule_ref="NSA-2022",
        metrics={"line_items": 4, "variance_usd": 0.0},
        details={"cpt_codes": ["99214", "80053"]},
    )
    second = journal.append_event(
        event_type="FEE_SCHEDULE_CHECK",
        run_id="run-001",
        outcome="WARN",
        rule_ref="MPFS-PA-01",
        metrics={"over_fmv_count": 1},
        details={"locality": "01"},
    )

    assert first["prev_chain_hash"] == GENESIS_HASH
    assert second["prev_chain_hash"] == first["entry_hash"]
    assert len(first["entry_hash"]) == 64
    assert len(second["entry_hash"]) == 64

    events = journal.read_events()
    assert len(events) == 2
    assert events[0] == first
    assert events[1] == second
    assert journal.verify_chain() is True


def test_tamper_detection_fails_verification(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    journal = AuditJournal(journal_path=path)

    journal.append_event(event_type="GATE_STEP", run_id="run-002", outcome="PASS")
    journal.append_event(event_type="GATE_STEP", run_id="run-002", outcome="PASS")
    assert journal.verify_chain() is True

    lines = path.read_text(encoding="utf-8").splitlines()
    mutated = json.loads(lines[0])
    mutated["outcome"] = "FAIL"
    lines[0] = json.dumps(mutated)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert journal.verify_chain() is False


@pytest.mark.parametrize("forbidden_key", ["ssn", "dob", "patient_name", "member_id", "raw_text"])
def test_forbidden_pii_keys_are_rejected(tmp_path: Path, forbidden_key: str) -> None:
    journal = AuditJournal(journal_path=tmp_path / "events.jsonl")

    with pytest.raises(AuditJournalError, match="Forbidden PII/raw field"):
        journal.append_event(
            event_type="SCRUB_CHECK",
            run_id="run-003",
            outcome="FAIL",
            details={"nested": {forbidden_key: "REDACTED_OR_RAW"}},
        )

    assert not (tmp_path / "events.jsonl").exists()


def test_scrubber_callable_runs_before_persistence(tmp_path: Path) -> None:
    seen_inputs: list[dict[str, object]] = []

    def stub_scrubber(payload: dict[str, object]) -> dict[str, object]:
        seen_inputs.append(dict(payload))
        return {"hmac_claim_ref": "hmac_9f86d081884c7d65", "redacted_count": 2}

    journal = AuditJournal(
        journal_path=tmp_path / "events.jsonl",
        scrubber=stub_scrubber,
    )
    record = journal.append_event(
        event_type="SCRUB_SUMMARY",
        run_id="run-004",
        outcome="PASS",
        details={"note": "synthetic-note"},
    )

    assert len(seen_inputs) == 1
    assert record["details"] == {"hmac_claim_ref": "hmac_9f86d081884c7d65", "redacted_count": 2}
    assert journal.verify_chain() is True


def test_posix_permissions_and_clean_directory_state(tmp_path: Path) -> None:
    target_dir = tmp_path / "journal_dir"
    journal_file = target_dir / "audit.jsonl"
    journal = AuditJournal(journal_path=journal_file)

    journal.append_event(event_type="INIT", run_id="run-005", outcome="PASS")

    dir_mode = stat.S_IMODE(target_dir.stat().st_mode)
    file_mode = stat.S_IMODE(journal_file.stat().st_mode)
    assert dir_mode == 0o700
    assert file_mode == 0o600

    leftover_tmp = [p.name for p in target_dir.iterdir() if ".tmp." in p.name]
    assert leftover_tmp == []
