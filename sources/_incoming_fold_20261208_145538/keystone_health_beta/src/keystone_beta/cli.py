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


def _render_audit_table(findings: list) -> str:
    headers = ["CLAIM_ID", "CPT", "FMV", "BILLED", "VAR%", "TIER", "RISK"]
    rows = []
    for item in findings:
        d = item.to_dict() if hasattr(item, "to_dict") else dict(item)
        fmv, billed, var = d.get("fmv_benchmark"), d.get("billed_amount"), d.get("variance_pct")
        rows.append([
            str(d.get("claim_id", "")),
            str(d.get("cpt_code", "")),
            "${:,.2f}".format(fmv) if isinstance(fmv, (int, float)) else "-",
            "${:,.2f}".format(billed) if isinstance(billed, (int, float)) else "-",
            "{:+.1f}%".format(var) if isinstance(var, (int, float)) else "-",
            str(d.get("pricing_tier", "-")),
            str(d.get("risk_level", "-")),
        ])
    widths = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(headers)]

    def line(cols):
        return "  ".join(col.ljust(widths[i]) for i, col in enumerate(cols)).rstrip()

    out = [line(headers), line(["-" * w for w in widths])] + [line(r) for r in rows]
    counts = {"RED": 0, "YELLOW": 0, "GREEN": 0}
    for r in rows:
        if r[6] in counts:
            counts[r[6]] += 1
    out.append("")
    out.append("{} claims  RED {}  YELLOW {}  GREEN {}".format(
        len(rows), counts["RED"], counts["YELLOW"], counts["GREEN"]))
    return "\n".join(out)


def cmd_audit(
    claims_path: Path,
    rates_path: Path,
    ledger_path: Path,
    as_of_str: str | None,
    ncci_path: Path | None = None,
    fmt: str = "json",
) -> int:
    rates = json.loads(rates_path.read_text(encoding="utf-8"))
    claims = load_claims_batch(claims_path)
    as_of = date.fromisoformat(as_of_str) if as_of_str else date.today()
    ncci_checker = NCCIPTPChecker.from_json_file(ncci_path) if ncci_path else NCCIPTPChecker()

    auditor = KeystoneForensicAuditor(as_of=as_of, ncci_checker=ncci_checker)
    from keystone_beta.auditor import MissingRateError
    import json as _json
    import sys as _sys
    findings = []
    for c in claims:
        try:
            findings.append(auditor.audit_claim(c, rates))
        except MissingRateError as exc:
            _sys.stderr.write(_json.dumps({
                "error": "missing_rate",
                "claim_id": str(c.get("claim_id")),
                "cpt_code": exc.cpt_code,
                "message": str(exc),
            }) + "\n")
            return 3
    write_jsonl_ledger(findings, ledger_path)

    summary = {
        "total_claims": len(findings),
        "red": sum(1 for f in findings if f.risk_level == "RED"),
        "yellow": sum(1 for f in findings if f.risk_level == "YELLOW"),
        "green": sum(1 for f in findings if f.risk_level == "GREEN"),
        "ledger": str(ledger_path),
    }
    if fmt == "table":
        print(_render_audit_table(findings))
    else:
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


def _version_string() -> str:
    try:
        from importlib.metadata import version as _dist_version
        ver = _dist_version('keystone-health-beta')
    except Exception:
        ver = "unknown"
    return "keystone-beta {} ({})".format(ver, Path(__file__).resolve().parent)


def cmd_doctor(data_dir: Path) -> int:
    import json
    import os
    import sys

    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})

    py = sys.version_info
    add("python_version", py >= (3, 10), f"{py.major}.{py.minor}.{py.micro}")
    add("package_import", True, str(Path(__file__).resolve().parent))

    try:
        from keystone_beta.ncci import NCCIPTPChecker
        checker = NCCIPTPChecker()
        count = None
        for attr in ("rules", "_rules", "pairs", "_pairs"):
            val = getattr(checker, attr, None)
            if val is not None and hasattr(val, "__len__"):
                count = len(val)
                break
        add("ncci_checker", count != 0, "loaded" if count is None else f"{count} rules")
    except Exception as exc:
        add("ncci_checker", False, f"{type(exc).__name__}: {exc}")

    try:
        from keystone_beta.auditor import PA_RATING_AREA_GPCI
        wanted = [f"RA{i}" for i in range(1, 10)]
        missing = [a for a in wanted if a not in PA_RATING_AREA_GPCI]
        add("gpci_table", not missing, "RA1-RA9 present" if not missing else "missing " + ", ".join(missing))
    except Exception as exc:
        add("gpci_table", False, f"{type(exc).__name__}: {exc}")

    target = Path(data_dir)
    probe = target.resolve()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    writable = probe.is_dir() and os.access(probe, os.W_OK)
    if writable and not target.exists():
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            writable = False
            add("data_dir_writable", False, f"{data_dir} ({exc})")
    if len([x for x in checks if x["name"] == "data_dir_writable"]) == 0:
        state = "writable" if writable else "NOT writable"
        add("data_dir_writable", writable, f"{data_dir} ({state})")

    ok = all(item["ok"] for item in checks)
    print(json.dumps({"ok": ok, "checks": checks}, indent=2))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="keystone-beta", description="Keystone Health Forensic Navigator Beta")
    parser.add_argument("--version", action="version", version=_version_string())
    sub = parser.add_subparsers(dest="command", required=True)

    p_doctor = sub.add_parser("doctor", help="Check installation health")
    p_doctor.add_argument("--data-dir", type=Path, default=Path("data"))

    p_init = sub.add_parser("init", help="Write sample MPFS rates, claim fixtures, and NCCI PTP pairs")
    p_init.add_argument("--data-dir", type=Path, default=Path("data"))

    p_audit = sub.add_parser("audit", help="Audit a JSON or CSV batch of claims into a JSONL ledger")
    p_audit.add_argument("--claims", type=Path, required=True)
    p_audit.add_argument("--rates", type=Path, required=True)
    p_audit.add_argument("--ncci", type=Path, default=None)
    p_audit.add_argument("--ledger", type=Path, default=Path("data/audit_ledger.jsonl"))
    p_audit.add_argument("--as-of", type=str, default=None, help="ISO date YYYY-MM-DD")
    p_audit.add_argument("--format", type=str, default="json", choices=["json", "table"], help="Summary output format")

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
    if args.command == "doctor":
        return cmd_doctor(args.data_dir)
    if args.command == "audit":
        return cmd_audit(args.claims, args.rates, args.ledger, args.as_of, args.ncci, args.format)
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
