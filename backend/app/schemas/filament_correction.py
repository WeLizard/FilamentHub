"""Admin review schemas for shared filament correction requests."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FilamentCorrectionRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filament_id: int | None
    filament_name: str
    link: str | None
    request_message: str
    requester_name: str
    source_urls: list[str]
    created_at: datetime
    status: Literal["pending", "applied", "rejected"]
    resolution_reason: str | None


class FilamentCorrectionRequestList(BaseModel):
    items: list[FilamentCorrectionRequestResponse]
    total: int
    offset: int
    size: int


class FilamentCorrectionResolve(BaseModel):
    action: Literal["apply", "reject"]
    color_hex: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$")
    transparency: bool | None = None
    reason: str | None = Field(None, max_length=2000)
    # Set when the decision came from an agent proposal; resolving accepts it.
    agent_proposal_id: int | None = Field(None, gt=0)
