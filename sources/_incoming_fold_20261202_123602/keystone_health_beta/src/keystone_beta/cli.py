"""CLI entrypoint for Keystone Health Forensic Navigator beta."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from keystone_beta.auditor import KeystoneForensicAuditor
from keystone_beta.deadlines import export_deadlines_summary
from keystone_beta.ingest import load_claims_batch
from keystone_beta.ledger import write_jsonl_ledger
from keystone_beta.ncci import NCCIPTPChecker
from keystone_beta.report import write_executive_report
from keystone_beta.tui import launch_ledger_tui


def _sample_fixtures() -> tuple[dict[str, float], list[dict[str, object]], list[dict[str, object]]]:
    rates = {
        "99214": 130.00,
        "70553": 340.00,
        "27447": 1450.00,
    }
    claims: list[dict[str, object]] = [
        {
            "claim_id": "CLM-1001",
            "rating_area": "RA3",
            "cpt_code": "99214",
            "secondary_cpt_codes": ["70553"],
            "modifiers": ["59"],
            "modifier_factor": 1.0,
            "billed_amount": 142.00,
            "patient_name": "Alex Morgan",
            "account_id": "ACCT-88412",
            "due_date": "2026-06-01",
            "nonprofit_hospital": True,
            "first_statement_date": "2026-08-01",
        },
        {
            "claim_id": "CLM-1002",
            "rating_area": "RA7",
            "cpt_code": "70553",
            "secondary_cpt_codes": ["99214"],
            "modifiers": [],
            "modifier_factor": 1.0,
            "billed_amount": 1150.00,
            "is_emergency": True,
            "balance_billed": True,
            "patient_name": "Jordan Lee",
            "account_id": "ACCT-99210",
            "due_date": "2021-01-15",
            "nonprofit_hospital": False,
        },
    ]
    ncci_pairs: list[dict[str, object]] = [
        {
            "col1_code": "70553",
            "col2_code": "99214",
            "modifier_indicator": "1",
            "effective_date": "2024-01-01",
            "deletion_date": None,
        },
        {
            "col1_code": "27447",
            "col2_code": "99214",
            "modifier_indicator": "0",
            "effective_date": "2024-01-01",
            "deletion_date": None,
        },
    ]
    return rates, claims, ncci_pairs


def cmd_init(data_dir: Path) -> int:
    rates, claims, ncci_pairs = _sample_fixtures()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "mpfs_rates.json").write_text(json.dumps(rates, indent=2) + "\n", encoding="utf-8")
    (data_dir / "sample_claims.json").write_text(json.dumps(claims, indent=2) + "\n", encoding="utf-8")
    (data_dir / "ncci_ptp.json").write_text(json.dumps(ncci_pairs, indent=2) + "\n", encoding="utf-8")
    print(f"Initialized sample fixtures in {data_dir}")
    return 0


def cmd_audit(
    claims_path: Path,
    rates_path: Path,
    ledger_path: Path,
    as_of_str: str | None,
    ncci_path: Path | None = None,
) -> int:
    rates = json.loads(rates_path.read_text(encoding="utf-8"))
    claims = load_claims_batch(claims_path)
    as_of = date.fromisoformat(as_of_str) if as_of_str else date.today()
    ncci_checker = NCCIPTPChecker.from_json_file(ncci_path) if ncci_path else NCCIPTPChecker()

    auditor = KeystoneForensicAuditor(as_of=as_of, ncci_checker=ncci_checker)
    findings = [auditor.audit_claim(c, rates) for c in claims]
    write_jsonl_ledger(findings, ledger_path)

    summary = {
        "total_claims": len(findings),
        "red": sum(1 for f in findings if f.risk_level == "RED"),
        "yellow": sum(1 for f in findings if f.risk_level == "YELLOW"),
        "green": sum(1 for f in findings if f.risk_level == "GREEN"),
        "ledger": str(ledger_path),
    }
    print(json.dumps(summary, indent=2))
    return 0


def cmd_report(ledger_path: Path, output_html_path: Path, title: str) -> int:
    out = write_executive_report(ledger_path=ledger_path, output_html_path=output_html_path, title=title)
    print(json.dumps({"report": str(out), "ledger": str(ledger_path)}, indent=2))
    return 0


def cmd_deadlines(claims_path: Path, output_path: Path, as_of_str: str | None, fmt: str) -> int:
    claims = load_claims_batch(claims_path)
    as_of = date.fromisoformat(as_of_str) if as_of_str else date.today()
    out = export_deadlines_summary(claims=claims, output_path=output_path, as_of=as_of, fmt=fmt)
    print(json.dumps({"deadlines_report": str(out), "count": len(claims), "format": fmt}, indent=2))
    return 0


def cmd_tui(ledger_path: Path) -> int:
    return launch_ledger_tui(ledger_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="keystone-beta", description="Keystone Health Forensic Navigator Beta")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Write sample MPFS rates, claim fixtures, and NCCI PTP pairs")
    p_init.add_argument("--data-dir", type=Path, default=Path("data"))

    p_audit = sub.add_parser("audit", help="Audit a JSON or CSV batch of claims into a JSONL ledger")
    p_audit.add_argument("--claims", type=Path, required=True)
    p_audit.add_argument("--rates", type=Path, required=True)
    p_audit.add_argument("--ncci", type=Path, default=None)
    p_audit.add_argument("--ledger", type=Path, default=Path("data/audit_ledger.jsonl"))
    p_audit.add_argument("--as-of", type=str, default=None, help="ISO date YYYY-MM-DD")

    p_report = sub.add_parser("report", help="Generate standalone HTML executive summary from a JSONL ledger")
    p_report.add_argument("--ledger", type=Path, required=True)
    p_report.add_argument("--output", type=Path, default=Path("data/executive_summary.html"))
    p_report.add_argument("--title", type=str, default="Keystone Health Executive Audit Summary")

    p_deadlines = sub.add_parser("deadlines", help="Export PA SOL and IRS 501(r) FAP deadline summary (JSON/CSV)")
    p_deadlines.add_argument("--claims", type=Path, required=True)
    p_deadlines.add_argument("--output", type=Path, default=Path("data/deadlines_summary.json"))
    p_deadlines.add_argument("--as-of", type=str, default=None, help="ISO date YYYY-MM-DD")
    p_deadlines.add_argument("--format", type=str, default="json", choices=["json", "csv"])

    p_tui = sub.add_parser("tui", help="Browse JSONL ledger findings and risk tiers in a curses TUI")
    p_tui.add_argument("--ledger", type=Path, default=Path("data/audit_ledger.jsonl"))

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "init":
        return cmd_init(args.data_dir)
    if args.command == "audit":
        return cmd_audit(args.claims, args.rates, args.ledger, args.as_of, args.ncci)
    if args.command == "report":
        return cmd_report(args.ledger, args.output, args.title)
    if args.command == "deadlines":
        return cmd_deadlines(args.claims, args.output, args.as_of, args.format)
    if args.command == "tui":
        return cmd_tui(args.ledger)
    return 1


if __name__ == "__main__":
    sys.exit(main())
def run_interactive_cli(records: list[dict], ledger_path: str | Path | None = None) -> int:
    """Entry point for interactive TUI mode from the CLI."""
    from . import tui

    if not hasattr(tui, "run_interactive_session"):
        print(
            tui.render_feedback_and_next_steps(
                "WARN",
                "Interactive session helper unavailable; showing summary only.",
                ["Run `pytest -v` and inspect `src/keystone_beta/tui.py`."],
            )
        )
        return 1
    return tui.run_interactive_session(records, ledger_path=ledger_path)
