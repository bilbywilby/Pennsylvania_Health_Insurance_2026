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
EXPORTER_PATH = (
    REPO_ROOT
    / "sources/pennsylvania-health-insurance-audit-2026/src/appeal_bundle_exporter.py"
)


def _load_exporter_module(mod_name: str = "appeal_bundle_exporter"):
    spec = importlib.util.spec_from_file_location(mod_name, EXPORTER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load exporter module from {EXPORTER_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


class TestAppealBundleExporter(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="pa_bundle_test_"))
        self.fixtures_dir = self.tmp_dir / "fixtures"
        self.fixtures_dir.mkdir(parents=True, exist_ok=True)
        for fname in ("sample_pfs.csv", "sample_ncci.txt", "sample_claim.json"):
            src = REPO_ROOT / "data/fixtures" / fname
            if src.is_file():
                shutil.copy2(src, self.fixtures_dir / fname)
        self.exporter = _load_exporter_module()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_export_appeal_bundle_from_fixtures(self) -> None:
        pfs_file = self.fixtures_dir / "sample_pfs.csv"
        ncci_file = self.fixtures_dir / "sample_ncci.txt"
        claim_file = self.fixtures_dir / "sample_claim.json"
        if not (pfs_file.is_file() and ncci_file.is_file() and claim_file.is_file()):
            self.skipTest("Sample fixtures not present in workspace")

        existing_bundle = REPO_ROOT / "addons/exports/appeal_bundle.json"
        out_bundle = self.tmp_dir / "exports/appeal_bundle.json"

        written = self.exporter.export_appeal_bundle(
            output_path=out_bundle,
            claim_path=claim_file,
            pfs_csv_path=pfs_file,
            ncci_path=ncci_file,
            existing_bundle_path=existing_bundle if existing_bundle.is_file() else None,
        )
        self.assertEqual(written, out_bundle.resolve())
        self.assertTrue(out_bundle.is_file())
        self.assertEqual(stat.S_IMODE(out_bundle.stat().st_mode), 0o600)

        data = json.loads(out_bundle.read_text(encoding="utf-8"))
        self.assertEqual(data["claim_id"], "CLM-PA-2027-0001")
        self.assertEqual(len(data["line_audits"]), 2)
        self.assertEqual(data["pricing_summary"]["claim_tier"], "Critical Overcharge")
        if existing_bundle.is_file():
            orig = json.loads(existing_bundle.read_text(encoding="utf-8"))
            self.assertEqual(data["issues"], orig.get("issues", []))

    def test_preserves_custom_issues_without_existing_file(self) -> None:
        pfs_file = self.tmp_dir / "pfs.csv"
        ncci_file = self.tmp_dir / "ncci.txt"
        claim_file = self.tmp_dir / "claim.json"
        prior_bundle = self.tmp_dir / "prior_bundle.json"

        pfs_file.write_text(
            "hcpcs,service_name,plain_summary,non_facility_rate,facility_rate,work_rvu,pe_non_fac_rvu,pe_fac_rvu,mp_rvu\n"
            "99214,Office visit,Follow-up visit,130.45,95.10,1.92,1.60,0.45,0.12\n",
            encoding="utf-8",
        )
        ncci_file.write_text(
            "Column_1\tColumn_2\tEffective_Date\tDeletion_Date\tModifier_Indicator\tPlain_Note\n"
            "45378\t99214\t20200101\t\t1\tBundling check\n",
            encoding="utf-8",
        )
        claim_file.write_text(
            json.dumps({
                "claim_id": "CLM-TEST-99",
                "reason_code": "RA3",
                "is_facility": False,
                "lines": [
                    {
                        "line_id": 1,
                        "hcpcs": "99214",
                        "units": 1,
                        "billed_amount": "130.45",
                        "allowed_amount": "130.45",
                    }
                ],
            }),
            encoding="utf-8",
        )
        prior_bundle.write_text(
            json.dumps({"issues": [{"id": "ISS-NSA-001", "status": "open"}]}),
            encoding="utf-8",
        )

        payload = self.exporter.build_appeal_bundle_payload(
            claim_path=claim_file,
            pfs_csv_path=pfs_file,
            ncci_path=ncci_file,
            existing_bundle_path=prior_bundle,
        )
        self.assertEqual(payload["pricing_summary"]["total_fmv"], "130.45")
        self.assertEqual(payload["pricing_summary"]["claim_tier"], "Pass")
        self.assertEqual(payload["issues"], [{"id": "ISS-NSA-001", "status": "open"}])

    def test_validate_appeal_bundle_payload_rejects_bad_schema(self) -> None:
        with self.assertRaises(ValueError):
            self.exporter.validate_appeal_bundle_payload({"claim_id": "X"})

        bad_money = {
            "claim_id": "X",
            "reason_code": "RA1",
            "is_facility": False,
            "pricing_summary": {
                "total_billed": "100",
                "total_allowed": "100.00",
                "total_fmv": "100.00",
                "total_overcharge_vs_fmv": "0.00",
                "claim_variance_pct": "0.00",
                "claim_tier": "Pass",
            },
            "line_audits": [],
            "issues": [],
        }
        with self.assertRaises(ValueError):
            self.exporter.validate_appeal_bundle_payload(bad_money)

    def test_cli_main_exports_bundle(self) -> None:
        pfs_file = self.tmp_dir / "pfs.csv"
        ncci_file = self.tmp_dir / "ncci.txt"
        claim_file = self.tmp_dir / "claim.json"
        out_file = self.tmp_dir / "cli_bundle.json"

        pfs_file.write_text(
            "hcpcs,service_name,plain_summary,non_facility_rate,facility_rate,work_rvu,pe_non_fac_rvu,pe_fac_rvu,mp_rvu\n"
            "99214,Office visit,Follow-up visit,100.00,80.00,1.92,1.60,0.45,0.12\n",
            encoding="utf-8",
        )
        ncci_file.write_text(
            "Column_1\tColumn_2\tEffective_Date\tDeletion_Date\tModifier_Indicator\tPlain_Note\n",
            encoding="utf-8",
        )
        claim_file.write_text(
            json.dumps({
                "claim_id": "CLM-CLI-1",
                "reason_code": "RA2",
                "is_facility": False,
                "lines": [
                    {
                        "line_id": 1,
                        "hcpcs": "99214",
                        "units": 1,
                        "billed_amount": "100.00",
                        "allowed_amount": "100.00",
                    }
                ],
            }),
            encoding="utf-8",
        )

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.exporter.main([
                "--claim", str(claim_file),
                "--pfs", str(pfs_file),
                "--ncci", str(ncci_file),
                "--out", str(out_file),
            ])
        self.assertEqual(rc, 0)
        self.assertTrue(out_file.is_file())
        self.assertIn("Exported appeal bundle", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
