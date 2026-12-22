"""Exact rounding, shared by every module that shows a computed decimal."""

import math
from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction


def round_half_up_2dp(numerator: int, denominator: int) -> Decimal:
    """The exact quotient to 2 decimal places, ties away from zero (3.125 -> 3.13)."""
    hundredths = Fraction(100 * numerator, denominator)
    rounded = math.floor(abs(hundredths) + Fraction(1, 2))
    return Decimal(rounded if hundredths >= 0 else -rounded).scaleb(-2)


def fdr_average(fdrs: Sequence[int]) -> Decimal | None:
    """The average difficulty over fixtures, or None when there are none."""
    return round_half_up_2dp(sum(fdrs), len(fdrs)) if fdrs else None
