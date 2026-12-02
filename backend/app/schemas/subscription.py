"""Subscription and waitlist response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class PlanInterestResponse(BaseModel):
    status: str
    interested_at: datetime | None


class PrinterLimitResponse(BaseModel):
    """Where the person stands against the free tier's printer boundary."""

    # "off": nothing is shown. "observe": shown, nothing is restricted.
    mode: str
    free_printers: int
    live_printers: int
    over_limit: bool
    # The one-time message is still owed.
    notice_pending: bool


class PrinterLimitSettings(BaseModel):
    # Enforcing the boundary is a later step and not a value this accepts.
    mode: Literal["off", "observe"]
    free_printers: int = Field(ge=1, le=1000)

    model_config = {"extra": "forbid"}
