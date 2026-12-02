"""Standalone HTML executive summary generator for Keystone Health JSONL ledgers."""

from __future__ import annotations

import html
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def render_executive_html(records: list[dict[str, Any]], title: str = "Keystone Health Executive Audit Summary") -> str:
    """Render a self-contained HTML executive summary from ledger dictionaries."""
    total = len(records)
    red_count = sum(1 for r in records if str(r.get("risk_level", "")).upper() == "RED")
    yellow_count = sum(1 for r in records if str(r.get("risk_level", "")).upper() == "YELLOW")
    green_count = sum(1 for r in records if str(r.get("risk_level", "")).upper() == "GREEN")
    total_billed = sum(float(r.get("billed_amount", 0.0) or 0.0) for r in records)
    total_fmv = sum(float(r.get("fmv_benchmark", 0.0) or 0.0) for r in records)

    rows_html: list[str] = []
    for rec in records:
        claim_id = html.escape(str(rec.get("claim_id", "")))
        ra = html.escape(str(rec.get("rating_area", "")))
        cpt = html.escape(str(rec.get("cpt_code", "")))
        billed = float(rec.get("billed_amount", 0.0) or 0.0)
        fmv = float(rec.get("fmv_benchmark", 0.0) or 0.0)
        var_pct = float(rec.get("variance_pct", 0.0) or 0.0)
        tier = html.escape(str(rec.get("pricing_tier", "")))
        risk = html.escape(str(rec.get("risk_level", "")).upper())
        reasons_list = rec.get("reasons") or []
        reasons_text = html.escape("; ".join(str(x) for x in reasons_list)) if reasons_list else "None"

        rows_html.append(
            f"<tr>"
            f"<td>{claim_id}</td>"
            f"<td>{ra}</td>"
            f"<td>{cpt}</td>"
            f"<td>${billed:,.2f}</td>"
            f"<td>${fmv:,.2f}</td>"
            f"<td>{var_pct:+.2f}%</td>"
            f"<td>{tier}</td>"
            f"<td class=\"risk-{risk.lower()}\">{risk}</td>"
            f"<td>{reasons_text}</td>"
            f"</tr>"
        )

    table_body = "\n".join(rows_html) if rows_html else '<tr><td colspan="9">No audit records found.</td></tr>'
    escaped_title = html.escape(title)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escaped_title}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 2rem; color: #111827; background: #f9fafb; }}
  h1 {{ margin-bottom: 0.25rem; }}
  .subtitle {{ color: #4b5563; margin-bottom: 1.5rem; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 1rem; margin-bottom: 1.5rem; }}
  .card {{ background: #ffffff; border: 1px solid #e5e7eb; border-radius: 8px; padding: 1rem; }}
  .card-label {{ font-size: 0.8rem; color: #6b7280; text-transform: uppercase; }}
  .card-value {{ font-size: 1.4rem; font-weight: 700; margin-top: 0.25rem; }}
  table {{ width: 100%; border-collapse: collapse; background: #ffffff; border: 1px solid #e5e7eb; }}
  th, td {{ border: 1px solid #e5e7eb; padding: 0.6rem 0.75rem; text-align: left; font-size: 0.9rem; }}
  th {{ background: #f3f4f6; font-weight: 600; }}
  .risk-red {{ color: #991b1b; background: #fee2e2; font-weight: 700; }}
  .risk-yellow {{ color: #92400e; background: #fef3c7; font-weight: 700; }}
  .risk-green {{ color: #065f46; background: #d1fae5; font-weight: 700; }}
</style>
</head>
<body>
  <h1>{escaped_title}</h1>
  <div class="subtitle">Keystone Health Forensic Navigator Beta — Offline Audit Summary</div>
  <div class="cards">
    <div class="card"><div class="card-label">Total Claims</div><div class="card-value">{total}</div></div>
    <div class="card"><div class="card-label">RED Risk</div><div class="card-value">{red_count}</div></div>
    <div class="card"><div class="card-label">YELLOW Risk</div><div class="card-value">{yellow_count}</div></div>
    <div class="card"><div class="card-label">GREEN Risk</div><div class="card-value">{green_count}</div></div>
    <div class="card"><div class="card-label">Total Billed</div><div class="card-value">${total_billed:,.2f}</div></div>
    <div class="card"><div class="card-label">Total FMV</div><div class="card-value">${total_fmv:,.2f}</div></div>
  </div>
  <table>
    <thead>
      <tr>
        <th>Claim ID</th>
        <th>Rating Area</th>
        <th>CPT</th>
        <th>Billed</th>
        <th>FMV</th>
        <th>Variance</th>
        <th>Pricing Tier</th>
        <th>Risk Level</th>
        <th>Findings</th>
      </tr>
    </thead>
    <tbody>
      {table_body}
    </tbody>
  </table>
</body>
</html>
"""


def write_executive_report(ledger_path: Path, output_html_path: Path, title: str = "Keystone Health Executive Audit Summary") -> Path:
    """Read a JSONL audit ledger and atomically write a standalone HTML summary file."""
    records: list[dict[str, Any]] = []
    if ledger_path.exists():
        for raw_line in ledger_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if line:
                records.append(json.loads(line))

    html_content = render_executive_html(records, title=title)
    output_html_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(output_html_path.parent, 0o700)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{output_html_path.name}.", dir=str(output_html_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(html_content)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, output_html_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    return output_html_path
