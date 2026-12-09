"""Unit tests for the claim intake schema and PII sanitizer."""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from src.schema import (
    ClaimRecord,
    ClaimSchemaError,
    ClaimType,
    CollectorType,
    PiiSanitizer,
    SanitizerConfigError,
    validate_claim_data,
    main,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures" / "claims"
KEY = b"k" * 32
SALT = b"s" * 16


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class SanitizerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sanitizer = PiiSanitizer(KEY, SALT)

    def test_tokens_are_deterministic_and_domain_separated(self) -> None:
        first = self.sanitizer.token("patient_name", "john smith")
        second = self.sanitizer.token("patient_name", "john smith")
        other_domain = self.sanitizer.token("patient_email", "john smith")

        self.assertEqual(first, second)
        self.assertNotEqual(first, other_domain)
        self.assertRegex(first, r"^v1:patient_name:[0-9a-f]{64}$")

    def test_key_and_salt_rotation_changes_tokens(self) -> None:
        baseline = self.sanitizer.token("patient_name", "john smith")
        rotated_key = PiiSanitizer(b"x" * 32, SALT).token("patient_name", "john smith")
        rotated_salt = PiiSanitizer(KEY, b"t" * 16).token("patient_name", "john smith")

        self.assertNotEqual(baseline, rotated_key)
        self.assertNotEqual(baseline, rotated_salt)

    def test_weak_material_is_rejected(self) -> None:
        with self.assertRaises(SanitizerConfigError):
            PiiSanitizer(b"short", SALT)
        with self.assertRaises(SanitizerConfigError):
            PiiSanitizer(KEY, b"short")

    def test_from_env_fails_closed_without_secrets(self) -> None:
        with self.assertRaises(SanitizerConfigError):
            PiiSanitizer.from_env({})
        with self.assertRaises(SanitizerConfigError):
            PiiSanitizer.from_env({"KEYSTONE_PII_HMAC_KEY": "x" * 32})

    def test_sanitize_patient_removes_direct_identifiers(self) -> None:
        tokens = self.sanitizer.sanitize_patient(
            {
                "name": "Synthetic Patient Delta",
                "dob": "1981-06-01",
                "ssn": "000-00-0004",
                "mrn": "MRN-DELTA-004",
                "member_id": "MEM-DELTA-004",
                "street": "400 Example Lane",
                "city": "Erie",
                "state": "PA",
                "postal_code": "16501",
                "phone": "814-555-0104",
                "email": "delta@example.invalid",
            }
        )
        serialized = json.dumps(tokens.to_dict())

        for raw in (
            "Synthetic Patient Delta",
            "1981-06-01",
            "1981",
            "000-00-0004",
            "000000004",
            "MRN-DELTA-004",
            "mrn delta 004",
            "MEM-DELTA-004",
            "400 Example Lane",
            "Erie",
            "16501",
            "814-555-0104",
            "delta@example.invalid",
        ):
            self.assertNotIn(raw, serialized)

        self.assertTrue(tokens.name_token.startswith("v1:patient_name:"))
        self.assertTrue(tokens.dob_token.startswith("v1:patient_dob:"))
        self.assertTrue(tokens.join_key.startswith("v1:join_key:"))
        self.assertEqual(tokens.key_fingerprint, self.sanitizer.key_fingerprint)

    def test_normalization_preserves_cross_record_joinability(self) -> None:
        first = self.sanitizer.sanitize_patient(
            {
                "name": "  Synthetic   PATIENT  Echo ",
                "member_id": "MEM-ECHO-005",
                "phone": "(717) 555-0105",
                "email": "ECHO@Example.Invalid",
            }
        )
        second = self.sanitizer.sanitize_patient(
            {
                "name": "synthetic patient echo",
                "member_id": "mem echo 005",
                "phone": "7175550105",
                "email": "echo@example.invalid",
            }
        )

        self.assertEqual(first.name_token, second.name_token)
        self.assertEqual(first.member_id_token, second.member_id_token)
        self.assertEqual(first.phone_token, second.phone_token)
        self.assertEqual(first.email_token, second.email_token)
        self.assertEqual(first.join_key, second.join_key)

    def test_join_key_prefers_stable_member_identifier(self) -> None:
        same_name_a = self.sanitizer.sanitize_patient(
            {"name": "Same Name", "member_id": "MEM-A"}
        )
        same_name_b = self.sanitizer.sanitize_patient(
            {"name": "Same Name", "member_id": "MEM-B"}
        )
        same_member_a = self.sanitizer.sanitize_patient(
            {"name": "Name One", "member_id": "MEM-C"}
        )
        same_member_b = self.sanitizer.sanitize_patient(
            {"name": "Name Two", "member_id": "MEM-C"}
        )

        self.assertNotEqual(same_name_a.join_key, same_name_b.join_key)
        self.assertEqual(same_member_a.join_key, same_member_b.join_key)

    def test_patient_requires_at_least_one_identifier(self) -> None:
        with self.assertRaises(ClaimSchemaError):
            self.sanitizer.sanitize_patient({"city": "Harrisburg"})

    def test_sanitizer_repr_does_not_expose_material(self) -> None:
        text = repr(self.sanitizer)
        self.assertNotIn(KEY.decode(), text)
        self.assertNotIn(SALT.decode(), text)
        self.assertIn("key_fingerprint", text)


class ClaimSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sanitizer = PiiSanitizer(KEY, SALT)

    def test_all_fixtures_parse(self) -> None:
        expected = {
            "expired_contract_claim.json": ClaimType.COLLECTION_LETTER,
            "nsa_oon_emergency.json": ClaimType.EOB,
            "501r_eca_statement.json": ClaimType.COLLECTION_LETTER,
        }
        for name, claim_type in expected.items():
            with self.subTest(name=name):
                claim = ClaimRecord.from_dict(load_fixture(name), self.sanitizer)
                self.assertEqual(claim.claim_type, claim_type)
                self.assertEqual(claim.schema_version, "1.0")

    def test_expired_claim_fields_parse(self) -> None:
        claim = ClaimRecord.from_dict(
            load_fixture("expired_contract_claim.json"), self.sanitizer
        )

        self.assertEqual(claim.service_date, date(2020, 1, 15))
        self.assertEqual(claim.sol.breach_date, date(2020, 2, 1))
        self.assertEqual(claim.billing.total_charge, Decimal("2450.00"))
        self.assertEqual(claim.collection.collector_type, CollectorType.THIRD_PARTY)
        self.assertEqual(claim.collection.contacts_last_7_days, 8)
        self.assertEqual(len(claim.lines), 2)
        self.assertEqual(claim.lines[0].cpt_code, "99213")
        self.assertTrue(claim.source_claim_number_token.startswith("v1:claim_number:"))

    def test_nsa_emergency_fields_parse(self) -> None:
        claim = ClaimRecord.from_dict(
            load_fixture("nsa_oon_emergency.json"), self.sanitizer
        )

        self.assertTrue(claim.emergency)
        self.assertEqual(claim.facility_network.value, "in_network")
        self.assertEqual(claim.provider_network.value, "out_of_network")
        self.assertEqual(claim.billing.qpa, Decimal("9000.00"))
        self.assertEqual(claim.billing.in_network_cost_sharing, Decimal("1500.00"))
        self.assertEqual(claim.billing.balance_billed, Decimal("9500.00"))

    def test_501r_fields_parse(self) -> None:
        claim = ClaimRecord.from_dict(
            load_fixture("501r_eca_statement.json"), self.sanitizer
        )

        self.assertTrue(claim.self_pay)
        self.assertTrue(claim.financial_assistance.nonprofit_hospital)
        self.assertTrue(claim.financial_assistance.fap_available)
        self.assertEqual(
            claim.financial_assistance.eca_type.value, "credit_report"
        )
        self.assertEqual(
            claim.financial_assistance.fap_screening_date, date(2025, 9, 15)
        )

    def test_raw_patient_data_is_not_retained(self) -> None:
        claim = ClaimRecord.from_dict(
            load_fixture("expired_contract_claim.json"), self.sanitizer
        )
        serialized = claim.to_json()

        self.assertNotIn("Synthetic Patient Alpha", serialized)
        self.assertNotIn("000-00-0001", serialized)
        self.assertNotIn("17101", serialized)
        self.assertNotIn("alpha@example.invalid", serialized)
        self.assertNotIn('"patient"', serialized)
        self.assertIn('"subject"', serialized)

    def test_tokenized_record_round_trips_without_key(self) -> None:
        claim = ClaimRecord.from_dict(
            load_fixture("501r_eca_statement.json"), self.sanitizer
        )
        exported = claim.to_dict()
        reparsed = ClaimRecord.from_dict(exported)

        self.assertEqual(claim, reparsed)

    def test_validate_claim_data_does_not_require_key(self) -> None:
        claim_id, claim_type = validate_claim_data(
            load_fixture("nsa_oon_emergency.json")
        )
        self.assertEqual(claim_id, "CLM-NSA-0002")
        self.assertEqual(claim_type, ClaimType.EOB)

    def test_zero_units_are_not_replaced_with_default(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["lines"][0]["units"] = "0"
        claim = ClaimRecord.from_dict(payload, self.sanitizer)
        self.assertEqual(claim.lines[0].units, Decimal("0.00"))

    def test_unknown_root_field_rejected(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["patient_notes"] = "free text is intentionally unsupported"
        with self.assertRaises(ClaimSchemaError):
            ClaimRecord.from_dict(payload, self.sanitizer)

    def test_unknown_patient_field_rejected(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["patient"]["insurance_id"] = "not-in-schema"
        with self.assertRaises(ClaimSchemaError):
            ClaimRecord.from_dict(payload, self.sanitizer)

    def test_invalid_date_rejected(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["service_date"] = "2020-02-30"
        with self.assertRaises(ClaimSchemaError):
            ClaimRecord.from_dict(payload, self.sanitizer)

    def test_naive_collection_timestamp_rejected(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["collection"]["first_contact_at"] = "2026-01-05T15:30:00"
        with self.assertRaises(ClaimSchemaError):
            ClaimRecord.from_dict(payload, self.sanitizer)

    def test_negative_amount_rejected(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["billing"]["total_charge"] = "-1.00"
        with self.assertRaises(ClaimSchemaError):
            ClaimRecord.from_dict(payload, self.sanitizer)

    def test_claim_id_rejects_ssn_like_value(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["claim_id"] = "123-45-6789"
        with self.assertRaises(ClaimSchemaError):
            ClaimRecord.from_dict(payload, self.sanitizer)

    def test_raw_source_claim_number_requires_sanitizer(self) -> None:
        claim = ClaimRecord.from_dict(
            load_fixture("expired_contract_claim.json"), self.sanitizer
        )
        payload = claim.to_dict()
        payload["source_claim_number"] = "PAYER-CLM-90001"
        del payload["source_claim_number_token"]

        with self.assertRaises(SanitizerConfigError):
            ClaimRecord.from_dict(payload)

    def test_structured_errors_do_not_echo_values(self) -> None:
        payload = load_fixture("expired_contract_claim.json")
        payload["patient"]["dob"] = "1999-13-40"
        try:
            ClaimRecord.from_dict(payload, self.sanitizer)
        except ClaimSchemaError as exc:
            self.assertNotIn("1999-13-40", str(exc))
        else:
            self.fail("expected ClaimSchemaError")


class CliTests(unittest.TestCase):
    def test_sanitize_cli_emits_only_tokenized_json(self) -> None:
        stdout = io.StringIO()
        with patch.dict(
            os.environ,
            {
                "KEYSTONE_PII_HMAC_KEY": KEY.decode(),
                "KEYSTONE_PII_HMAC_SALT": SALT.decode(),
            },
            clear=False,
        ), redirect_stdout(stdout):
            status = main(
                ["sanitize", "--input", str(FIXTURES / "expired_contract_claim.json")]
            )

        self.assertEqual(status, 0)
        payload = json.loads(stdout.getvalue())
        self.assertIn("subject", payload)
        self.assertNotIn("patient", payload)
        self.assertNotIn("Synthetic Patient Alpha", stdout.getvalue())
        self.assertNotIn("alpha@example.invalid", stdout.getvalue())

    def test_validate_cli_does_not_print_pii(self) -> None:
        stdout = io.StringIO()
        with patch.dict(
            os.environ,
            {
                "KEYSTONE_PII_HMAC_KEY": KEY.decode(),
                "KEYSTONE_PII_HMAC_SALT": SALT.decode(),
            },
            clear=False,
        ), redirect_stdout(stdout):
            status = main(
                ["validate", "--input", str(FIXTURES / "nsa_oon_emergency.json")]
            )

        self.assertEqual(status, 0)
        self.assertIn("OK claim_type=eob", stdout.getvalue())
        self.assertNotIn("Synthetic Patient Beta", stdout.getvalue())

    def test_missing_key_fails_closed_without_leaking_input(self) -> None:
        stderr = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stderr(stderr):
            status = main(
                ["sanitize", "--input", str(FIXTURES / "expired_contract_claim.json")]
            )

        self.assertEqual(status, 2)
        self.assertIn("requires a PII sanitizer", stderr.getvalue())
        self.assertNotIn("Synthetic Patient Alpha", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
