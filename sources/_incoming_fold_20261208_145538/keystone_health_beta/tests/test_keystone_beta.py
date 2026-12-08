"""Unit tests for Keystone Health Forensic Navigator beta package."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from keystone_beta.auditor import KeystoneForensicAuditor
from keystone_beta.cli import main as cli_main
from keystone_beta.ncci import NCCIPTPChecker, NCCIPTPPair
from keystone_beta.scrubber import PIIScrubber
from keystone_beta.deadlines import evaluate_claim_deadlines, export_deadlines_summary
from keystone_beta.ingest import load_claims_batch
from keystone_beta.tui import (
    filter_records_by_risk,
    format_finding_detail_lines,
    format_finding_summary,
    load_ledger_records,
)


def test_scrubber_deterministic_and_non_plaintext(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KEYSTONE_HMAC_SECRET", raising=False)
    salt_file = tmp_path / "salt.key"
    scrubber = PIIScrubber(salt_path=salt_file)
    rec = {
        "claim_id": "C-1",
        "patient_name": "Sam Taylor",
        "account_id": "ACCT-12345",
        "cpt_code": "99214",
    }
    out1 = scrubber.scrub_record(rec)
    out2 = scrubber.scrub_record(rec)

    assert out1["patient_name"] == out2["patient_name"]
    assert out1["account_id"] == out2["account_id"]
    assert "Sam Taylor" not in out1["patient_name"]
    assert "ACCT-12345" not in out1["account_id"]
    assert (salt_file.stat().st_mode & 0o777) == 0o600


def test_fmv_variance_tiers_and_sol_red_flag() -> None:
    auditor = KeystoneForensicAuditor(as_of=date(2026, 12, 1))
    rates = {"99214": 100.00, "70553": 300.00}

    pass_finding = auditor.audit_claim(
        {
            "claim_id": "C-PASS",
            "rating_area": "RA4",
            "cpt_code": "99214",
            "billed_amount": 110.00,
            "due_date": "2025-05-01",
        },
        rates,
    )
    assert pass_finding.pricing_tier == "PASS"
    assert pass_finding.risk_level == "GREEN"

    sol_finding = auditor.audit_claim(
        {
            "claim_id": "C-SOL",
            "rating_area": "RA4",
            "cpt_code": "70553",
            "billed_amount": 300.00,
            "due_date": "2021-01-01",
        },
        rates,
    )
    assert sol_finding.risk_level == "RED"
    assert any("42 Pa.C.S. § 5525(a)" in r for r in sol_finding.reasons)


def test_ncci_modifier_checks_and_bundling_violation() -> None:
    checker = NCCIPTPChecker(
        [
            NCCIPTPPair(col1_code="70553", col2_code="99214", modifier_indicator="1"),
            NCCIPTPPair(col1_code="27447", col2_code="99214", modifier_indicator="0"),
            NCCIPTPPair(col1_code="99214", col2_code="99213", modifier_indicator="9"),
        ]
    )
    auditor = KeystoneForensicAuditor(as_of=date(2026, 12, 1), ncci_checker=checker)
    rates = {"99214": 100.00, "70553": 300.00, "27447": 1400.00}

    missing_mod = auditor.audit_claim(
        {
            "claim_id": "C-NCCI-MOD",
            "rating_area": "RA4",
            "cpt_code": "70553",
            "secondary_cpt_codes": ["99214"],
            "billed_amount": 300.00,
        },
        rates,
    )
    assert missing_mod.risk_level == "YELLOW"
    assert any("requires an allowed modifier" in r for r in missing_mod.reasons)

    with_mod = auditor.audit_claim(
        {
            "claim_id": "C-NCCI-OK",
            "rating_area": "RA4",
            "cpt_code": "70553",
            "secondary_cpt_codes": ["99214"],
            "modifiers": ["59"],
            "billed_amount": 300.00,
        },
        rates,
    )
    assert with_mod.risk_level == "GREEN"

    disallowed = auditor.audit_claim(
        {
            "claim_id": "C-NCCI-0",
            "rating_area": "RA4",
            "cpt_code": "27447",
            "secondary_cpt_codes": ["99214"],
            "modifiers": ["59"],
            "billed_amount": 1400.00,
        },
        rates,
    )
    assert disallowed.risk_level == "RED"
    assert any("NCCI PTP bundling violation" in r for r in disallowed.reasons)


def test_cli_init_audit_ncci_and_html_report(tmp_path: Path) -> None:
    data_dir = tmp_path / "fixtures"
    ledger_file = tmp_path / "out" / "ledger.jsonl"
    html_file = tmp_path / "out" / "executive_summary.html"

    assert cli_main(["init", "--data-dir", str(data_dir)]) == 0
    assert cli_main(
        [
            "audit",
            "--claims",
            str(data_dir / "sample_claims.json"),
            "--rates",
            str(data_dir / "mpfs_rates.json"),
            "--ncci",
            str(data_dir / "ncci_ptp.json"),
            "--ledger",
            str(ledger_file),
            "--as-of",
            "2026-12-01",
        ]
    ) == 0
    assert cli_main(
        [
            "report",
            "--ledger",
            str(ledger_file),
            "--output",
            str(html_file),
        ]
    ) == 0

    lines = ledger_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    parsed = [json.loads(line) for line in lines]
    assert parsed[1]["risk_level"] == "RED"
    assert (ledger_file.stat().st_mode & 0o777) == 0o600

    html_text = html_file.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html_text
    assert "CLM-1001" in html_text
    assert "CLM-1002" in html_text
    assert (html_file.stat().st_mode & 0o777) == 0o600


def test_tui_ledger_filtering_and_formatting(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    rows = [
        {
            "claim_id": "CLM-R1",
            "rating_area": "RA7",
            "gpci_multiplier": 1.04,
            "cpt_code": "70553",
            "billed_amount": 1150.0,
            "fmv_benchmark": 353.6,
            "variance_pct": 225.23,
            "pricing_tier": "CRITICAL_OVERCHARGE",
            "risk_level": "RED",
            "reasons": ["Variance 225.23% exceeds 40% FMV threshold"],
        },
        {
            "claim_id": "CLM-G1",
            "rating_area": "RA3",
            "gpci_multiplier": 0.99,
            "cpt_code": "99214",
            "billed_amount": 142.0,
            "fmv_benchmark": 128.7,
            "variance_pct": 10.33,
            "pricing_tier": "PASS",
            "risk_level": "GREEN",
            "reasons": [],
        },
    ]
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    loaded = load_ledger_records(ledger)
    assert len(loaded) == 2
    assert len(filter_records_by_risk(loaded, "ALL")) == 2
    assert [r["claim_id"] for r in filter_records_by_risk(loaded, "RED")] == ["CLM-R1"]
    assert [r["claim_id"] for r in filter_records_by_risk(loaded, "GREEN")] == ["CLM-G1"]

    summary = format_finding_summary(loaded[0])
    assert "CLM-R1" in summary and "RED" in summary
    detail = "\n".join(format_finding_detail_lines(loaded[0]))
    assert "Variance 225.23% exceeds 40% FMV threshold" in detail


def test_batch_csv_ingestion_and_deadlines_export(tmp_path: Path) -> None:
    csv_path = tmp_path / "claims_batch.csv"
    csv_path.write_text(
        "claim_id,rating_area,cpt_code,secondary_cpt_codes,modifiers,billed_amount,due_date,nonprofit_hospital,first_statement_date\n"
        "C-CSV-1,RA4,99214,70553|27447,59,115.00,2021-02-01,false,\n"
        "C-CSV-2,RA3,99214,, ,120.00,2025-09-01,true,2026-07-01\n",
        encoding="utf-8",
    )

    loaded = load_claims_batch(csv_path)
    assert len(loaded) == 2
    assert loaded[0]["secondary_cpt_codes"] == ["70553", "27447"]
    assert loaded[0]["modifiers"] == ["59"]
    assert loaded[1]["nonprofit_hospital"] is True

    as_of = date(2026, 12, 1)
    rec0 = evaluate_claim_deadlines(loaded[0], as_of=as_of)
    assert rec0.sol_status == "TIME_BARRED"
    assert rec0.sol_cutoff_date == "2025-02-01"
    assert rec0.overall_deadline_urgency == "HIGH"

    rec1 = evaluate_claim_deadlines(loaded[1], as_of=as_of)
    assert rec1.fap_window_status == "OPEN_240D"
    assert rec1.fap_deadline_date == "2027-02-26"
    assert rec1.overall_deadline_urgency == "MEDIUM"

    json_out = tmp_path / "deadlines.json"
    csv_out = tmp_path / "deadlines.csv"
    assert cli_main(["deadlines", "--claims", str(csv_path), "--output", str(json_out), "--as-of", "2026-12-01", "--format", "json"]) == 0
    assert cli_main(["deadlines", "--claims", str(csv_path), "--output", str(csv_out), "--as-of", "2026-12-01", "--format", "csv"]) == 0

    exported_json = json.loads(json_out.read_text(encoding="utf-8"))
    assert exported_json["count"] == 2
    assert exported_json["records"][0]["sol_status"] == "TIME_BARRED"
    assert (json_out.stat().st_mode & 0o777) == 0o600
    assert "C-CSV-2" in csv_out.read_text(encoding="utf-8")
    assert (csv_out.stat().st_mode & 0o777) == 0o600
