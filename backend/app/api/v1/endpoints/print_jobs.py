"""Authenticated production print history endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_active_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.print_job import (
    PrintJobChargeCreate,
    PrintJobChargeOptionsResponse,
    PrintJobChargeResponse,
    PrintJobCreate,
    PrintJobListResponse,
    PrintJobResponse,
    PrintJobTransitionCreate,
)
from app.services.print_job_charge_service import charge_print_job, print_job_charge_options
from app.services.print_job_service import (
    create_print_job,
    get_print_job,
    list_print_jobs,
    transition_print_job,
)

router = APIRouter(prefix="/print-jobs", tags=["print-jobs"])


@router.get("", response_model=PrintJobListResponse)
async def list_items(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    physical_printer_id: int | None = Query(None, ge=1),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
) -> PrintJobListResponse:
    return await list_print_jobs(
        db,
        user_id=current_user.id,
        physical_printer_id=physical_printer_id,
        page=page,
        size=size,
    )


@router.post("", response_model=PrintJobResponse, status_code=status.HTTP_201_CREATED)
async def create_item(
    payload: PrintJobCreate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrintJobResponse:
    return await create_print_job(db, user_id=current_user.id, payload=payload)


@router.get("/{job_id}", response_model=PrintJobResponse)
async def get_item(
    job_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrintJobResponse:
    return await get_print_job(db, user_id=current_user.id, job_id=job_id)


@router.post("/{job_id}/events", response_model=PrintJobResponse)
async def add_event(
    job_id: int,
    payload: PrintJobTransitionCreate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrintJobResponse:
    return await transition_print_job(
        db,
        user_id=current_user.id,
        job_id=job_id,
        payload=payload,
    )


@router.get("/{job_id}/charge-options", response_model=PrintJobChargeOptionsResponse)
async def list_charge_options(
    job_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    reason: Annotated[str, Query(pattern=r"^[a-z][a-z0-9_]{0,47}$")],
    slot_index: Annotated[int | None, Query(ge=0, le=1023)] = None,
) -> PrintJobChargeOptionsResponse:
    """The spools an uncharged part of the print may have come from."""
    return await print_job_charge_options(
        db, user_id=current_user.id, job_id=job_id, reason=reason, slot_index=slot_index
    )


@router.post("/{job_id}/charges", response_model=PrintJobChargeResponse)
async def add_charge(
    job_id: int,
    payload: PrintJobChargeCreate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrintJobChargeResponse:
    """Charge an uncharged part of the print to the spool its owner names."""
    return await charge_print_job(db, user=current_user, job_id=job_id, payload=payload)
