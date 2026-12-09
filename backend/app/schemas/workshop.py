"""The family workshop: its people, invitations, shared printers and shelf."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.schemas.spool import SpoolResponse

WorkshopRole = Literal["admin", "member"]


class WorkshopMemberResponse(BaseModel):
    id: int
    user_id: int
    name: str
    role: WorkshopRole
    share_spools: bool
    is_me: bool
    joined_at: datetime


class WorkshopInviteResponse(BaseModel):
    id: int
    email: str
    role: WorkshopRole
    expires_at: datetime


class WorkshopPendingInviteResponse(BaseModel):
    """An invitation waiting for the signed-in person's answer."""

    id: int
    invited_by_name: str | None
    role: WorkshopRole
    expires_at: datetime


class WorkshopOwnPrinterResponse(BaseModel):
    id: int
    name: str
    shared: bool


class WorkshopLimits(BaseModel):
    members: int
    shared_printers: int


class WorkshopResponse(BaseModel):
    id: int
    my_role: WorkshopRole
    my_share_spools: bool
    members: list[WorkshopMemberResponse]
    # Empty for a member who is not an administrator.
    invites: list[WorkshopInviteResponse]
    shared_printer_count: int
    limits: WorkshopLimits


class WorkshopOverviewResponse(BaseModel):
    can_create: bool
    workshop: WorkshopResponse | None
    pending_invites: list[WorkshopPendingInviteResponse]
    my_printers: list[WorkshopOwnPrinterResponse]


class WorkshopInviteCreate(BaseModel):
    email: EmailStr
    role: WorkshopRole = "member"

    model_config = {"extra": "forbid"}


class WorkshopMemberUpdate(BaseModel):
    role: WorkshopRole

    model_config = {"extra": "forbid"}


class WorkshopSelfUpdate(BaseModel):
    share_spools: bool

    model_config = {"extra": "forbid"}


class WorkshopSpoolRemainingUpdate(BaseModel):
    """What is left on another member's spool, as the person weighed or saw it."""

    remaining_weight_g: float = Field(ge=0, le=100_000)
    # The used weight the person saw: a change made meanwhile is not overwritten.
    expected_used_weight_g: float = Field(ge=0, le=100_000)


class WorkshopPrinterShareUpdate(BaseModel):
    shared: bool

    model_config = {"extra": "forbid"}


class WorkshopSlotResponse(BaseModel):
    id: int
    provider_index: int
    label: str | None
    kind: str
    assignment_revision: int
    preset_id: int | None
    spool_id: int | None
    spool: SpoolResponse | None


class WorkshopMaterialSystemResponse(BaseModel):
    id: int
    name: str
    kind: str
    provider: str
    slots: list[WorkshopSlotResponse]


class WorkshopPrinterResponse(BaseModel):
    """A shared printer as a member sees it: no address, key or connection."""

    id: int
    name: str
    printer_id: int | None
    owner_user_id: int
    owner_name: str
    is_mine: bool
    # Whether the owner lets the members pick from their spools.
    owner_shares_spools: bool
    last_seen_at: datetime | None
    material_systems: list[WorkshopMaterialSystemResponse]


class WorkshopShelfOwnerResponse(BaseModel):
    user_id: int
    name: str
    spools: list[SpoolResponse]
    # More spools exist than this answer carries.
    truncated: bool = Field(default=False)


class WorkshopShelfResponse(BaseModel):
    owners: list[WorkshopShelfOwnerResponse]
