from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

import pytest

from src.sol_rule import (
    FindingSeverity,
    StatuteOfLimitationsRule,
    add_months_clamped,
    add_years_clamped,
    clamp_month_end,
)


@dataclass(frozen=True)
class AuditRecord:
    breach_date: date
    audit_as_of_date: date
    last_payment_date: Optional[date] = None
    written_ack_date: Optional[date] = None
    tolling_pause_days: int = 0


def _expected_expiration(rec: AuditRecord, sol_years: int) -> tuple[date, date]:
    activity_dates = [d for d in (rec.last_payment_date, rec.written_ack_date) if d is not None]
    accrual_date = max([rec.breach_date, *activity_dates])
    exp_date = add_years_clamped(accrual_date, sol_years) + timedelta(days=rec.tolling_pause_days)
    return accrual_date, exp_date


def test_accrual_start_selection() -> None:
    rule = StatuteOfLimitationsRule(sol_years=4)
    # Earlier breach (2020-01-10) and payment (2021-07-20) superseded by written ack (2022-01-05).
    # Expiration: 2022-01-05 + 4y = 2026-01-05; as of 2026-01-05 -> not expired; as of 2026-01-06 -> expired.
    rec_not_expired = AuditRecord(
        breach_date=date(2020, 1, 10),
        audit_as_of_date=date(2026, 1, 5),
        last_payment_date=date(2021, 7, 20),
        written_ack_date=date(2022, 1, 5),
        tolling_pause_days=0,
    )
    accrual, exp = _expected_expiration(rec_not_expired, rule.sol_years)
    assert accrual == date(2022, 1, 5)
    assert exp == date(2026, 1, 5)
    assert rule.evaluate(rec_not_expired) is None

    rec_expired = AuditRecord(
        breach_date=date(2020, 1, 10),
        audit_as_of_date=date(2026, 1, 6),
        last_payment_date=date(2021, 7, 20),
        written_ack_date=date(2022, 1, 5),
        tolling_pause_days=0,
    )
    finding = rule.evaluate(rec_expired)
    assert finding is not None
    assert finding.severity == FindingSeverity.WARNING
    assert finding.metadata["accrual_date"] == "2022-01-05"
    assert finding.metadata["expiration_date"] == "2026-01-05"


def test_tolling_and_restart_rules() -> None:
    rule = StatuteOfLimitationsRule(sol_years=4)
    # Last payment 2022-03-15 -> +4y = 2026-03-15; +180 days = 2026-09-11.
    on_deadline = AuditRecord(
        breach_date=date(2021, 11, 1),
        audit_as_of_date=date(2026, 9, 11),
        last_payment_date=date(2022, 3, 15),
        written_ack_date=None,
        tolling_pause_days=180,
    )
    accrual, exp = _expected_expiration(on_deadline, rule.sol_years)
    assert accrual == date(2022, 3, 15)
    assert exp == date(2026, 9, 11)
    assert rule.evaluate(on_deadline) is None

    after_deadline = AuditRecord(
        breach_date=date(2021, 11, 1),
        audit_as_of_date=date(2026, 9, 12),
        last_payment_date=date(2022, 3, 15),
        written_ack_date=None,
        tolling_pause_days=180,
    )
    finding = rule.evaluate(after_deadline)
    assert finding is not None
    assert finding.severity == FindingSeverity.WARNING
    assert finding.metadata["expiration_date"] == "2026-09-11"


def test_boundary_dates_and_leap_year_clamping() -> None:
    assert not calendar.isleap(2025)
    rule_1y = StatuteOfLimitationsRule(sol_years=1)

    # Leap-day breach 2024-02-29 + 1y clamps to 2025-02-28.
    leap_on_boundary = AuditRecord(
        breach_date=date(2024, 2, 29),
        audit_as_of_date=date(2025, 2, 28),
        tolling_pause_days=0,
    )
    _, leap_exp = _expected_expiration(leap_on_boundary, rule_1y.sol_years)
    assert leap_exp == date(2025, 2, 28)
    assert rule_1y.evaluate(leap_on_boundary) is None

    leap_after_boundary = AuditRecord(
        breach_date=date(2024, 2, 29),
        audit_as_of_date=date(2025, 3, 1),
        tolling_pause_days=0,
    )
    finding = rule_1y.evaluate(leap_after_boundary)
    assert finding is not None
    assert finding.severity == FindingSeverity.VIOLATION
    assert finding.metadata["expiration_date"] == "2025-02-28"

    # Helper check for month-end clamping Jan 31 -> Feb 28 in non-leap 2025.
    assert clamp_month_end(2025, 2, 31) == date(2025, 2, 28)
    assert add_months_clamped(date(2025, 1, 31), 1) == date(2025, 2, 28)


def test_rule_avoids_false_positive_on_recent_payment() -> None:
    rule = StatuteOfLimitationsRule()
    rule.configure({"sol_years": 4})
    rec = AuditRecord(
        breach_date=date(2019, 6, 1),
        audit_as_of_date=date(2026, 12, 5),
        last_payment_date=date(2024, 5, 1),
    )
    assert rule.evaluate(rec) is None

    with pytest.raises(ValueError, match="unknown config keys"):
        rule.configure({"sol_yeras": 4})


def test_rule_emits_violation_and_manual_review_when_expired() -> None:
    rule = StatuteOfLimitationsRule()
    violation = rule.evaluate(
        AuditRecord(breach_date=date(2020, 1, 1), audit_as_of_date=date(2026, 12, 5))
    )
    assert violation is not None
    assert violation.severity == FindingSeverity.VIOLATION
    assert violation.recommended_template_id == "TEMPLATE_B"

    review = rule.evaluate(
        AuditRecord(
            breach_date=date(2018, 1, 1),
            audit_as_of_date=date(2026, 12, 5),
            written_ack_date=date(2019, 6, 1),
        )
    )
    assert review is not None
    assert review.severity == FindingSeverity.WARNING
    assert review.metadata["manual_review_code"] == "SOL_MANUAL_REVIEW_PAYMENT_ACK"
