"""Database session management."""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.db.value_guard  # noqa: F401 — installs the check on every engine
from app.core.config import settings

# Create async engine
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DATABASE_ECHO,
    future=True,
    pool_size=settings.DATABASE_POOL_SIZE,
    max_overflow=settings.DATABASE_MAX_OVERFLOW,
    pool_timeout=settings.DATABASE_POOL_TIMEOUT,
    pool_recycle=settings.DATABASE_POOL_RECYCLE,
    pool_pre_ping=True,
)

# Create session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Every Preset ORM mutation, including Orca batch import, must pass through the
# same before/after classifier and durable queue in its own transaction.
from app.services.weighted_preset_reconciliation import (  # noqa: E402
    install_weighted_preset_reconciliation,
)

install_weighted_preset_reconciliation()

from app.services.printer_contact_events import (  # noqa: E402
    install_contact_events,
    publish_committed_contacts,
)

install_contact_events()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency for getting async database session.

    Usage:
        @router.get("/")
        async def endpoint(db: AsyncSession = Depends(get_db, scope="function")):
            ...
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
            await publish_committed_contacts(session)
            from app.services.weighted_preset_reconciliation import (
                process_weighted_preset_refreshes_best_effort,
                take_committed_weighted_refresh_ids,
            )

            affected_ids = take_committed_weighted_refresh_ids(session)
            if affected_ids:
                await process_weighted_preset_refreshes_best_effort(
                    session,
                    affected_ids,
                )
            from app.services.account_session_service import persist_session_activity

            await persist_session_activity(session)
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
