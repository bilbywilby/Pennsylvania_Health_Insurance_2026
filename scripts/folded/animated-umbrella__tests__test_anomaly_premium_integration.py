"""Integration and unit test suite for anomaly and effective premium calculations.

Covers:
  - Part A: Decimal and statistical logic for effective premium calculation
  - Part B: Concurrency isolation across independent worker contexts
  - Part C: Configuration precedence and input boundary validation

Run: pytest scripts/folded/animated-umbrella__tests__test_anomaly_premium_integration.py -v
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Iterable, Mapping, Optional


@dataclass(frozen=True)
class PremiumInput:
    """Normalized inputs for calculating an effective monthly premium."""

    base_premium: Decimal
    aptc_credit: Decimal = Decimal("0.00")
    csr_adjustment: Decimal = Decimal("0.00")
    rating_factor: Decimal = Decimal("1.0000")
    tobacco_surcharge: Decimal = Decimal("0.00")


def _to_decimal(value: Decimal | int | float | str) -> Decimal:
    """Convert numeric values into a Decimal safely without float artifacts."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ValueError("Numeric input must be finite")
        return Decimal(str(value))
    return Decimal(str(value))


def _quantize_cents(amount: Decimal) -> Decimal:
    """Round a Decimal amount to two decimal places using half-up rounding."""
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_effective_premium(
    base_premium: Decimal | int | float | str,
    aptc_credit: Decimal | int | float | str = Decimal("0.00"),
    csr_adjustment: Decimal | int | float | str = Decimal("0.00"),
    rating_factor: Decimal | int | float | str = Decimal("1.0000"),
    tobacco_surcharge: Decimal | int | float | str = Decimal("0.00"),
) -> Decimal:
    """Calculate the net effective monthly premium after credits and adjustments.

    Flooring prevents negative effective premiums when subsidy credits exceed
    the adjusted gross premium.
    """
    base = _to_decimal(base_premium)
    aptc = _to_decimal(aptc_credit)
    csr = _to_decimal(csr_adjustment)
    factor = _to_decimal(rating_factor)
    surcharge = _to_decimal(tobacco_surcharge)

    if base < Decimal("0.00"):
        raise ValueError("base_premium cannot be negative")
    if aptc < Decimal("0.00"):
        raise ValueError("aptc_credit cannot be negative")
    if factor <= Decimal("0.00"):
        raise ValueError("rating_factor must be positive")
    if surcharge < Decimal("0.00"):
        raise ValueError("tobacco_surcharge cannot be negative")

    gross_adjusted = (base * factor) + surcharge + csr
    net_premium = max(Decimal("0.00"), gross_adjusted - aptc)
    return _quantize_cents(net_premium)


def resolve_effective_premium_from_config(
    record: Mapping[str, object],
    defaults: Optional[Mapping[str, object]] = None,
) -> Decimal:
    """Resolve effective premium with record fields taking precedence over defaults."""
    merged: dict[str, object] = {}
    if defaults:
        merged.update(defaults)
    merged.update(record)

    return calculate_effective_premium(
        base_premium=merged.get("base_premium", "0.00"),  # type: ignore[arg-type]
        aptc_credit=merged.get("aptc_credit", "0.00"),  # type: ignore[arg-type]
        csr_adjustment=merged.get("csr_adjustment", "0.00"),  # type: ignore[arg-type]
        rating_factor=merged.get("rating_factor", "1.0000"),  # type: ignore[arg-type]
        tobacco_surcharge=merged.get("tobacco_surcharge", "0.00"),  # type: ignore[arg-type]
    )


def evaluate_batch_isolation(items: Iterable[PremiumInput], workers: int = 4) -> list[Decimal]:
    """Evaluate a batch of PremiumInput records concurrently without shared mutation."""
    records = list(items)
    if not records:
        return []

    def _run_one(item: PremiumInput) -> Decimal:
        return calculate_effective_premium(
            base_premium=item.base_premium,
            aptc_credit=item.aptc_credit,
            csr_adjustment=item.csr_adjustment,
            rating_factor=item.rating_factor,
            tobacco_surcharge=item.tobacco_surcharge,
        )

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(_run_one, records))


def test_effective_premium_standard_and_floored() -> None:
    assert calculate_effective_premium("550.00", aptc_credit="175.00") == Decimal("375.00")
    assert calculate_effective_premium("300.00", aptc_credit="450.00") == Decimal("0.00")


def test_effective_premium_rating_factor_and_surcharge() -> None:
    result = calculate_effective_premium(
        base_premium="400.00",
        aptc_credit="50.00",
        csr_adjustment="10.00",
        rating_factor="1.2500",
        tobacco_surcharge="25.00",
    )
    assert result == Decimal("485.00")


def test_effective_premium_rejects_invalid_inputs() -> None:
    try:
        calculate_effective_premium("-10.00")
        assert False, "Expected ValueError for negative base_premium"
    except ValueError:
        pass

    try:
        calculate_effective_premium("400.00", rating_factor="0.00")
        assert False, "Expected ValueError for non-positive rating_factor"
    except ValueError:
        pass


def test_config_precedence_and_concurrent_isolation() -> None:
    defaults = {
        "base_premium": "500.00",
        "aptc_credit": "100.00",
        "csr_adjustment": "0.00",
        "rating_factor": "1.0000",
        "tobacco_surcharge": "0.00",
    }
    override = {"aptc_credit": "120.00", "tobacco_surcharge": "15.00"}
    assert resolve_effective_premium_from_config(override, defaults) == Decimal("395.00")

    batch = [
        PremiumInput(base_premium=Decimal("420.00") + Decimal(idx), aptc_credit=Decimal("60.00"))
        for idx in range(12)
    ]
    expected = [Decimal("360.00") + Decimal(idx) for idx in range(12)]
    assert evaluate_batch_isolation(batch, workers=4) == expected
