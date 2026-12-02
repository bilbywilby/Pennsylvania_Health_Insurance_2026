from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = (
    REPO_ROOT
    / "sources/pennsylvania-health-insurance-audit-2026/src/forensic_pricing_auditor.py"
)


def _load_auditor_module(mod_name: str = "forensic_pricing_auditor"):
    spec = importlib.util.spec_from_file_location(mod_name, MODULE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec from {MODULE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestForensicPricingAuditor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="pa_audit_fixture_"))
        fixtures_src = REPO_ROOT / "data/fixtures"
        self.fixtures_copy = self.tmp_dir / "fixtures"
        self.fixtures_copy.mkdir(parents=True, exist_ok=True)
        for name in ("sample_pfs.csv", "sample_ncci.txt", "sample_claim.json"):
            src_file = fixtures_src / name
            if src_file.is_file():
                shutil.copy2(src_file, self.fixtures_copy / name)
        self.auditor = _load_auditor_module()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_fmv_and_variance_thresholds(self) -> None:
        fmv = self.auditor.calculate_fmv(Decimal("130.45"), modifier=Decimal("1.0000"), units=1)
        self.assertEqual(fmv, Decimal("130.45"))

        low_pct = self.auditor.compute_variance_pct(Decimal("140.00"), Decimal("130.45"))
        self.assertEqual(self.auditor.classify_variance_tier(low_pct), "Pass")

        mid_pct = self.auditor.compute_variance_pct(Decimal("156.54"), Decimal("130.45"))
        self.assertEqual(self.auditor.classify_variance_tier(mid_pct), "Potential Audit")

        high_pct = self.auditor.compute_variance_pct(Decimal("490.00"), Decimal("215.00"))
        self.assertEqual(self.auditor.classify_variance_tier(high_pct), "Critical Overcharge")

    def test_sample_fixtures_end_to_end(self) -> None:
        pfs_file = self.fixtures_copy / "sample_pfs.csv"
        ncci_file = self.fixtures_copy / "sample_ncci.txt"
        claim_file = self.fixtures_copy / "sample_claim.json"
        if not (pfs_file.is_file() and ncci_file.is_file() and claim_file.is_file()):
            self.skipTest("Sample fixtures not present in workspace")

        pfs_table = self.auditor.load_pfs_csv(pfs_file)
        ncci_rules = self.auditor.load_ncci_rules(ncci_file)
        claim = self.auditor.load_claim_json(claim_file)

        findings = self.auditor.audit_claim_payload(claim, pfs_table, ncci_rules)
        self.assertEqual(len(findings), 2)
        self.assertEqual(findings[0].hcpcs, "99214")
        self.assertEqual(findings[0].tier, "Critical Overcharge")
        self.assertEqual(findings[1].hcpcs, "72148")
        self.assertEqual(findings[1].tier, "Critical Overcharge")

    def test_bundling_flag_and_invalid_inputs(self) -> None:
        rules = [
            self.auditor.NcciPairingRule(
                column_1="45378",
                column_2="99214",
                effective_date="20200101",
                deletion_date="",
                modifier_indicator="1",
                plain_note="Check modifier justification",
            )
        ]
        flags = self.auditor.find_active_bundling_flags(["45378", "99214"], rules)
        self.assertEqual(len(flags), 1)
        self.assertIn("45378+99214", flags[0])

        with self.assertRaises(ValueError):
            self.auditor.calculate_fmv(Decimal("-1.00"))
        with self.assertRaises(ValueError):
            self.auditor.compute_variance_pct(Decimal("100.00"), Decimal("0.00"))
        with self.assertRaises(ValueError):
            self.auditor.to_decimal_amount(float("nan"), "nan_test")

    def test_modifier_indicators_0_1_9_and_allowed_variance(self) -> None:
        self.assertIn("Not allowed", self.auditor.classify_modifier_indicator("0"))
        self.assertIn("Allowed with appropriate modifier", self.auditor.classify_modifier_indicator("1"))
        self.assertIn("Not applicable", self.auditor.classify_modifier_indicator("9"))
        self.assertIn("Unknown", self.auditor.classify_modifier_indicator("X"))

        rules = [
            self.auditor.NcciPairingRule("10000", "20000", "20200101", "", "0", "Strict bundle"),
            self.auditor.NcciPairingRule("20000", "30000", "20200101", "", "1", "Modifier rule"),
            self.auditor.NcciPairingRule("30000", "40000", "20200101", "", "9", "N/A pairing"),
            self.auditor.NcciPairingRule("10000", "40000", "20200101", "20240101", "1", "Deleted rule"),
        ]
        flags = self.auditor.find_active_bundling_flags(["10000", "20000", "30000", "40000"], rules)
        self.assertEqual(len(flags), 3)
        self.assertTrue(any("10000+20000 (mod=0:" in f for f in flags))
        self.assertTrue(any("20000+30000 (mod=1:" in f for f in flags))
        self.assertTrue(any("30000+40000 (mod=9:" in f for f in flags))

        pfs_table = {
            "99214": self.auditor.PfsBenchmarkRow(
                hcpcs="99214",
                service_name="Office visit",
                non_facility_rate=Decimal("100.00"),
                facility_rate=Decimal("80.00"),
                work_rvu=Decimal("1.92"),
                pe_non_fac_rvu=Decimal("1.60"),
                pe_fac_rvu=Decimal("0.45"),
                mp_rvu=Decimal("0.12"),
            )
        }
        claim = {
            "claim_id": "CLM-MOD-1",
            "reason_code": "RA1",
            "is_facility": False,
            "lines": [
                {
                    "line_id": 1,
                    "hcpcs": "99214",
                    "units": 2,
                    "billed_amount": "200.00",
                    "allowed_amount": "150.00",
                }
            ],
        }
        audited = self.auditor.audit_claim_payload(claim, pfs_table, [])
        self.assertEqual(audited[0].fmv_total, Decimal("200.00"))
        self.assertEqual(audited[0].variance_pct, Decimal("0.00"))
        self.assertEqual(audited[0].allowed_variance_pct, Decimal("-25.00"))


if __name__ == "__main__":
    unittest.main()
