"""The family workshop (trial): its people and invitations.

What a workshop shares, its members' printers and spools, is served by the
ordinary printer and spool routes (``workshop_scope``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_active_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.spool import SpoolResponse
from app.schemas.workshop import (
    WorkshopInviteCreate,
    WorkshopMemberUpdate,
    WorkshopOverviewResponse,
)
from app.services import workshop_service

router = APIRouter(prefix="/workshop", tags=["workshop"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
Db = Annotated[AsyncSession, Depends(get_db, scope="function")]


@router.get("", response_model=WorkshopOverviewResponse)
async def get_overview(current_user: CurrentUser, db: Db) -> WorkshopOverviewResponse:
    return await workshop_service.overview(db, current_user)


@router.post("", response_model=WorkshopOverviewResponse, status_code=status.HTTP_201_CREATED)
async def create(current_user: CurrentUser, db: Db) -> WorkshopOverviewResponse:
    await workshop_service.create_workshop(db, current_user)
    return await workshop_service.overview(db, current_user)


@router.post("/invites", response_model=WorkshopOverviewResponse)
async def create_invite(
    payload: WorkshopInviteCreate, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.invite(db, current_user, payload.email, payload.role)
    return await workshop_service.overview(db, current_user)


@router.delete("/invites/{invite_id}", response_model=WorkshopOverviewResponse)
async def revoke_invite(
    invite_id: int, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.revoke_invite(db, current_user, invite_id)
    return await workshop_service.overview(db, current_user)


@router.post("/invites/{invite_id}/accept", response_model=WorkshopOverviewResponse)
async def accept_invite(
    invite_id: int, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.accept_invite(db, current_user, invite_id)
    return await workshop_service.overview(db, current_user)


@router.post("/invites/{invite_id}/decline", response_model=WorkshopOverviewResponse)
async def decline_invite(
    invite_id: int, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.decline_invite(db, current_user, invite_id)
    return await workshop_service.overview(db, current_user)


@router.patch("/members/{member_id}", response_model=WorkshopOverviewResponse)
async def update_member(
    member_id: int, payload: WorkshopMemberUpdate, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.set_member_role(db, current_user, member_id, payload.role)
    return await workshop_service.overview(db, current_user)


@router.delete("/members/{member_id}", response_model=WorkshopOverviewResponse)
async def remove_member(
    member_id: int, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.remove_member(db, current_user, member_id)
    return await workshop_service.overview(db, current_user)


@router.get("/held-spools", response_model=list[SpoolResponse])
async def list_held_spools(current_user: CurrentUser, db: Db) -> list[SpoolResponse]:
    """Other members' spools sitting in the person's own printers."""
    return await workshop_service.held_spools(db, current_user)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def leave(current_user: CurrentUser, db: Db) -> Response:
    """Leave the workshop; the last person closes it."""
    member = await workshop_service.get_membership(db, current_user.id)
    if member is not None:
        await workshop_service.remove_member(db, current_user, member.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
