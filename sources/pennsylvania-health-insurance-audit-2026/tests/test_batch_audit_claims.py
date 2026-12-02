from __future__ import annotations

import importlib.util
import io
import json
import shutil
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
BATCH_PATH = (
    REPO_ROOT
    / "sources/pennsylvania-health-insurance-audit-2026/src/batch_audit_claims.py"
)


def _load_batch_module(mod_name: str = "batch_audit_claims"):
    spec = importlib.util.spec_from_file_location(mod_name, BATCH_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load batch module from {BATCH_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestBatchAuditClaims(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="pa_batch_test_"))
        self.claims_dir = self.tmp_dir / "claims"
        self.claims_dir.mkdir(parents=True, exist_ok=True)
        self.pfs_file = self.tmp_dir / "pfs.csv"
        self.ncci_file = self.tmp_dir / "ncci.txt"

        self.pfs_file.write_text(
            "hcpcs,service_name,plain_summary,non_facility_rate,facility_rate,work_rvu,pe_non_fac_rvu,pe_fac_rvu,mp_rvu\n"
            "99214,Office visit,Follow-up visit,100.00,80.00,1.92,1.60,0.45,0.12\n",
            encoding="utf-8",
        )
        self.ncci_file.write_text(
            "Column_1\tColumn_2\tEffective_Date\tDeletion_Date\tModifier_Indicator\tPlain_Note\n",
            encoding="utf-8",
        )

        (self.claims_dir / "claim_01_pass.json").write_text(
            json.dumps({
                "claim_id": "CLM-PASS",
                "reason_code": "RA1",
                "is_facility": False,
                "lines": [
                    {
                        "line_id": 1,
                        "hcpcs": "99214",
                        "units": 1,
                        "billed_amount": "105.00",
                        "allowed_amount": "100.00",
                    }
                ],
            }),
            encoding="utf-8",
        )
        (self.claims_dir / "claim_02_overcharge.json").write_text(
            json.dumps({
                "claim_id": "CLM-OVER",
                "reason_code": "RA2",
                "is_facility": False,
                "lines": [
                    {
                        "line_id": 1,
                        "hcpcs": "99214",
                        "units": 1,
                        "billed_amount": "200.00",
                        "allowed_amount": "100.00",
                    }
                ],
            }),
            encoding="utf-8",
        )
        self.batch = _load_batch_module()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_run_batch_audit_aggregates_totals_and_tiers(self) -> None:
        report = self.batch.run_batch_audit(
            claims_dir=self.claims_dir,
            pfs_csv_path=self.pfs_file,
            ncci_path=self.ncci_file,
        )
        self.assertEqual(report["claims_audited"], 2)
        self.assertEqual(report["tier_counts"]["Pass"], 1)
        self.assertEqual(report["tier_counts"]["Critical Overcharge"], 1)
        self.assertEqual(report["totals"]["total_billed"], "305.00")
        self.assertEqual(report["totals"]["total_fmv"], "200.00")
        self.assertEqual(report["totals"]["total_overcharge_vs_fmv"], "105.00")

    def test_cli_main_writes_atomic_0600_summary(self) -> None:
        out_json = self.tmp_dir / "reports/batch_summary.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.batch.main([
                "--claims-dir", str(self.claims_dir),
                "--pfs", str(self.pfs_file),
                "--ncci", str(self.ncci_file),
                "--out", str(out_json),
            ])
        self.assertEqual(rc, 0)
        self.assertTrue(out_json.is_file())
        self.assertEqual(stat.S_IMODE(out_json.stat().st_mode), 0o600)
        self.assertIn("Audited 2 claims", buf.getvalue())

        loaded = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(loaded["claims_audited"], 2)


if __name__ == "__main__":
    unittest.main()
