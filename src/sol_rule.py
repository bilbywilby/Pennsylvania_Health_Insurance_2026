from __future__ import annotations

import calendar
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from enum import Enum
from typing import Any, Optional


class FindingSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    VIOLATION = "VIOLATION"


@dataclass
class AuditFinding:
    rule_id: str
    title: str
    severity: FindingSeverity
    statute_citation: str
    summary: str
    recommended_template_id: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)


def clamp_month_end(year: int, month: int, day: int) -> date:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last_day))


def add_years_clamped(d: date, years: int) -> date:
    return clamp_month_end(d.year + years, d.month, d.day)


def add_months_clamped(d: date, months: int) -> date:
    total_months = (d.year * 12 + (d.month - 1)) + months
    year, month_idx = divmod(total_months, 12)
    return clamp_month_end(year, month_idx + 1, d.day)


@dataclass
class BaseAuditRule:
    rule_id: str = "base_rule"
    enabled: bool = True

    def configure(self, params: dict[str, Any]) -> None:
        known_fields = {f.name for f in fields(self)}
        unknown = sorted(set(params) - known_fields)
        if unknown:
            raise ValueError(f"{self.rule_id}: unknown config keys {unknown}")
        for key, val in params.items():
            setattr(self, key, val)

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        raise NotImplementedError("Subclasses must implement evaluate()")


@dataclass
class StatuteOfLimitationsRule(BaseAuditRule):
    rule_id: str = "PA_SOL_CHECK"
    sol_years: int = 4
    statute_citation: str = "42 Pa.C.S. § 5525(a)"

    def evaluate(self, record: Any) -> Optional[AuditFinding]:
        if not self.enabled:
            return None

        breach_date: Optional[date] = getattr(record, "breach_date", None)
        if breach_date is None:
            raise ValueError("Record missing required breach_date for SOL evaluation")

        as_of: date = getattr(record, "audit_as_of_date")
        last_payment: Optional[date] = getattr(record, "last_payment_date", None)
        written_ack: Optional[date] = getattr(record, "written_ack_date", None)
        tolling_days: int = int(getattr(record, "tolling_pause_days", 0) or 0)

        activity_dates = [d for d in (last_payment, written_ack) if d is not None]
        accrual_date = max([breach_date, *activity_dates])
        exp_date = add_years_clamped(accrual_date, self.sol_years) + timedelta(days=tolling_days)

        if as_of <= exp_date:
            return None

        if activity_dates:
            return AuditFinding(
                rule_id=self.rule_id,
                title=f"SOL Expired - Manual Legal Review Required ({self.sol_years}-Year Window)",
                severity=FindingSeverity.WARNING,
                statute_citation=self.statute_citation,
                summary=(
                    f"Accrual {accrual_date.isoformat()} + {self.sol_years}y (+{tolling_days}d tolling) "
                    f"expired {exp_date.isoformat()} prior to {as_of.isoformat()}, with post-breach "
                    f"payment/acknowledgment activity requiring fact-specific legal review."
                ),
                recommended_template_id=None,
                metadata={
                    "manual_review_code": "SOL_MANUAL_REVIEW_PAYMENT_ACK",
                    "breach_date": breach_date.isoformat(),
                    "accrual_date": accrual_date.isoformat(),
                    "expiration_date": exp_date.isoformat(),
                    "tolling_pause_days": tolling_days,
                    "last_payment_date": last_payment.isoformat() if last_payment else None,
                    "written_ack_date": written_ack.isoformat() if written_ack else None,
                },
            )

        return AuditFinding(
            rule_id=self.rule_id,
            title=f"PA {self.sol_years}-Year Statute of Limitations Expired",
            severity=FindingSeverity.VIOLATION,
            statute_citation=self.statute_citation,
            summary=(
                f"Claim accrued {accrual_date.isoformat()} and expired {exp_date.isoformat()} "
                f"as of {as_of.isoformat()} under {self.statute_citation} / 12 C.F.R. § 1006.26."
            ),
            recommended_template_id="TEMPLATE_B",
            metadata={
                "breach_date": breach_date.isoformat(),
                "accrual_date": accrual_date.isoformat(),
                "expiration_date": exp_date.isoformat(),
                "tolling_pause_days": tolling_days,
                "is_expired": True,
            },
        )


class ConfigValidationError(ValueError):
    """Raised when rule configuration violates schema or range invariants."""


@dataclass
class ExtendedSolRule(StatuteOfLimitationsRule):
    """SOL rule extended with optional moratorium and variance-band parameters."""

    moratorium_days: int = 120
    pass_band_max: float = 15.0
    audit_band_max: float = 40.0

    def validate_invariants(self, config_key: str, source_label: str) -> None:
        if isinstance(self.sol_years, bool) or not isinstance(self.sol_years, int):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): sol_years must be an int, got {type(self.sol_years).__name__}"
            )
        if isinstance(self.moratorium_days, bool) or not isinstance(self.moratorium_days, int):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): moratorium_days must be an int, got {type(self.moratorium_days).__name__}"
            )
        if isinstance(self.pass_band_max, bool) or not isinstance(self.pass_band_max, (int, float)):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): pass_band_max must be a number, got {type(self.pass_band_max).__name__}"
            )
        if isinstance(self.audit_band_max, bool) or not isinstance(self.audit_band_max, (int, float)):
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): audit_band_max must be a number, got {type(self.audit_band_max).__name__}"
            )
        if self.sol_years < 1:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): sol_years must be >= 1, got {self.sol_years}"
            )
        if self.moratorium_days < 0:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): moratorium_days must be >= 0, got {self.moratorium_days}"
            )
        if self.pass_band_max < 0.0:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): pass_band_max must be >= 0.0, got {self.pass_band_max}"
            )
        if self.audit_band_max < self.pass_band_max:
            raise ConfigValidationError(
                f"[{source_label}] rule '{config_key}' ({self.rule_id}): audit_band_max ({self.audit_band_max}) "
                f"must be >= pass_band_max ({self.pass_band_max})"
            )
