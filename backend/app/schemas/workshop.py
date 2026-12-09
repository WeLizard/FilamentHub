"""The family workshop: its people and invitations."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr

WorkshopRole = Literal["admin", "member"]


class WorkshopMemberResponse(BaseModel):
    id: int
    user_id: int
    name: str
    role: WorkshopRole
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


class WorkshopLimits(BaseModel):
    members: int


class WorkshopResponse(BaseModel):
    id: int
    my_role: WorkshopRole
    members: list[WorkshopMemberResponse]
    # Empty for a member who is not an administrator.
    invites: list[WorkshopInviteResponse]
    limits: WorkshopLimits


class WorkshopOverviewResponse(BaseModel):
    can_create: bool
    workshop: WorkshopResponse | None
    pending_invites: list[WorkshopPendingInviteResponse]


class WorkshopInviteCreate(BaseModel):
    email: EmailStr
    role: WorkshopRole = "member"

    model_config = {"extra": "forbid"}


class WorkshopMemberUpdate(BaseModel):
    role: WorkshopRole

    model_config = {"extra": "forbid"}
