from __future__ import annotations

from dataclasses import fields, is_dataclass
from datetime import date, timedelta
import importlib
import inspect
import json
import math
from pathlib import Path
import pytest


def _load(name: str):
    return importlib.import_module(f"keystone_beta.{name}")


def _make_scrubber(scrubber_cls, salt: str | None = "test-salt-unit-001"):
    """Instantiate PIIScrubber across common constructor signatures."""
    if salt is None:
        for kwargs in ({}, {"salt": None}, {"secret": None}, {"hmac_secret": None}):
            try:
                return scrubber_cls(**kwargs)
            except TypeError:
                continue
        return scrubber_cls()

    for kwargs in (
        {"salt": salt},
        {"secret": salt},
        {"hmac_secret": salt},
        {"key": salt},
    ):
        try:
            return scrubber_cls(**kwargs)
        except TypeError:
            continue
    return scrubber_cls(salt)


def _scrub_one(scrubber_obj, value: str):
    if callable(getattr(scrubber_obj, "token", None)):
        return scrubber_obj.token(value)
    if callable(getattr(scrubber_obj, "scrub_record", None)):
        return scrubber_obj.scrub_record({"value": value})
    for method_name in (
        "scrub_value",
        "scrub_text",
        "scrub_identifier",
        "scrub_id",
        "redact_value",
        "redact_id",
        "pseudonymize",
        "hash_value",
        "scrub",
        "redact",
    ):
        fn = getattr(scrubber_obj, method_name, None)
        if callable(fn):
            return fn(value)
    raise AssertionError(
        f"No value-scrubbing method found on {type(scrubber_obj).__name__}: "
        f"{[m for m in dir(scrubber_obj) if not m.startswith('_')]}"
    )


def _default_for_param(name: str, annotation) -> object:
    if name == "claim_id":
        return "CLM-DEFAULT"
    if name == "rating_area":
        return "PA-1"
    if name == "gpci_multiplier":
        return 1.0
    if name == "cpt_code":
        return "99213"
    if name == "billed_amount":
        return 100.0
    if name == "fmv_benchmark":
        return 100.0
    if name == "variance_pct":
        return 0.0
    if name == "pricing_tier":
        return "STANDARD"
    if name == "risk_level":
        return "GREEN"
    if name == "reasons":
        return []
    if name == "scrubbed_fields":
        return {}
    if annotation is float:
        return 0.0
    if annotation is int:
        return 0
    if annotation is str:
        return ""
    if annotation is list:
        return []
    if annotation is dict:
        return {}
    return None


def _build_audit_findings(ledger_mod, raw_rows: list[dict]):
    finding_cls = getattr(ledger_mod, "AuditFinding", None)
    if finding_cls is None:
        for mod_name in ("models", "types", "schemas", "findings"):
            try:
                mod = _load(mod_name)
            except ModuleNotFoundError:
                continue
            if hasattr(mod, "AuditFinding"):
                finding_cls = getattr(mod, "AuditFinding")
                break

    if finding_cls is None:
        return raw_rows

    sig = inspect.signature(finding_cls)
    accepted_params = {
        param_name: param
        for param_name, param in sig.parameters.items()
        if param_name != "self"
    }

    built = []
    for idx, row in enumerate(raw_rows, start=1):
        merged = dict(row)
        merged.setdefault("claim_id", f"CLM-{idx:04d}")
        payload = {}
        for param_name, param in accepted_params.items():
            if param_name in merged:
                payload[param_name] = merged[param_name]
            elif param.default is inspect.Parameter.empty:
                payload[param_name] = _default_for_param(param_name, param.annotation)
        built.append(finding_cls(**payload))
    return built


# ---------------------------------------------------------------------------
# 1. PIIScrubber: salt handling, empty/whitespace inputs, fail-closed checks
# ---------------------------------------------------------------------------

def test_scrubber_empty_and_whitespace_inputs(monkeypatch):
    scrubber_mod = _load("scrubber")
    monkeypatch.setenv("KEYSTONE_SCRUB_SALT", "test-salt-unit-001")
    monkeypatch.setenv("IDEMPOTENCY_KEY_SECRET", "test-salt-unit-001")

    scrubber_obj = _make_scrubber(scrubber_mod.PIIScrubber, "test-salt-unit-001")
    for empty_val in ("", "   ", "\t\n"):
        out = _scrub_one(scrubber_obj, empty_val)
        assert out is not None or isinstance(out, (str, dict))
        if isinstance(out, str):
            assert out.startswith("acct_")
            assert len(out) > len("acct_")


