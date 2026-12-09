"""Record every request an agent key makes, and drop the record after it stops being useful."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.service_account_access_log import ServiceAccountAccessLog

logger = logging.getLogger(__name__)

ACCESS_LOG_RETENTION = timedelta(days=90)
ACCESS_LOG_SWEEP_INTERVAL_SECONDS = 6 * 60 * 60
ACCESS_LOG_SWEEP_BATCH = 5_000
ROW_COUNT_STATE = "agent_row_count"
OBJECT_REF_STATE = "agent_object_ref"
STATUS_STATE = "agent_status_code"


def set_row_count(request: Request, count: int) -> None:
    """Let a list route tell the log how many rows the agent received."""
    setattr(request.state, ROW_COUNT_STATE, count)


def note_result(request: Request, *, object_ref: str, status_code: int) -> None:
    """Let a write route log what it created and the status it really returned."""
    setattr(request.state, OBJECT_REF_STATE, object_ref[:120])
    setattr(request.state, STATUS_STATE, status_code)


def noted_status(request: Request, default: int) -> int:
    return getattr(request.state, STATUS_STATE, default)


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    template = getattr(route, "path_format", None) or getattr(route, "path", None)
    return (template or request.url.path)[:200]


def _object_ref(request: Request) -> str | None:
    params = request.path_params
    if not params:
        return None
    return ",".join(f"{key}={value}" for key, value in sorted(params.items()))[:120]


async def record_service_access(
    db: AsyncSession, account_id: int, request: Request, status_code: int, *, failed: bool
) -> None:
    """Write one log row in its own commit; a failed log never changes the response."""
    try:
        if failed:
            # The route's unfinished writes must not be committed with the log row.
            await db.rollback()
        db.add(
            ServiceAccountAccessLog(
                service_account_id=account_id,
                method=request.method[:8],
                route=_route_template(request),
                object_ref=getattr(request.state, OBJECT_REF_STATE, None) or _object_ref(request),
                status_code=status_code,
                row_count=getattr(request.state, ROW_COUNT_STATE, None),
            )
        )
        await db.commit()
    except Exception:  # noqa: BLE001 — losing one log row must not fail the agent's request
        await db.rollback()
        logger.warning("Failed to record agent key access", exc_info=True)


async def sweep_access_log(db: AsyncSession, *, now: datetime | None = None) -> int:
    cutoff = (now or datetime.now(timezone.utc)) - ACCESS_LOG_RETENTION
    oldest = (
        select(ServiceAccountAccessLog.id)
        .where(ServiceAccountAccessLog.occurred_at < cutoff)
        .order_by(ServiceAccountAccessLog.id)
        .limit(ACCESS_LOG_SWEEP_BATCH)
    )
    result = await db.execute(
        delete(ServiceAccountAccessLog).where(ServiceAccountAccessLog.id.in_(oldest))
    )
    return max(result.rowcount or 0, 0)


async def run_access_log_sweeper(
    session_factory: async_sessionmaker[AsyncSession],
    interval_seconds: float = ACCESS_LOG_SWEEP_INTERVAL_SECONDS,
) -> None:
    while True:
        try:
            async with session_factory() as db:
                removed = await sweep_access_log(db)
                await db.commit()
            if removed:
                logger.info("Removed %s agent key access rows past retention", removed)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Failed to sweep agent key access log", exc_info=True)
        await asyncio.sleep(interval_seconds)
