"""Unit tests for KeystoneForensicAuditor.audit_claim and forensic rule edge cases."""
from __future__ import annotations

from datetime import date
import unittest
from unittest.mock import patch

from keystone_beta.auditor import Finding, KeystoneForensicAuditor, add_years_exact


class _FixedDate(date):
    """Test helper date subclass with deterministic today()."""

    _today_value = date(2026, 12, 6)

    @classmethod
    def today(cls) -> date:
        return cls._today_value


class TestAuditorEdgeCases(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = [
            {"cpt": "99214", "severity": "error", "reason": "NCCI PTP column 1/2 error"},
            {"cpt": "36415", "severity": "warn", "reason": "NCCI PTP modifier warning"},
        ]
        self.auditor = KeystoneForensicAuditor(ncci_rules=self.rules)

    def test_audit_claim_key_fallbacks_and_aliases(self) -> None:
        claim = {
            "claim_id": "CLM-100",
            "allowed_amount": 100.0,
            "billed_amount": 110.0,
        }
        finding = self.auditor.audit_claim(claim)
        self.assertIsInstance(finding, Finding)
        self.assertEqual(finding.claim_id, "CLM-100")
        self.assertEqual(finding.fmv, 100.0)
        self.assertEqual(finding.billed, 110.0)
        self.assertEqual(finding.variance_pct, 10.0)
        self.assertEqual(finding.pricing_tier, "STANDARD")
        self.assertEqual(finding.risk_level, "GREEN")

        self.assertEqual(self.auditor.audit(claim).claim_id, "CLM-100")
        self.assertEqual(self.auditor.evaluate(claim).claim_id, "CLM-100")
        self.assertEqual(self.auditor.classify(claim).claim_id, "CLM-100")
        self.assertEqual(self.auditor.run(claim).claim_id, "CLM-100")

        record = finding.to_record()
        self.assertNotIn("disputed_balance", record)
        self.assertNotIn("sol_expired", record)
        self.assertEqual(record["track"], "A")

    def test_variance_tiers_and_ncci_ptp_rules(self) -> None:
        warn_finding = self.auditor.audit_claim(
            {"claim_id": "CLM-201", "cpt_code": "36415"},
            fmv=100.0,
            billed=120.0,
        )
        self.assertEqual(warn_finding.pricing_tier, "ELEVATED")
        self.assertEqual(warn_finding.risk_level, "YELLOW")
        self.assertEqual(warn_finding.ncci_finding["cpt"], "36415")
        self.assertIn("NCCI PTP modifier warning", warn_finding.reasons)

        err_finding = self.auditor.audit_claim(
            {"claim_id": "CLM-202", "cpt_code": "99214"},
            fmv=100.0,
            billed=150.0,
        )
        self.assertEqual(err_finding.pricing_tier, "ELEVATED")
        self.assertEqual(err_finding.risk_level, "RED")
        self.assertEqual(err_finding.variance_pct, 50.0)
        self.assertIn("NCCI PTP column 1/2 error", err_finding.reasons)

    def test_nsa_balance_billing_threshold_and_demanded_override(self) -> None:
        sub_dollar = self.auditor.audit_claim(
            {
                "claim_id": "CLM-301",
                "nsa_applicable": True,
                "allowed_amount": 100.0,
                "billed_amount": 100.99,
            },
            fmv=100.0,
            billed=100.99,
        )
        self.assertTrue(sub_dollar.nsa_flag)
        self.assertEqual(sub_dollar.disputed_balance, 0.99)
        self.assertEqual(sub_dollar.risk_level, "GREEN")

        demanded_claim = self.auditor.audit_claim(
            {
                "claim_id": "CLM-302",
                "nsa_applicable": True,
                "allowed_amount": 100.0,
                "demanded_amount": 45.50,
            },
            fmv=100.0,
            billed=100.0,
        )
        self.assertTrue(demanded_claim.nsa_flag)
        self.assertEqual(demanded_claim.disputed_balance, 45.50)
        self.assertEqual(demanded_claim.risk_level, "RED")
        self.assertIn("NSA balance billing: $45.50 disputed", demanded_claim.reasons)

    def test_four_year_pa_sol_and_leap_year_math(self) -> None:
        self.assertEqual(add_years_exact(date(2024, 2, 29), 4), date(2028, 2, 29))
        self.assertEqual(add_years_exact(date(2020, 2, 29), 1), date(2021, 2, 28))

        _FixedDate._today_value = date(2026, 12, 6)
        with patch("keystone_beta.auditor.date", _FixedDate):
            expired = self.auditor.audit_claim(
                {"claim_id": "CLM-401", "breach_date": "2022-01-15"},
                fmv=100.0,
                billed=100.0,
            )
            self.assertEqual(expired.sol_cutoff, "2026-01-15")
            self.assertTrue(expired.sol_expired)
            self.assertEqual(expired.risk_level, "RED")

            approaching = self.auditor.audit_claim(
                {"claim_id": "CLM-402", "breach_date": "2023-02-15"},
                fmv=100.0,
                billed=100.0,
            )
            self.assertEqual(approaching.sol_cutoff, "2027-02-15")
            self.assertFalse(approaching.sol_expired)
            self.assertEqual(approaching.risk_level, "YELLOW")
            self.assertIn("Approaching PA SOL (2027-02-15) within 90d", approaching.reasons)

    def test_120_day_eca_moratorium_and_240_day_fap_deadline(self) -> None:
        violation = self.auditor.audit_claim(
            {
                "claim_id": "CLM-501",
                "first_bill_date": "2026-06-01",
                "eca_date": "2026-09-28",
                "fap_applied": False,
            },
            fmv=100.0,
            billed=100.0,
        )
        self.assertEqual(violation.moratorium_days, 119)
        self.assertTrue(violation.moratorium_violation)
        self.assertEqual(violation.risk_level, "RED")
        self.assertEqual(violation.fap_deadline, "2027-01-27")

        boundary_ok = self.auditor.audit_claim(
            {
                "claim_id": "CLM-502",
                "first_bill_date": "2026-06-01",
                "eca_date": "2026-09-29",
                "fap_applied": False,
            },
            fmv=100.0,
            billed=100.0,
        )
        self.assertEqual(boundary_ok.moratorium_days, 120)
        self.assertFalse(boundary_ok.moratorium_violation)
        self.assertEqual(boundary_ok.risk_level, "GREEN")

        fap_covered = self.auditor.audit_claim(
            {
                "claim_id": "CLM-503",
                "first_bill_date": "2026-06-01",
                "eca_date": "2026-07-01",
                "fap_applied": True,
            },
            fmv=100.0,
            billed=100.0,
        )
        self.assertEqual(fap_covered.moratorium_days, 30)
        self.assertFalse(fap_covered.moratorium_violation)
        self.assertEqual(fap_covered.risk_level, "GREEN")


if __name__ == "__main__":
    unittest.main()
