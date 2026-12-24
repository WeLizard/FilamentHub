"""Subscription and plan-interest endpoints."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_active_user
from app.core.errors import ERR_PLAN_INTEREST_UNAVAILABLE, raise_error
from app.db.session import get_db
from app.models.user import User
from app.schemas.subscription import PlanInterestResponse, PrinterLimitResponse
from app.services import subscription_service
from app.services.tier_metrics_service import live_printer_count

router = APIRouter(prefix="/subscription", tags=["subscription"])


@router.post("/interest", response_model=PlanInterestResponse)
async def join_workshop_interest(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PlanInterestResponse:
    try:
        subscription = await subscription_service.join_workshop_interest(db, current_user)
    except subscription_service.PlanInterestUnavailableError:
        raise_error(status.HTTP_409_CONFLICT, ERR_PLAN_INTEREST_UNAVAILABLE)
    return PlanInterestResponse(
        status=subscription.status.value,
        interested_at=subscription.interested_at,
    )


@router.delete("/interest", status_code=status.HTTP_204_NO_CONTENT)
async def leave_workshop_interest(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    try:
        await subscription_service.leave_workshop_interest(db, current_user)
    except subscription_service.PlanInterestUnavailableError:
        raise_error(status.HTTP_409_CONFLICT, ERR_PLAN_INTEREST_UNAVAILABLE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _printer_limit(db: AsyncSession, user: User) -> PrinterLimitResponse:
    mode = subscription_service.printer_limit_mode()
    free = subscription_service.free_live_printers()
    live = await live_printer_count(db, user.id) if mode != "off" else 0
    over = mode != "off" and live > free
    return PrinterLimitResponse(
        mode=mode,
        free_printers=free,
        live_printers=live,
        over_limit=over,
        notice_pending=over and user.printer_limit_notice_at is None,
    )


@router.get("/printer-limit", response_model=PrinterLimitResponse)
async def get_printer_limit(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrinterLimitResponse:
    """How many live printers the person has against the free tier's number.

    In observation mode this only informs: nothing is refused anywhere.
    """
    return await _printer_limit(db, current_user)


@router.post("/printer-limit/notice-seen", response_model=PrinterLimitResponse)
async def mark_printer_limit_notice_seen(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrinterLimitResponse:
    """The person has read the one-time message; it is not shown again."""
    if current_user.printer_limit_notice_at is None:
        current_user.printer_limit_notice_at = datetime.now(timezone.utc)
        await db.commit()
    return await _printer_limit(db, current_user)
