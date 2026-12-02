"""PA 42 Pa.C.S. § 5525(a) SOL and IRS Section 501(r) FAP deadline evaluator and exporter."""

from __future__ import annotations

import csv
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable

from keystone_beta.auditor import PA_SOL_YEARS, add_years


@dataclass(frozen=True)
class DeadlineSummaryRecord:
    """Evaluated SOL and 501(r) FAP status for a single claim."""

    claim_id: str
    rating_area: str
    cpt_code: str
    due_date: str | None
    sol_cutoff_date: str | None
    sol_status: str  # "TIME_BARRED", "APPROACHING_90D", "ACTIVE", "NO_DUE_DATE"
    days_to_sol_cutoff: int | None
    nonprofit_hospital: bool
    first_statement_date: str | None
    fap_deadline_date: str | None
    fap_window_status: str  # "OPEN_240D", "CLOSED", "NOT_APPLICABLE"
    days_remaining_fap: int | None
    overall_deadline_urgency: str  # "HIGH", "MEDIUM", "LOW"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_claim_deadlines(claim: dict[str, Any], as_of: date) -> DeadlineSummaryRecord:
    """Compute PA 4-year SOL and IRS 501(r) 240-day FAP deadlines for a claim."""
    claim_id = str(claim.get("claim_id", "UNKNOWN"))
    rating_area = str(claim.get("rating_area", "RA4")).upper()
    cpt_code = str(claim.get("cpt_code", "")).strip()

    due_raw = claim.get("due_date")
    if due_raw:
        due_dt = date.fromisoformat(str(due_raw).strip())
        sol_dt = add_years(due_dt, PA_SOL_YEARS)
        days_to_sol = (sol_dt - as_of).days
        if as_of >= sol_dt:
            sol_status = "TIME_BARRED"
        elif days_to_sol <= 90:
            sol_status = "APPROACHING_90D"
        else:
            sol_status = "ACTIVE"
        due_str: str | None = due_dt.isoformat()
        sol_str: str | None = sol_dt.isoformat()
    else:
        due_str = None
        sol_str = None
        days_to_sol = None
        sol_status = "NO_DUE_DATE"

    nonprofit = bool(claim.get("nonprofit_hospital", False))
    stmt_raw = claim.get("first_statement_date")
    if nonprofit and stmt_raw:
        stmt_dt = date.fromisoformat(str(stmt_raw).strip())
        fap_dt = stmt_dt + timedelta(days=240)
        days_fap = (fap_dt - as_of).days
        fap_status = "OPEN_240D" if as_of <= fap_dt else "CLOSED"
        stmt_str: str | None = stmt_dt.isoformat()
        fap_str: str | None = fap_dt.isoformat()
    else:
        stmt_str = str(stmt_raw).strip() if stmt_raw else None
        fap_str = None
        days_fap = None
        fap_status = "NOT_APPLICABLE"

    if sol_status == "TIME_BARRED":
        urgency = "HIGH"
    elif sol_status == "APPROACHING_90D" or fap_status == "OPEN_240D":
        urgency = "MEDIUM"
    else:
        urgency = "LOW"

    return DeadlineSummaryRecord(
        claim_id=claim_id,
        rating_area=rating_area,
        cpt_code=cpt_code,
        due_date=due_str,
        sol_cutoff_date=sol_str,
        sol_status=sol_status,
        days_to_sol_cutoff=days_to_sol,
        nonprofit_hospital=nonprofit,
        first_statement_date=stmt_str,
        fap_deadline_date=fap_str,
        fap_window_status=fap_status,
        days_remaining_fap=days_fap,
        overall_deadline_urgency=urgency,
    )


def _atomic_write_text(target_path: Path, content: str) -> Path:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(target_path.parent, 0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.", dir=str(target_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return target_path


def export_deadlines_summary(
    claims: Iterable[dict[str, Any]],
    output_path: Path,
    as_of: date,
    fmt: str = "json",
) -> Path:
    """Export SOL and 501(r) deadline summary as JSON or CSV atomically."""
    records = [evaluate_claim_deadlines(c, as_of=as_of).to_dict() for c in claims]
    normalized_fmt = fmt.strip().lower()

    if normalized_fmt == "json":
        payload = {
            "as_of": as_of.isoformat(),
            "statute_sol": "42 Pa.C.S. § 5525(a) (4 years)",
            "charity_care_rule": "IRS Section 501(r) (240-day FAP window)",
            "count": len(records),
            "records": records,
        }
        return _atomic_write_text(output_path, json.dumps(payload, indent=2) + "\n")

    if normalized_fmt == "csv":
        fieldnames = [
            "claim_id",
            "rating_area",
            "cpt_code",
            "due_date",
            "sol_cutoff_date",
            "sol_status",
            "days_to_sol_cutoff",
            "nonprofit_hospital",
            "first_statement_date",
            "fap_deadline_date",
            "fap_window_status",
            "days_remaining_fap",
            "overall_deadline_urgency",
        ]
        import io

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in records:
            writer.writerow({k: ("" if row[k] is None else row[k]) for k in fieldnames})
        return _atomic_write_text(output_path, buf.getvalue())

    raise ValueError(f"Unsupported deadline export format: {fmt}")
