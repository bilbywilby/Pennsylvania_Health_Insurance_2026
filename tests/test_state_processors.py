"""Unit tests for state processors and StateProcessorProtocol compliance."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.state_processors import (
    BenchmarkFreshnessChecker,
    BundleIntegrityChecker,
    StateProcessorProtocol,
    canonicalize_bundle,
)

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    _HAS_CRYPTOGRAPHY = True
except ImportError:  # pragma: no cover
    Ed25519PrivateKey = None  # type: ignore[assignment,misc]
    _HAS_CRYPTOGRAPHY = False


class TestStateProcessors(unittest.TestCase):
    def setUp(self) -> None:
        scratch_root = os.environ.get("TMPDIR") or None
        self.scratch = Path(tempfile.mkdtemp(prefix="kh_proc_test_", dir=scratch_root))
        os.chmod(self.scratch, 0o700)

    def tearDown(self) -> None:
        shutil.rmtree(self.scratch, ignore_errors=True)

    def _create_signed_bundle(self, tamper_payload: bool = False) -> tuple[Path, Path, Path]:
        bundle_dir = self.scratch / "bundle"
        bundle_dir.mkdir(parents=True, exist_ok=True)
        bundle_path = bundle_dir / "bundle.json"
        sig_path = bundle_dir / "bundle.sig"
        pub_path = bundle_dir / "publisher.pub"

        payload_obj: dict[str, object] = {
            "schema_version": "1.0",
            "bundle_id": "keystone-pa-2026.12",
            "content_hash": "",
            "statutes": [{"id": "pa-act-252-2023-s5"}],
        }
        digest = "sha256:" + hashlib.sha256(canonicalize_bundle(payload_obj)).hexdigest()
        payload_obj["content_hash"] = digest
        if tamper_payload:
            payload_obj["bundle_id"] = "keystone-pa-tampered"

        canonical_bytes = canonicalize_bundle(payload_obj)
        bundle_path.write_text(json.dumps(payload_obj, indent=2), encoding="utf-8")

        if _HAS_CRYPTOGRAPHY:
            priv = Ed25519PrivateKey.generate()
            pub = priv.public_key()
            sig_b64 = base64.b64encode(priv.sign(canonical_bytes)).decode("ascii")
            pub_b64 = base64.b64encode(pub.public_bytes_raw()).decode("ascii")
        else:
            sig_b64 = base64.b64encode(b"0" * 64).decode("ascii")
            pub_b64 = base64.b64encode(b"1" * 32).decode("ascii")

        sig_path.write_text(sig_b64 + "\n", encoding="utf-8")
        pub_path.write_text(pub_b64 + "\n", encoding="utf-8")
        return bundle_path, sig_path, pub_path

    def _create_benchmarks_db(self, rows: list[tuple[str, str, str]]) -> Path:
        db_path = self.scratch / "cpt_benchmarks.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                CREATE TABLE cpt_benchmarks (
                    cpt_code TEXT PRIMARY KEY,
                    median_charge REAL NOT NULL,
                    source TEXT NOT NULL,
                    as_of TEXT NOT NULL
                )
                """
            )
            for code, as_of, source in rows:
                conn.execute(
                    "INSERT INTO cpt_benchmarks (cpt_code, median_charge, source, as_of) VALUES (?, ?, ?, ?)",
                    (code, 250.0, source, as_of),
                )
            conn.commit()
        finally:
            conn.close()
        return db_path

    def test_protocol_compliance(self) -> None:
        bundle_path, sig_path, pub_path = self._create_signed_bundle()
        db_path = self._create_benchmarks_db([("99213", "2026-10-01", "PA HCI 2026")])

        bundle_proc = BundleIntegrityChecker(bundle_path, sig_path, pub_path)
        fresh_proc = BenchmarkFreshnessChecker(db_path=db_path, max_age_days=180)

        self.assertIsInstance(bundle_proc, StateProcessorProtocol)
        self.assertIsInstance(fresh_proc, StateProcessorProtocol)

    @unittest.skipUnless(_HAS_CRYPTOGRAPHY, "cryptography package not installed")
    def test_bundle_integrity_checker_valid_and_tampered(self) -> None:
        bundle_path, sig_path, pub_path = self._create_signed_bundle(tamper_payload=False)
        checker = BundleIntegrityChecker(bundle_path, sig_path, pub_path)

        ok_state = checker.process({"cycle": 1})
        self.assertTrue(ok_state["bundle_integrity"]["ok"])
        self.assertEqual(ok_state["bundle_integrity"]["status"], "verified")
        self.assertEqual(ok_state["errors"], [])

        bad_bundle, bad_sig, bad_pub = self._create_signed_bundle(tamper_payload=True)
        bad_checker = BundleIntegrityChecker(bad_bundle, bad_sig, bad_pub)
        bad_state = bad_checker.process({"cycle": 2})
        self.assertFalse(bad_state["bundle_integrity"]["ok"])
        self.assertEqual(bad_state["bundle_integrity"]["status"], "content_hash_mismatch")
        self.assertEqual(len(bad_state["errors"]), 1)

    def test_benchmark_freshness_checker_thresholds(self) -> None:
        db_path = self._create_benchmarks_db(
            [
                ("99213", "2026-09-01", "PA HCI 2026"),
                ("99284", "2025-12-31", "CMS Open Payments 2025"),
            ]
        )
        checker = BenchmarkFreshnessChecker(
            db_path=db_path,
            max_age_days=180,
            as_of_date=date(2026, 12, 8),
        )
        state = checker.process({"cycle": 1})
        info = state["benchmark_freshness"]

        self.assertFalse(info["ok"])
        self.assertEqual(info["status"], "stale")
        self.assertEqual(info["total_rows"], 2)
        self.assertEqual([r["cpt_code"] for r in info["stale_rows"]], ["99284"])
        self.assertEqual(len(state["warnings"]), 1)


if __name__ == "__main__":
    unittest.main()
