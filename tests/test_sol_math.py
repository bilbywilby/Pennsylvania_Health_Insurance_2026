"""Pytest template for multi-jurisdictional medical debt SOL math."""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable, Optional

import pytest


@dataclass(frozen=True)
class DisputeCase:
    case_id: str
    jurisdiction: str
    claim_type: str
    service_date: date
    first_bill_date: Optional[date] = None
    final_statement_date: Optional[date] = None
    discovery_date: Optional[date] = None
    last_payment_date: Optional[date] = None
    written_ack_date: Optional[date] = None
    tolling_pause_days: int = 0
    sol_months_or_days: tuple = ("years", 4)


def _clamp_month_end(year: int, month: int, day: int) -> int:
    return min(day, calendar.monthrange(year, month)[1])


def _add_months(d: date, months: int) -> date:
    total = d.month - 1 + months
    y, m = d.year + total // 12, total % 12 + 1
    return date(y, m, _clamp_month_end(y, m, d.day))


def _add_years(d: date, years: int) -> date:
    return _add_months(d, years * 12)


def _fallback_evaluate_sol(
    case: DisputeCase, as_of: date
) -> dict[str, object]:
    candidates = [case.service_date]
    for d in (case.first_bill_date, case.final_statement_date,
              case.last_payment_date, case.written_ack_date):
        if d:
            candidates.append(d)
    accrual = max(candidates)
    unit, val = case.sol_months_or_days
    if unit == "years":
        deadline = _add_years(accrual, val)
    else:
        deadline = _add_months(accrual, val)
    if case.tolling_pause_days:
        deadline = deadline + timedelta(days=case.tolling_pause_days)
    return {
        "accrual_start": accrual,
        "deadline": deadline,
        "expired_on_as_of": as_of > deadline,
    }


_IMPLS = {"reference": _fallback_evaluate_sol}
try:
    from src.sol_engine import evaluate_sol as _engine
except ModuleNotFoundError as exc:
    if exc.name not in ("src", "src.sol_engine"):
        raise
else:
    _IMPLS["engine"] = _engine


@pytest.fixture(params=list(_IMPLS))
def sol_evaluator(request):
    return _IMPLS[request.param]


@pytest.mark.parametrize(
    ("jurisdiction", "claim_type", "service_dt", "bill_dt",
     "stmt_dt", "disc_dt", "expected_accrual"),
    [
        ("PA", "contract_debt", date(2022, 1, 10), date(2022, 2, 1),
         date(2022, 3, 15), None, date(2022, 3, 15)),
        ("PA", "medical_debt", date(2023, 6, 1), date(2023, 7, 1),
         date(2023, 8, 15), None, date(2023, 8, 15)),
        ("TX", "contract_debt", date(2021, 5, 1), date(2021, 6, 1),
         None, None, date(2021, 6, 1)),
    ],
)
def test_accrual_start_selection(
    sol_evaluator, jurisdiction, claim_type, service_dt,
    bill_dt, stmt_dt, disc_dt, expected_accrual,
):
    case = DisputeCase(
        case_id="accrual-check",
        jurisdiction=jurisdiction,
        claim_type=claim_type,
        service_date=service_dt,
        first_bill_date=bill_dt,
        final_statement_date=stmt_dt,
        discovery_date=disc_dt,
    )
    res = sol_evaluator(case, date(2026, 12, 4))
    assert res["accrual_start"] == expected_accrual


@pytest.mark.parametrize(
    ("payment_dt", "ack_dt", "pause_days", "expected_deadline"),
    [
        (None, None, 0, date(2026, 3, 15)),
        (date(2024, 6, 1), None, 0, date(2028, 6, 1)),
        (None, date(2025, 1, 15), 0, date(2029, 1, 15)),
        (None, None, 180, date(2026, 9, 11)),
    ],
)
def test_tolling_and_restart_rules(
    sol_evaluator, payment_dt, ack_dt, pause_days, expected_deadline,
):
    case = DisputeCase(
        case_id="tolling-check",
        jurisdiction="PA",
        claim_type="contract_debt",
        service_date=date(2022, 1, 10),
        first_bill_date=date(2022, 2, 1),
        final_statement_date=date(2022, 3, 15),
        last_payment_date=payment_dt,
        written_ack_date=ack_dt,
        tolling_pause_days=pause_days,
        sol_months_or_days=("years", 4),
    )
    res = sol_evaluator(case, date(2026, 12, 4))
    assert res["deadline"] == expected_deadline


@pytest.mark.parametrize(
    ("accrual_dt", "as_of_dt", "expected_expired"),
    [
        (date(2024, 2, 29), date(2025, 2, 28), False),
        (date(2024, 2, 29), date(2025, 3, 1), True),
        (date(2025, 1, 31), date(2026, 1, 31), False),
        (date(2025, 1, 31), date(2026, 2, 1), True),
    ],
)
def test_boundary_dates_and_leap_year_clamping(
    sol_evaluator, accrual_dt, as_of_dt, expected_expired,
):
    case = DisputeCase(
        case_id="boundary-check",
        jurisdiction="PA",
        claim_type="contract_debt",
        service_date=accrual_dt,
        first_bill_date=accrual_dt,
        final_statement_date=accrual_dt,
        sol_months_or_days=("years", 1),
    )
    res = sol_evaluator(case, as_of_dt)
    assert res["expired_on_as_of"] is expected_expired
