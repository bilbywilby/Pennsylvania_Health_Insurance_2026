from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import io
import sys
from typing import Any, Callable, Sequence

LAW_CHOICES = (
    "act42",
    "act54",
    "miar",
    "minor",
    "NSA",
    "ACT42",
    "ACT54",
    "ERISA",
    "ACA",
    "PA_UIE",
)
DEFAULT_INSURER = "Pennie / Health Plan"
DEFAULT_HARDSHIP = "involuntary reduction in household income"
DEFAULT_BARRIER = "standard SEP enrollment barrier"


def utc_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def validate_iso_date(value: str) -> str:
    cleaned = value.strip()
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Invalid --date value (expected YYYY-MM-DD): {value}") from exc
    return parsed.strftime("%Y-%m-%d")


@dataclass
class LetterContext:
    patient_name: str
    identifier: str = ""
    insurer_name: str = DEFAULT_INSURER
    claim_id: str = ""
    law: str = "act42"
    date: str = field(default_factory=utc_today_str)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def insurer(self) -> str:
        return self.insurer_name


def parse_details(pairs: Sequence[str] | None) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not pairs:
        return parsed
    for item in pairs:
        if "=" not in item:
            raise ValueError(f"Invalid --detail entry (expected key=value): {item}")
        key, val = item.split("=", 1)
        clean_key = key.strip()
        if not clean_key:
            raise ValueError(f"Invalid --detail entry (empty key): {item}")
        parsed[clean_key] = val.strip()
    return parsed


def _format_details(
    details: dict[str, Any] | None, defaults: dict[str, Any] | None = None
) -> list[str]:
    merged: dict[str, Any] = {}
    if defaults:
        merged.update(defaults)
    if details:
        for key, val in details.items():
            if val is not None and str(val) != "":
                merged[key] = val
    return [f"{key}: {val}" for key, val in merged.items()]


def _header_lines(ctx: LetterContext, subject: str, law_label: str) -> list[str]:
    lines = [
        f"Date: {ctx.date}",
        "To Whom It May Concern",
        f"Insurer: {ctx.insurer_name}",
        f"Patient Name: {ctx.patient_name}",
    ]
    if ctx.identifier:
        lines.append(f"Identifier: {ctx.identifier}")
    if ctx.claim_id:
        lines.append(f"Claim ID: {ctx.claim_id}")
    lines.extend([
        f"Law: {law_label}",
        f"Subject: {subject}",
    ])
    return lines


def _footer_lines(ctx: LetterContext) -> list[str]:
    return [
        "Sincerely,",
        f"Advocacy Submission for {ctx.patient_name}",
    ]


def _compose_letter(
    ctx: LetterContext,
    subject: str,
    law_label: str,
    detail_defaults: dict[str, Any] | None = None,
) -> str:
    lines = _header_lines(ctx, subject, law_label)
    lines.extend(_format_details(ctx.details, detail_defaults))
    lines.extend(_footer_lines(ctx))
    return "\n".join(lines) + "\n"


def generate_act42_sep(ctx: LetterContext) -> str:
    return _compose_letter(
        ctx,
        subject="Pennsylvania Act 42 of 2019 Special Enrollment Period (SEP) Request",
        law_label="Act 42 of 2019",
        detail_defaults={"barrier_description": DEFAULT_BARRIER},
    )


def generate_act54_subsidy_appeal(ctx: LetterContext) -> str:
    return _compose_letter(
        ctx,
        subject="Pennsylvania Act 54 of 2024 MAGI and Cost-Sharing Reduction (CSR) Subsidy Appeal",
        law_label="Act 54 of 2024",
        detail_defaults={"hardship_reason": DEFAULT_HARDSHIP},
    )


def generate_miar_eligibility_appeal(ctx: LetterContext) -> str:
    return _compose_letter(
        ctx,
        subject=(
            "Marketplace Integrity and Affordability Rule (45 C.F.R. § 155.320) "
            "Eligibility Appeal - October 1, 2026"
        ),
        law_label="45 C.F.R. § 155.320",
    )


def generate_minor_confidentiality_request(ctx: LetterContext) -> str:
    return _compose_letter(
        ctx,
        subject=(
            "Confidential Communications & Explanation of Benefits Request "
            "(35 P.S. § 10101 / 35 P.S. § 10101.1)"
        ),
        law_label="35 P.S. § 10101 / 35 P.S. § 10101.1",
    )


_LETTER_DISPATCH: dict[str, Callable[[LetterContext], str]] = {
    "act42": generate_act42_sep,
    "act54": generate_act54_subsidy_appeal,
    "miar": generate_miar_eligibility_appeal,
    "minor": generate_minor_confidentiality_request,
}


def render_letter(ctx: LetterContext) -> str:
    law_norm = (ctx.law or "").strip().lower()
    handler = _LETTER_DISPATCH.get(law_norm)
    if handler is not None:
        return handler(ctx)
    return _compose_letter(
        ctx,
        subject=f"Statutory Framework Review ({ctx.law})",
        law_label=ctx.law,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="generate_advocacy_letter.py",
        description="Generate medical billing and insurance appeal advocacy letters.",
    )
    parser.add_argument("--law", required=True, choices=LAW_CHOICES, help="Applicable statute or framework")
    parser.add_argument("--patient", required=True, help="Patient identifier or name")
    parser.add_argument("--id", required=True, dest="claim_id", help="Claim or appeal reference ID")
    parser.add_argument("--insurer", default=DEFAULT_INSURER, help="Insurer name")
    parser.add_argument(
        "--date",
        default=None,
        help="Letter date in YYYY-MM-DD (UTC default)",
    )
    parser.add_argument("--detail", action="append", default=[], help="Additional key=value context")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args_list = list(argv) if argv is not None else sys.argv[1:]
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    old_stdout = sys.stdout
    old_stderr = sys.stderr
    try:
        sys.stdout = out_buf
        sys.stderr = err_buf
        args = parser.parse_args(args_list)
    except SystemExit as exc:
        combined = out_buf.getvalue() + err_buf.getvalue()
        if combined:
            old_stdout.write(combined)
        return exc.code if isinstance(exc.code, int) else 0
    finally:
        sys.stdout = old_stdout
        sys.stderr = old_stderr

    try:
        details = parse_details(args.detail)
        letter_date = validate_iso_date(args.date) if args.date is not None else utc_today_str()
    except ValueError as exc:
        sys.stdout.write(f"Error: {exc}\n")
        return 1

    ctx = LetterContext(
        patient_name=args.patient,
        identifier=args.claim_id,
        insurer_name=args.insurer,
        claim_id=args.claim_id,
        law=args.law,
        date=letter_date,
        details=details,
    )
    sys.stdout.write(render_letter(ctx))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
