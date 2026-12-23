"""The last check before the database: values it would keep but could never give back.

Requests are checked field by field in ``app.schemas.base``. Numbers also come from
files, slicer settings and printers, through dozens of parsers, and one missed parser
is enough to break a person's lists for good. Here nothing can go around the check.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

# PostgreSQL class 22 is "data exception": a number out of the column's range, a NUL
# character in text, JSON holding a token that is not JSON.
_DATA_EXCEPTION_CLASS = "22"

# A row with the same unique value, a deadlock, a transaction overtaken by another.
_OVERTAKEN_STATES = {"23505", "40P01", "40001"}


class UnstorableValueError(ValueError):
    """A statement carried an infinity or a NaN."""


def _check(parameters: Any) -> None:
    """One row of parameters, a list of rows, or an array inside a row."""
    for value in parameters.values() if isinstance(parameters, dict) else parameters or ():
        if isinstance(value, (tuple, list, dict)):
            _check(value)
        elif type(value) in (float, Decimal) and not math.isfinite(value):
            raise UnstorableValueError("a non-finite number must not reach the database")


@event.listens_for(Engine, "before_cursor_execute")
def _refuse_non_finite_numbers(_conn, _cursor, _statement, parameters, *_rest) -> None:
    _check(parameters)


def is_overtaken(error: DBAPIError) -> bool:
    """Whether another request got there first, so this one has nothing left to do."""
    return str(getattr(error.orig, "sqlstate", None) or "") in _OVERTAKEN_STATES


def is_refused_value(error: DBAPIError) -> bool:
    """Whether the database refused a value, as opposed to failing for its own reasons."""
    original = error.orig
    if str(getattr(original, "sqlstate", None) or "").startswith(_DATA_EXCEPTION_CLASS):
        return True
    # Values the driver cannot even encode (an integer beyond the column's width) are
    # refused before they are sent and carry no SQLSTATE.
    cause = getattr(original, "__cause__", None)
    return type(cause).__name__ == "DataError" and isinstance(cause, ValueError)