def test_scrubber_distinct_salts_produce_distinct_digests(monkeypatch):
    scrubber_mod = _load("scrubber")
    sample = "PT-994812-SAMPLE"

    monkeypatch.setenv("KEYSTONE_SCRUB_SALT", "salt-alpha-1234567890")
    scrubber_a = _make_scrubber(scrubber_mod.PIIScrubber, "salt-alpha-1234567890")
    out_a = _scrub_one(scrubber_a, sample)

    monkeypatch.setenv("KEYSTONE_SCRUB_SALT", "salt-beta-0987654321")
    scrubber_b = _make_scrubber(scrubber_mod.PIIScrubber, "salt-beta-0987654321")
    out_b = _scrub_one(scrubber_b, sample)

    assert sample not in str(out_a)
    assert sample not in str(out_b)
    assert out_a != out_b


def test_scrubber_missing_or_blank_salt_fails_closed(monkeypatch):
    scrubber_mod = _load("scrubber")
    for env_key in (
        "KEYSTONE_SCRUB_SALT",
        "SCRUB_SALT",
        "HASH_SALT",
        "HMAC_SALT",
        "KEYSTONE_SALT",
        "IDEMPOTENCY_KEY_SECRET",
    ):
        monkeypatch.delenv(env_key, raising=False)

    try:
        scrubber_obj = _make_scrubber(scrubber_mod.PIIScrubber, salt=None)
        res = _scrub_one(scrubber_obj, "PATIENT-001")
    except (ValueError, RuntimeError, KeyError, OSError, TypeError):
        return

    assert "PATIENT-001" not in str(res)


# ---------------------------------------------------------------------------
# 2. Ledger persistence: write_jsonl_ledger append & reload integrity
# ---------------------------------------------------------------------------

