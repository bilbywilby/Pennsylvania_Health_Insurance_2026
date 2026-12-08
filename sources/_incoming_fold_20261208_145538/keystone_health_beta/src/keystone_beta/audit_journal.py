"""Append-only, hash-chained audit journal for keystone_health_beta."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

GENESIS_HASH = "0" * 64
ALLOWED_OUTCOMES = frozenset({"PASS", "WARN", "FAIL", "SKIP"})
ALLOWED_TOP_KEYS = frozenset(
    {
        "timestamp_utc",
        "event_type",
        "run_id",
        "rule_ref",
        "outcome",
        "metrics",
        "details",
        "prev_chain_hash",
        "entry_hash",
    }
)
FORBIDDEN_KEYS = frozenset(
    {
        "ssn",
        "dob",
        "date_of_birth",
        "patient_name",
        "first_name",
        "last_name",
        "member_id",
        "policy_number",
        "address",
        "phone",
        "email",
        "raw_text",
    }
)

ScrubberFn = Callable[[dict[str, Any]], dict[str, Any]]


class AuditJournalError(ValueError):
    """Raised when an event violates schema or chain integrity rules."""


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _compute_entry_hash(record_without_hash: dict[str, Any]) -> str:
    digest = hashlib.sha256(_canonical_json(record_without_hash).encode("utf-8"))
    return digest.hexdigest()


def _reject_forbidden_keys(obj: Any) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_str = str(key)
            if key_str.lower() in FORBIDDEN_KEYS:
                raise AuditJournalError(f"Forbidden PII/raw field in audit payload: {key_str}")
            _reject_forbidden_keys(value)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _reject_forbidden_keys(item)


def _normalize_metrics(metrics: dict[str, Any] | None) -> dict[str, int | float | str | bool]:
    if not metrics:
        return {}
    cleaned: dict[str, int | float | str | bool] = {}
    for key, val in metrics.items():
        if not isinstance(key, str) or not key.strip():
            raise AuditJournalError("Metric keys must be non-empty strings")
        if isinstance(val, bool) or isinstance(val, (int, float, str)):
            cleaned[key] = val
        else:
            raise AuditJournalError(f"Unsupported metric value type for '{key}': {type(val).__name__}")
    return cleaned


@dataclass(frozen=True)
class AuditJournal:
    """Thread/process-safe JSONL journal with SHA-256 hash chaining."""

    journal_path: Path
    scrubber: ScrubberFn | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "journal_path", Path(self.journal_path))

    @property
    def lock_path(self) -> Path:
        return self.journal_path.with_name(f"{self.journal_path.name}.lock")

    def _ensure_parent_dir(self) -> None:
        parent = self.journal_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        os.chmod(parent, 0o700)

    def _write_file_0600(self, target: Path, content: str) -> None:
        tmp_path = target.with_name(f".{target.name}.tmp.{os.getpid()}")
        try:
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, content.encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, target)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self.journal_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        with self.journal_path.open("r", encoding="utf-8") as handle:
            for line_no, raw_line in enumerate(handle, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise AuditJournalError(f"Malformed JSON on line {line_no}") from exc
                if not isinstance(item, dict):
                    raise AuditJournalError(f"Non-object entry on line {line_no}")
                entries.append(item)
        return entries

    def append_event(
        self,
        *,
        event_type: str,
        run_id: str,
        outcome: str,
        rule_ref: str = "",
        metrics: dict[str, Any] | None = None,
        details: dict[str, Any] | None = None,
        timestamp_utc: str | None = None,
    ) -> dict[str, Any]:
        """Validate, optionally scrub, chain, and persist one audit record."""
        if not event_type or not event_type.strip():
            raise AuditJournalError("event_type is required")
        if not run_id or not run_id.strip():
            raise AuditJournalError("run_id is required")
        outcome_upper = outcome.upper()
        if outcome_upper not in ALLOWED_OUTCOMES:
            raise AuditJournalError(f"Invalid outcome: {outcome}")

        candidate_details: dict[str, Any] = dict(details or {})
        if self.scrubber is not None:
            candidate_details = self.scrubber(candidate_details)
            if not isinstance(candidate_details, dict):
                raise AuditJournalError("Scrubber must return a dict")

        _reject_forbidden_keys(candidate_details)
        normalized_metrics = _normalize_metrics(metrics)

        ts = timestamp_utc or datetime.now(timezone.utc).isoformat()
        self._ensure_parent_dir()

        lock_fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            try:
                existing = self._read_unlocked()
                prev_hash = existing[-1]["entry_hash"] if existing else GENESIS_HASH

                unsigned_record: dict[str, Any] = {
                    "timestamp_utc": ts,
                    "event_type": event_type.strip(),
                    "run_id": run_id.strip(),
                    "rule_ref": rule_ref.strip(),
                    "outcome": outcome_upper,
                    "metrics": normalized_metrics,
                    "details": candidate_details,
                    "prev_chain_hash": prev_hash,
                }
                entry_hash = _compute_entry_hash(unsigned_record)
                full_record = {**unsigned_record, "entry_hash": entry_hash}

                updated_lines = [_canonical_json(row) for row in existing]
                updated_lines.append(_canonical_json(full_record))
                self._write_file_0600(self.journal_path, "\n".join(updated_lines) + "\n")
                return full_record
            finally:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)

    def read_events(self) -> list[dict[str, Any]]:
        """Return all persisted journal events."""
        if not self.journal_path.exists():
            return []
        self._ensure_parent_dir()
        lock_fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_SH)
            try:
                return self._read_unlocked()
            finally:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)

    def verify_chain(self, entries: Iterable[dict[str, Any]] | None = None) -> bool:
        """Verify chronological hash linkage and entry digests."""
        records = list(entries) if entries is not None else self.read_events()
        expected_prev = GENESIS_HASH
        for record in records:
            if set(record.keys()) != ALLOWED_TOP_KEYS:
                return False
            if record["prev_chain_hash"] != expected_prev:
                return False
            stored_hash = record["entry_hash"]
            unsigned = {k: v for k, v in record.items() if k != "entry_hash"}
            if _compute_entry_hash(unsigned) != stored_hash:
                return False
            expected_prev = stored_hash
        return True
