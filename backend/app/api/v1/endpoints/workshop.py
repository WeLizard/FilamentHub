"""The family workshop (trial): people, invitations, shared printers and shelf."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_active_user
from app.core.errors import ERR_SPOOL_NOT_ACCESSIBLE, raise_error
from app.db.session import get_db
from app.models.user import User
from app.schemas.material_contract import MaterialSlotAssignmentUpdate
from app.schemas.spool import SpoolResponse
from app.schemas.workshop import (
    WorkshopInviteCreate,
    WorkshopMemberUpdate,
    WorkshopOverviewResponse,
    WorkshopPrinterResponse,
    WorkshopPrinterShareUpdate,
    WorkshopSelfUpdate,
    WorkshopShelfResponse,
    WorkshopSpoolRemainingUpdate,
)
from app.services import workshop_service
from app.services.material_assignment_service import update_material_slot_assignment

router = APIRouter(prefix="/workshop", tags=["workshop"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=WorkshopOverviewResponse)
async def get_overview(current_user: CurrentUser, db: Db) -> WorkshopOverviewResponse:
    return await workshop_service.overview(db, current_user)


@router.post("", response_model=WorkshopOverviewResponse, status_code=status.HTTP_201_CREATED)
async def create(current_user: CurrentUser, db: Db) -> WorkshopOverviewResponse:
    await workshop_service.create_workshop(db, current_user)
    return await workshop_service.overview(db, current_user)


@router.patch("/me", response_model=WorkshopOverviewResponse)
async def update_self(
    payload: WorkshopSelfUpdate, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.set_share_spools(db, current_user, payload.share_spools)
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


@router.get("/printers", response_model=list[WorkshopPrinterResponse])
async def list_printers(current_user: CurrentUser, db: Db) -> list[WorkshopPrinterResponse]:
    return await workshop_service.list_shared_printers(db, current_user)


@router.put("/printers/{printer_id}", response_model=WorkshopOverviewResponse)
async def share_printer(
    printer_id: int, payload: WorkshopPrinterShareUpdate, current_user: CurrentUser, db: Db
) -> WorkshopOverviewResponse:
    await workshop_service.set_printer_shared(db, current_user, printer_id, payload.shared)
    return await workshop_service.overview(db, current_user)


@router.get("/printers/{printer_id}/spools", response_model=list[SpoolResponse])
async def list_printer_spools(
    printer_id: int, current_user: CurrentUser, db: Db
) -> list[SpoolResponse]:
    await workshop_service.get_shared_printer(db, current_user, printer_id)
    return await workshop_service.printer_spool_choices(db, current_user, printer_id)


@router.patch(
    "/printers/{printer_id}/material-slots/{material_slot_id}",
    response_model=WorkshopPrinterResponse,
)
async def assign_slot(
    printer_id: int,
    material_slot_id: int,
    payload: MaterialSlotAssignmentUpdate,
    current_user: CurrentUser,
    db: Db,
) -> WorkshopPrinterResponse:
    """Put a spool into a slot of a shared printer, or take it out.

    The change is made as the printer's owner, whose slot it is. The spool
    may be the owner's or that of any member who opened their shelf, and the
    preset any member's: the presets of a shared printer serve everyone in the
    workshop (owner decision 2026-12-09). The assignment service checks both
    against the printer.
    """
    await workshop_service.get_shared_printer(db, current_user, printer_id)
    owner, shares_spools = await workshop_service.shared_printer_owner(
        db, current_user, printer_id, lock=True
    )
    if "spool_id" in payload.model_fields_set and payload.spool_id is not None:
        spool_owner_id = await workshop_service.spool_owner_id(db, payload.spool_id)
        if spool_owner_id == owner.id and owner.id != current_user.id and not shares_spools:
            # The owner's shelf is closed to the members.
            raise_error(404, ERR_SPOOL_NOT_ACCESSIBLE, {"spool_id": payload.spool_id})
    await update_material_slot_assignment(
        db,
        owner,
        physical_printer_id=printer_id,
        material_slot_id=material_slot_id,
        payload=payload,
    )
    return await workshop_service.get_shared_printer(db, current_user, printer_id)


@router.put("/spools/{spool_id}/remaining", response_model=SpoolResponse)
async def correct_spool(
    spool_id: int, payload: WorkshopSpoolRemainingUpdate, current_user: CurrentUser, db: Db
) -> SpoolResponse:
    """Correct what is left on another member's shared spool."""
    return await workshop_service.correct_shared_spool(
        db, current_user, spool_id, payload.remaining_weight_g, payload.expected_used_weight_g
    )


@router.get("/held-spools", response_model=list[SpoolResponse])
async def list_held_spools(current_user: CurrentUser, db: Db) -> list[SpoolResponse]:
    """Other members' spools sitting in the person's own printers."""
    return await workshop_service.held_spools(db, current_user)


@router.get("/shelf", response_model=WorkshopShelfResponse)
async def get_shelf(current_user: CurrentUser, db: Db) -> WorkshopShelfResponse:
    return await workshop_service.shared_shelf(db, current_user)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def leave(current_user: CurrentUser, db: Db) -> Response:
    """Leave the workshop; the last person closes it."""
    member = await workshop_service.get_membership(db, current_user.id)
    if member is not None:
        await workshop_service.remove_member(db, current_user, member.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
