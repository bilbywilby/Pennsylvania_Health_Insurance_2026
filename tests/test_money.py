"""Direct tests for the canonical money() rounding primitive in src.eob_reconciler."""

from __future__ import annotations

import unittest
from decimal import Decimal, InvalidOperation

from src.eob_reconciler import money


class TestMoneyHalfUp(unittest.TestCase):
    def test_half_up_positive_ties(self) -> None:
        self.assertEqual(money("1.005"), Decimal("1.01"))
        self.assertEqual(money("1.015"), Decimal("1.02"))
        self.assertEqual(money("0.005"), Decimal("0.01"))

    def test_no_tie_rounds_nearest(self) -> None:
        self.assertEqual(money(12.344), Decimal("12.34"))
        self.assertEqual(money("100.111"), Decimal("100.11"))
        self.assertEqual(money("0.444"), Decimal("0.44"))

    def test_half_up_rounds_away_from_zero_on_ties(self) -> None:
        self.assertEqual(money("-1.005"), Decimal("-1.01"))
        self.assertEqual(money("-2.675"), Decimal("-2.68"))

    def test_integers_and_decimals_pass_through(self) -> None:
        self.assertEqual(money(3), Decimal("3.00"))
        self.assertEqual(money(Decimal("7.1")), Decimal("7.10"))

    def test_garbage_raises_invalid_operation(self) -> None:
        with self.assertRaises(InvalidOperation):
            money("free")


if __name__ == "__main__":
    unittest.main()
