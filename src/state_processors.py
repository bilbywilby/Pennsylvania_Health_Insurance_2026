"""StateProcessorProtocol implementations for bundle integrity and benchmark freshness."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    _HAS_CRYPTOGRAPHY = True
except ImportError:  # pragma: no cover
    InvalidSignature = Exception  # type: ignore[assignment,misc]
    Ed25519PublicKey = None  # type: ignore[assignment,misc]
    _HAS_CRYPTOGRAPHY = False


@runtime_checkable
class StateProcessorProtocol(Protocol):
    """Protocol for pipeline state processors in keystone_health."""

    def process(self, state: dict[str, Any]) -> dict[str, Any]:
        """Transform or annotate pipeline state and return updated state."""
        ...


def canonicalize_bundle(bundle: dict[str, Any]) -> bytes:
    """Serialize bundle dictionary deterministically to UTF-8 JSON bytes."""
    return json.dumps(
        bundle,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _parse_iso_date(raw: str) -> date:
    text = raw.strip()
    if len(text) == 10:
        return date.fromisoformat(text)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(timezone.utc).date()


@dataclass
class BundleIntegrityChecker:
    """Validates bundle.json content_hash and Ed25519 signature against a pinned public key."""

    bundle_path: Path
    sig_path: Path
    pub_key_path: Path
    require_ed25519: bool = True
    state_key: str = "bundle_integrity"

    def verify_bundle(self) -> dict[str, Any]:
        for label, path in (
            ("bundle", self.bundle_path),
            ("signature", self.sig_path),
            ("public_key", self.pub_key_path),
        ):
            if not path.is_file():
                return {
                    "ok": False,
                    "status": "missing_artifact",
                    "reason": f"Missing {label} file: {path}",
                    "crypto_backend": "ed25519" if _HAS_CRYPTOGRAPHY else "unavailable",
                }

        try:
            bundle_obj = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {
                "ok": False,
                "status": "invalid_bundle_json",
                "reason": f"Failed to parse bundle JSON: {exc}",
                "crypto_backend": "ed25519" if _HAS_CRYPTOGRAPHY else "unavailable",
            }

        if not isinstance(bundle_obj, dict):
            return {
                "ok": False,
                "status": "invalid_bundle_schema",
                "reason": "Bundle root must be a JSON object",
                "crypto_backend": "ed25519" if _HAS_CRYPTOGRAPHY else "unavailable",
            }

        canonical_payload = canonicalize_bundle(bundle_obj)
        hash_target = dict(bundle_obj)
        hash_target["content_hash"] = ""
        expected_hash = str(bundle_obj.get("content_hash", ""))
        actual_hash = "sha256:" + hashlib.sha256(canonicalize_bundle(hash_target)).hexdigest()
        if not expected_hash or expected_hash != actual_hash:
            return {
                "ok": False,
                "status": "content_hash_mismatch",
                "reason": f"Expected {expected_hash!r}, computed {actual_hash!r}",
                "actual_hash": actual_hash,
                "crypto_backend": "ed25519" if _HAS_CRYPTOGRAPHY else "unavailable",
            }

        try:
            sig_bytes = base64.b64decode(self.sig_path.read_text(encoding="utf-8").strip(), validate=True)
            pub_bytes = base64.b64decode(self.pub_key_path.read_text(encoding="utf-8").strip(), validate=True)
        except (OSError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
            return {
                "ok": False,
                "status": "malformed_key_or_sig",
                "reason": f"Base64 decode failed: {exc}",
                "actual_hash": actual_hash,
                "crypto_backend": "ed25519" if _HAS_CRYPTOGRAPHY else "unavailable",
            }

        if not _HAS_CRYPTOGRAPHY:
            ok = not self.require_ed25519
            return {
                "ok": ok,
                "status": "crypto_unavailable" if not ok else "hash_only_unverified",
                "reason": "cryptography package not installed for Ed25519 verification",
                "bundle_id": bundle_obj.get("bundle_id"),
                "actual_hash": actual_hash,
                "crypto_backend": "unavailable",
            }

        try:
            pub_key = Ed25519PublicKey.from_public_bytes(pub_bytes)
            pub_key.verify(sig_bytes, canonical_payload)
        except (InvalidSignature, ValueError) as exc:
            return {
                "ok": False,
                "status": "signature_mismatch",
                "reason": f"Ed25519 signature check failed: {exc}",
                "bundle_id": bundle_obj.get("bundle_id"),
                "actual_hash": actual_hash,
                "crypto_backend": "ed25519",
            }

        return {
            "ok": True,
            "status": "verified",
            "reason": "Bundle hash and Ed25519 signature verified",
            "bundle_id": bundle_obj.get("bundle_id"),
            "actual_hash": actual_hash,
            "crypto_backend": "ed25519",
        }

    def process(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = dict(state)
        result = self.verify_bundle()
        next_state[self.state_key] = result
        warnings = list(next_state.get("warnings", []))
        errors = list(next_state.get("errors", []))
        if not result["ok"]:
            errors.append(f"{self.state_key}:{result['status']}: {result['reason']}")
        next_state["warnings"] = warnings
        next_state["errors"] = errors
        return next_state


@dataclass
class BenchmarkFreshnessChecker:
    """Checks CPT/HCPCS benchmark rows in SQLite for staleness older than max_age_days."""

    db_path: Path
    max_age_days: int = 180
    as_of_date: date | None = None
    state_key: str = "benchmark_freshness"
    stale_codes: list[str] = field(default_factory=list)

    def _reference_date(self, state: dict[str, Any] | None = None) -> date:
        if self.as_of_date is not None:
            return self.as_of_date
        if state and isinstance(state.get("as_of_date"), str):
            return _parse_iso_date(state["as_of_date"])
        return datetime.now(timezone.utc).date()

    def check_freshness(self, ref_date: date | None = None) -> dict[str, Any]:
        today = ref_date or self._reference_date()
        if not self.db_path.is_file():
            return {
                "ok": False,
                "status": "missing_db",
                "reason": f"Benchmark database not found: {self.db_path}",
                "max_age_days": self.max_age_days,
                "as_of_date": today.isoformat(),
                "stale_rows": [],
                "total_rows": 0,
            }

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT cpt_code, as_of, source FROM cpt_benchmarks ORDER BY cpt_code"
            ).fetchall()
        except sqlite3.Error as exc:
            return {
                "ok": False,
                "status": "db_query_error",
                "reason": f"Failed querying cpt_benchmarks: {exc}",
                "max_age_days": self.max_age_days,
                "as_of_date": today.isoformat(),
                "stale_rows": [],
                "total_rows": 0,
            }
        finally:
            conn.close()

        stale_rows: list[dict[str, Any]] = []
        invalid_dates: list[dict[str, Any]] = []
        for row in rows:
            code = str(row["cpt_code"])
            raw_as_of = str(row["as_of"] or "")
            try:
                row_date = _parse_iso_date(raw_as_of)
                age_days = (today - row_date).days
                if age_days > self.max_age_days:
                    stale_rows.append(
                        {
                            "cpt_code": code,
                            "as_of": raw_as_of,
                            "age_days": age_days,
                            "source": row["source"],
                        }
                    )
            except ValueError:
                invalid_dates.append({"cpt_code": code, "as_of": raw_as_of})

        is_stale = bool(stale_rows or invalid_dates)
        return {
            "ok": not is_stale,
            "status": "stale" if is_stale else "fresh",
            "reason": (
                f"{len(stale_rows)} stale benchmark row(s) older than {self.max_age_days} days"
                if stale_rows
                else (
                    f"{len(invalid_dates)} invalid as_of date row(s)"
                    if invalid_dates
                    else f"All {len(rows)} benchmark rows within {self.max_age_days} days"
                )
            ),
            "max_age_days": self.max_age_days,
            "as_of_date": today.isoformat(),
            "total_rows": len(rows),
            "stale_rows": stale_rows,
            "invalid_dates": invalid_dates,
        }

    def process(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = dict(state)
        ref_date = self._reference_date(next_state)
        result = self.check_freshness(ref_date=ref_date)
        next_state[self.state_key] = result
        warnings = list(next_state.get("warnings", []))
        if not result["ok"]:
            warnings.append(f"{self.state_key}:{result['status']}: {result['reason']}")
        next_state["warnings"] = warnings
        return next_state
