"""Unit and CLI tests for EOBReconciler."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.eob_reconciler import (
    EOBReconciler,
    classify_variance_pct,
    format_eob_report_json,
    format_eob_report_jsonl,
)
from src.state_processors import StateProcessorProtocol


class TestEOBReconciler(unittest.TestCase):
    def setUp(self) -> None:
        scratch_root = os.environ.get("TMPDIR") or None
        self.scratch = Path(tempfile.mkdtemp(prefix="kh_eob_test_", dir=scratch_root))
        os.chmod(self.scratch, 0o700)
        self.db_path = self.scratch / "cpt_benchmarks.db"
        self._seed_db(self.db_path)

    def tearDown(self) -> None:
        shutil.rmtree(self.scratch, ignore_errors=True)

    @staticmethod
    def _seed_db(db_path: Path) -> None:
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                CREATE TABLE cpt_benchmarks (
                    cpt_code TEXT PRIMARY KEY,
                    description TEXT NOT NULL,
                    category TEXT NOT NULL,
                    median_charge REAL NOT NULL,
                    p75_charge REAL,
                    p90_charge REAL,
                    nsa_protected INTEGER DEFAULT 0,
                    source TEXT NOT NULL,
                    as_of TEXT NOT NULL
                )
                """
            )
            rows = [
                ("99213", "Office visit, moderate", "office_visit", 200.0, 250.0, 310.0, 0, "PA HCI 2026", "2026-06-30"),
                ("99284", "Emergency dept visit, high", "emergency", 500.0, 650.0, 800.0, 1, "CMS Open Payments 2025", "2025-12-31"),
            ]
            conn.executemany(
                "INSERT INTO cpt_benchmarks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    def test_variance_thresholds(self) -> None:
        self.assertEqual(classify_variance_pct(14.99), "pass")
        self.assertEqual(classify_variance_pct(15.0), "potential_audit")
        self.assertEqual(classify_variance_pct(40.0), "potential_audit")
        self.assertEqual(classify_variance_pct(40.01), "critical")

    def test_protocol_and_reconciliation_flags(self) -> None:
        reconciler = EOBReconciler(db_path=self.db_path)
        self.assertIsInstance(reconciler, StateProcessorProtocol)

        state = {
            "eob_lines": [
                {
                    "line_id": "L1",
                    "cpt_code": "99213",
                    "billed_amount": 210.0,
                    "eob_allowed_amount": 180.0,
                    "plan_paid_amount": 140.0,
                    "patient_cost_share": 40.0,
                },
                {
                    "line_id": "L2",
                    "cpt_code": "99284",
                    "billed_amount": 1200.0,
                    "eob_allowed_amount": 550.0,
                    "plan_paid_amount": 400.0,
                    "patient_cost_share": 600.0,
                    "is_emergency": True,
                },
            ]
        }

        updated = reconciler.process(state)
        summary = updated["eob_reconciliation"]
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["line_count"], 2)
        self.assertEqual(summary["counts"]["pass"], 1)
        self.assertEqual(summary["counts"]["critical"], 1)
        self.assertEqual(summary["totals"]["billed_amount"], 1410.0)
        self.assertEqual(summary["totals"]["eob_allowed_amount"], 730.0)
        self.assertIn("NSA_BALANCE_BILL_RISK", summary["lines"][1]["reason_codes"])
        self.assertIn("COST_SHARE_EXCEEDS_ALLOWED", summary["lines"][1]["reason_codes"])
        self.assertEqual(len(updated["warnings"]), 1)

    def test_deterministic_json_and_jsonl_formatters(self) -> None:
        reconciler = EOBReconciler(db_path=self.db_path)
        sample_a = [
            {
                "patient_cost_share": 40.0,
                "plan_paid_amount": 140.0,
                "eob_allowed_amount": 180.0,
                "billed_amount": 210.0,
                "cpt_code": "99213",
                "line_id": "L1",
            }
        ]
        sample_b = [
            {
                "line_id": "L1",
                "cpt_code": "99213",
                "billed_amount": 210.0,
                "eob_allowed_amount": 180.0,
                "plan_paid_amount": 140.0,
                "patient_cost_share": 40.0,
            }
        ]

        rep_a = reconciler.reconcile_lines(sample_a)
        rep_b = reconciler.reconcile_lines(sample_b)

        self.assertEqual(format_eob_report_json(rep_a), format_eob_report_json(rep_b))
        jsonl_out = format_eob_report_jsonl(rep_a, include_summary=True)
        lines = [json.loads(ln) for ln in jsonl_out.strip().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["record_type"], "summary")
        self.assertEqual(lines[1]["record_type"], "line")
        self.assertEqual(lines[1]["line_id"], "L1")

    def test_cli_jsonl_and_critical_exit_code(self) -> None:
        in_jsonl = self.scratch / "claims.jsonl"
        out_jsonl = self.scratch / "audit.jsonl"
        rows = [
            {
                "line_id": "L1",
                "cpt_code": "99213",
                "billed_amount": 210.0,
                "eob_allowed_amount": 180.0,
                "plan_paid_amount": 140.0,
                "patient_cost_share": 40.0,
            },
            {
                "line_id": "L2",
                "cpt_code": "99284",
                "billed_amount": 1200.0,
                "eob_allowed_amount": 550.0,
                "plan_paid_amount": 400.0,
                "patient_cost_share": 600.0,
                "is_emergency": True,
            },
        ]
        in_jsonl.write_text(
            chr(10).join(json.dumps(r) for r in rows) + chr(10),
            encoding="utf-8",
        )

        repo_root = Path(__file__).resolve().parents[1]
        env = {**os.environ, "PYTHONPATH": str(repo_root)}
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.eob_reconciler",
                "--input",
                str(in_jsonl),
                "--db",
                str(self.db_path),
                "--format",
                "jsonl",
                "--out",
                str(out_jsonl),
                "--fail-on-critical",
            ],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertTrue(out_jsonl.is_file())
        parsed_records = [json.loads(ln) for ln in out_jsonl.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(parsed_records), 3)
        self.assertEqual(parsed_records[0]["record_type"], "summary")
        self.assertFalse(parsed_records[0]["ok"])
        self.assertEqual(parsed_records[2]["flag"], "critical")


if __name__ == "__main__":
    unittest.main()
