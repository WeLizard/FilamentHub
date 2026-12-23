"""Numbers that arrive as text or JSON, and what of them may be stored.

``1e999``, ``inf`` and ``nan`` are all valid floats to Python and to PostgreSQL, and
none of them can be written back as JSON: one stored infinity makes every list that
includes the row fail until somebody repairs the database by hand. A finite but absurd
number does the same one step later, when a sum of a few of them overflows.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

# Far above any price, weight or length a person can mean, and far enough below the
# float limit that sums and products of accepted numbers stay finite.
MAX_NUMBER = 1e15


def is_storable(value: float | Decimal) -> bool:
    """Whether a number is finite and small enough to be kept and added up."""
    return math.isfinite(value) and abs(value) <= MAX_NUMBER


def parse_number(value: Any) -> float | None:
    """A number from free-form input, or None when the text does not hold a usable one."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value.strip().replace(",", ".") if isinstance(value, str) else value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if is_storable(number) else None
