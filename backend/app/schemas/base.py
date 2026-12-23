"""The base of every request model that carries numbers."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, field_validator

from app.core.numbers import MAX_NUMBER, is_storable


class BaseModel(PydanticBaseModel):
    """A model that takes no infinity, no NaN and no number too large to add up."""

    model_config = ConfigDict(allow_inf_nan=False)

    @field_validator("*", mode="after", check_fields=False)
    @classmethod
    def _number_is_storable(cls, value: Any) -> Any:
        if type(value) in (float, Decimal) and not is_storable(value):
            raise ValueError(f"number must be between -{MAX_NUMBER:g} and {MAX_NUMBER:g}")
        return value