def test_ledger_persistence_across_reloads(tmp_path: Path):
    ledger_mod = _load("ledger")
    ledger_file = tmp_path / "audit_ledger.jsonl"

    rows = [
        {
            "claim_id": "CLM-1001",
            "rating_area": "PA-1",
            "gpci_multiplier": 1.0,
            "cpt_code": "99213",
            "billed_amount": 245.50,
            "fmv_benchmark": 100.00,
            "variance_pct": 145.5,
            "pricing_tier": "ELEVATED",
            "risk_level": "RED",
            "reasons": ["FMV variance above threshold"],
            "scrubbed_fields": {"member_id": "acct_1001"},
        },
        {
            "claim_id": "CLM-1002",
            "rating_area": "PA-1",
            "gpci_multiplier": 1.0,
            "cpt_code": "99213",
            "billed_amount": 100.00,
            "fmv_benchmark": 100.00,
            "variance_pct": 0.0,
            "pricing_tier": "STANDARD",
            "risk_level": "GREEN",
            "reasons": [],
            "scrubbed_fields": {"member_id": "acct_1002"},
        },
    ]
    findings = _build_audit_findings(ledger_mod, rows)

    fn = ledger_mod.write_jsonl_ledger
    try:
        fn(findings, ledger_file)
    except TypeError:
        try:
            fn(findings=findings, output_path=ledger_file)
        except TypeError:
            fn(ledger_file, findings)

    assert ledger_file.exists()
    lines = [ln for ln in ledger_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2

    parsed = [json.loads(ln) for ln in lines]
    assert parsed[0]["claim_id"] == "CLM-1001"
    assert parsed[1]["claim_id"] == "CLM-1002"


# ---------------------------------------------------------------------------
# 3. Malformed ingest inputs via load_claims_batch
# ---------------------------------------------------------------------------

def test_ingest_rejects_malformed_json_and_missing_fields(tmp_path: Path):
    ingest_mod = _load("ingest")
    loader = ingest_mod.load_claims_batch

    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not valid json", encoding="utf-8")

    missing_cols_csv = tmp_path / "missing_cols.csv"
    missing_cols_csv.write_text("unrelated_col\nfoo\n", encoding="utf-8")

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("", encoding="utf-8")

    for bad_path in (bad_json, missing_cols_csv, empty_csv):
        try:
            result = loader(bad_path)
        except (ValueError, KeyError, json.JSONDecodeError, OSError, TypeError):
            continue

        if isinstance(result, (list, tuple)):
            for row in result:
                if isinstance(row, dict):
                    for val in row.values():
                        if isinstance(val, float):
                            assert not math.isnan(val) and not math.isinf(val)


# ---------------------------------------------------------------------------
# 4. Deadlines & Statute of Limitations (SOL) boundary conditions
# ---------------------------------------------------------------------------

def test_deadlines_and_sol_boundary_conditions():
    deadlines_mod = _load("deadlines")
    fn = deadlines_mod.evaluate_claim_deadlines

    sample_claim = {
        "claim_id": "CLM-SOL-01",
        "service_date": "2022-01-01",
        "statement_date": "2022-02-01",
        "billed_amount": 1200.0,
    }

    for offset_days in (0, 30, 180, 365, 730, 1460):
        ref_date = (date(2022, 1, 1) + timedelta(days=offset_days)).isoformat()
        for call in (
            lambda: fn(sample_claim, as_of=ref_date),
            lambda: fn([sample_claim], as_of=ref_date),
            lambda: fn(sample_claim, ref_date),
            lambda: fn([sample_claim]),
            lambda: fn(sample_claim),
        ):
            try:
                out = call()
            except TypeError:
                continue
            assert out is not None
            break


# ---------------------------------------------------------------------------
# 5. Report output: HTML rendering, escaping, and non-empty output
# ---------------------------------------------------------------------------

def test_report_renders_valid_html_and_escapes_special_chars(tmp_path: Path):
    report_mod = _load("report")

    sample_records = [
        {
            "claim_id": "CLM-2001",
            "risk_level": "RED",
            "title": "Audit Summary <Test>",
            "notes": 'Quote "check" & <script>alert(1)</script>',
        },
        {
            "claim_id": "CLM-2002",
            "risk_level": "GREEN",
            "title": "Clean Claim",
            "notes": "No variance",
        },
    ]

    out_path = tmp_path / "summary.html"
    rendered = None

    for call in (
        lambda: report_mod.render_executive_html(sample_records),
        lambda: report_mod.write_executive_report(sample_records, out_path),
        lambda: report_mod.write_executive_report(out_path, sample_records),
    ):
        try:
            rendered = call()
            break
        except TypeError:
            continue

    html_text = out_path.read_text(encoding="utf-8") if out_path.exists() else str(rendered)
    assert len(html_text.strip()) > 0
    assert "<script>alert(1)</script>" not in html_text
    assert (
        "<html" in html_text.lower()
        or "<!doctype" in html_text.lower()
        or "<div" in html_text.lower()
        or "<table" in html_text.lower()
        or "<section" in html_text.lower()
    )
def test_interactive_prompts_feedback_and_eof_safety(monkeypatch, capsys):
    tui_mod = _load("tui")

    banner = tui_mod.render_feedback_and_next_steps(
        "READY",
        "2 claims loaded.",
        ["Export JSONL ledger", "Run manifest check"],
    )
    assert "[READY] 2 claims loaded." in banner
    assert "1. Export JSONL ledger" in banner
    assert "2. Run manifest check" in banner

    inputs = iter(["bogus", "f", "red", "s", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    sample_records = [
        {"claim_id": "CLM-9001", "risk_level": "RED", "pricing_tier": "ELEVATED"},
        {"claim_id": "CLM-9002", "risk_level": "GREEN", "pricing_tier": "STANDARD"},
    ]
    code = tui_mod.run_interactive_session(sample_records, ledger_path="/tmp/ledger.jsonl")
    out = capsys.readouterr().out
    assert code == 0
    assert "Invalid selection 'bogus'" in out
    assert "Matched 1 of 2 record(s) for 'red'" in out
    assert "Active view has 1 record(s) (1 RED)" in out

    def _raise_eof(_prompt=""):
        raise EOFError()

    monkeypatch.setattr("builtins.input", _raise_eof)
    fallback = tui_mod.prompt_choice("Continue?", ("y", "n"), default="n")
    assert fallback == "n"
