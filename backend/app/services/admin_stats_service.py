"""Admin dashboard statistics — computed cheaply, without scanning big tables.

Plain table totals prefer the Postgres row-count estimate (`pg_stat_user_tables`,
instant, no scan), but only trust it for genuinely large tables: below a
threshold an exact COUNT is cheap and always correct. This matters because the
estimate is 0 until autovacuum ANALYZEs a table — on a fresh or freshly-restored
database every "total" would otherwise read 0 while the filtered counts look
right. Filtered counts always run as real COUNTs. The whole result is cached in
Redis for a short TTL; the dashboard refresh button bypasses the cache. On SQLite
(tests) totals fall back to exact counts; Redis failures degrade to a live compute.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import String, case, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.brand import Brand
from app.models.brand_request import BrandRequest, BrandRequestStatus
from app.models.calculator_history_entry import CalculatorHistoryEntry
from app.models.calculator_profile import UserCalculatorProfile
from app.models.catalog_import import CatalogImportBatch
from app.models.crm import CrmQuote
from app.models.email_communication import EmailThread
from app.models.feedback import Feedback, FeedbackStatus
from app.models.filament import Filament
from app.models.filament_country_cell import FilamentCountryCell
from app.models.filament_review import FilamentReview
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.notification import Notification
from app.models.orca_schema_observation import OrcaSchemaObservation
from app.models.preset import Preset, PresetModerationStatus
from app.models.preset_gate_state import PresetGateState
from app.models.printer import Printer
from app.models.printer_profile import PrinterProfile
from app.models.printer_request import PrinterRequest, PrinterRequestStatus
from app.models.subscription import Subscription, SubscriptionStatus
from app.models.sync_device import SyncDevice
from app.models.user import User, UserRole
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool
from app.models.wiki_article import WikiArticle
from app.schemas.calculator import PricingMethod
from app.services.subscription_service import free_live_printers
from app.services.tier_metrics_service import (
    PAYMENT_LAUNCH_TARGET,
    live_printer_condition,
    live_printer_counts,
    regular_quote_users,
)
from app.services.usage_metrics_service import calculator_usage

logger = logging.getLogger(__name__)

STATS_CACHE_KEY = "admin:stats:v3"
STATS_CACHE_TTL = 120  # seconds — a dashboard does not need per-second accuracy
# Below this row count an exact COUNT is instant, so use it and stay correct;
# only above it is the (analyze-dependent) estimate worth trusting over a scan.
ESTIMATE_TRUST_THRESHOLD = 50_000

PRICING_METHODS = tuple(method.value for method in PricingMethod)

# Plain totals served from Postgres estimates (no WHERE clause needed).
_TOTAL_MODELS = [
    User,
    Brand,
    Preset,
    Filament,
    Printer,
    PrinterProfile,
    FilamentReview,
    UserPrinterDevice,
    UserSpool,
    PresetGateState,
    SyncDevice,
    WikiArticle,
]


def _is_postgres(db: AsyncSession) -> bool:
    try:
        return db.bind.dialect.name == "postgresql"
    except Exception:
        return False


async def _totals(db: AsyncSession) -> dict[type, int]:
    """Row-count per model. On Postgres, trust the instant estimate only for
    tables above the threshold; small or not-yet-analyzed tables (whose estimate
    can be a misleading 0) get an exact COUNT. Non-Postgres backends always count."""
    if _is_postgres(db):
        names = [m.__tablename__ for m in _TOTAL_MODELS]
        rows = (
            await db.execute(
                text(
                    "SELECT relname, n_live_tup FROM pg_stat_user_tables "
                    "WHERE relname = ANY(:names)"
                ),
                {"names": names},
            )
        ).all()
        estimate = {row[0]: int(row[1] or 0) for row in rows}
        totals: dict[type, int] = {}
        for model in _TOTAL_MODELS:
            est = estimate.get(model.__tablename__, 0)
            if est >= ESTIMATE_TRUST_THRESHOLD:
                totals[model] = est
            else:
                totals[model] = await db.scalar(select(func.count(model.id))) or 0
        return totals
    totals = {}
    for model in _TOTAL_MODELS:
        totals[model] = await db.scalar(select(func.count(model.id))) or 0
    return totals


async def _count(db: AsyncSession, model: type, *conditions) -> int:
    stmt = select(func.count(model.id))
    for condition in conditions:
        stmt = stmt.where(condition)
    return await db.scalar(stmt) or 0


async def _group_counts(db: AsyncSession, column, *conditions) -> dict[str, int]:
    stmt = select(column, func.count()).group_by(column)
    for condition in conditions:
        stmt = stmt.where(condition)
    rows = await db.execute(stmt)
    return {str(value): count for value, count in rows.all() if value is not None}


async def _oldest_at(db: AsyncSession, column, *conditions) -> str | None:
    stmt = select(func.min(column))
    for condition in conditions:
        stmt = stmt.where(condition)
    value = await db.scalar(stmt)
    return value.isoformat() if value is not None else None


async def _profile_countries(
    db: AsyncSession, *, created_since: datetime | None = None, limit: int = 10
) -> list[dict[str, int | str]]:
    """Top current profile countries. This is deliberately not registration
    history: changing the profile moves the user to the newly selected country."""
    country = func.coalesce(func.nullif(func.upper(User.country), ""), "UNKNOWN")
    stmt = select(country.label("country"), func.count(User.id).label("count"))
    if created_since is not None:
        stmt = stmt.where(User.created_at >= created_since)
    rows = await db.execute(
        stmt.group_by(country).order_by(func.count(User.id).desc(), country.asc()).limit(limit)
    )
    return [{"country": value, "count": count} for value, count in rows.all()]


async def _workshop_interest_stats(db: AsyncSession, recent_since: datetime) -> dict:
    """Waitlist demand split by live printers and country, excluding admins."""
    interested_users = (
        select(
            User.id.label("user_id"),
            User.country.label("country"),
            Subscription.interested_at.label("interested_at"),
        )
        .join(Subscription, Subscription.user_id == User.id)
        .where(
            Subscription.status == SubscriptionStatus.INTERESTED,
            User.role != UserRole.ADMIN,
        )
        .subquery()
    )
    total = (
        await db.scalar(
            select(func.count(interested_users.c.user_id)).select_from(interested_users)
        )
    ) or 0
    live_per_user = (
        select(
            UserPrinterDevice.user_id.label("user_id"),
            func.sum(case((live_printer_condition(), 1), else_=0)).label("live"),
        )
        .select_from(UserPrinterDevice)
        .group_by(UserPrinterDevice.user_id)
        .subquery()
    )
    over_threshold = (
        await db.scalar(
            select(func.count(interested_users.c.user_id))
            .select_from(
                interested_users.join(
                    live_per_user,
                    live_per_user.c.user_id == interested_users.c.user_id,
                )
            )
            .where(live_per_user.c.live > free_live_printers())
        )
    ) or 0
    recent_30d = (
        await db.scalar(
            select(func.count(interested_users.c.user_id))
            .select_from(interested_users)
            .where(interested_users.c.interested_at >= recent_since)
        )
    ) or 0
    rows = await db.execute(
        select(interested_users.c.country, func.count(interested_users.c.user_id))
        .group_by(interested_users.c.country)
        .order_by(
            func.count(interested_users.c.user_id).desc(),
            interested_users.c.country.asc(),
        )
        .limit(10)
    )
    return {
        "total": total,
        "over_threshold": over_threshold,
        "threshold": free_live_printers(),
        "recent_30d": recent_30d,
        "countries": [
            {"country": country or "UNKNOWN", "count": count}
            for country, count in rows.all()
        ],
    }


async def _compute(db: AsyncSession) -> dict:
    now = datetime.now(UTC)
    day_ago = now - timedelta(days=1)
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    total = await _totals(db)
    live_printers, workshop_users = await live_printer_counts(db)
    workshop_interest = await _workshop_interest_stats(db, month_ago)

    activated_users = (
        await db.scalar(
            select(func.count(User.id)).where(
                select(UserSpool.id).where(UserSpool.user_id == User.id).exists()
            )
        )
        or 0
    )
    activated_registered_30d = (
        await db.scalar(
            select(func.count(User.id)).where(
                User.created_at >= month_ago,
                select(UserSpool.id).where(UserSpool.user_id == User.id).exists(),
            )
        )
        or 0
    )
    registered_30d = await _count(db, User, User.created_at >= month_ago)

    active_filaments = await _count(db, Filament, Filament.active == True)  # noqa: E712
    public_preset_filaments = (
        await db.scalar(
            select(func.count(func.distinct(Preset.filament_id)))
            .join(Filament, Filament.id == Preset.filament_id)
            .where(
                Preset.filament_id.isnot(None),
                Filament.active == True,  # noqa: E712
                Preset.active == True,  # noqa: E712
                Preset.moderation_status.in_(
                    (PresetModerationStatus.APPROVED, PresetModerationStatus.AUTO_GENERATED)
                ),
            )
        )
        or 0
    )
    country_cell_filaments = (
        await db.scalar(
            select(func.count(func.distinct(FilamentCountryCell.filament_id)))
            .join(Filament, Filament.id == FilamentCountryCell.filament_id)
            .where(Filament.active == True)  # noqa: E712
        )
        or 0
    )
    last_import_at = await db.scalar(select(func.max(CatalogImportBatch.applied_at)))
    pending_printer_request = (
        cast(PrinterRequest.status, String) == PrinterRequestStatus.PENDING.value
    )

    return {
        "users": {
            "total": total[User],
            "brands": await _count(db, User, User.brand_id.isnot(None)),
            "admins": await _count(db, User, User.role == UserRole.ADMIN),
            "registered_24h": await _count(db, User, User.created_at >= day_ago),
            "registered_7d": await _count(db, User, User.created_at >= week_ago),
            "registered_30d": registered_30d,
            "active_24h": await _count(db, User, User.last_login >= day_ago),
            "active_7d": await _count(db, User, User.last_login >= week_ago),
        },
        "brands": {
            "total": total[Brand],
            "verified": await _count(db, Brand, Brand.verified == True),  # noqa: E712
            "pending_verification": await _count(db, Brand, Brand.verified == False),  # noqa: E712
        },
        "presets": {
            "total": total[Preset],
            "pending_moderation": await _count(
                db, Preset, Preset.moderation_status == PresetModerationStatus.PENDING
            ),
            "approved": await _count(
                db, Preset, Preset.moderation_status == PresetModerationStatus.APPROVED
            ),
            "rejected": await _count(
                db, Preset, Preset.moderation_status == PresetModerationStatus.REJECTED
            ),
        },
        "content": {
            "filaments": total[Filament],
            "printers": total[Printer],
            "printer_profiles": total[PrinterProfile],
            "reviews_total": total[FilamentReview],
            "reviews_7d": await _count(db, FilamentReview, FilamentReview.created_at >= week_ago),
            "wiki_articles": total[WikiArticle],
        },
        "hardware": {
            "devices": total[UserPrinterDevice],
            "live_printers": live_printers,
            "workshop_users": workshop_users,
            "workshop_printer_threshold": free_live_printers(),
            "workshop_launch_target": PAYMENT_LAUNCH_TARGET,
            "workshop_interest": workshop_interest,
            "spools": total[UserSpool],
            "gate_slots": total[PresetGateState],
            "gate_slots_assigned": await _count(
                db, PresetGateState, PresetGateState.preset_id.isnot(None)
            ),
            "sync_devices": total[SyncDevice],
            "sync_devices_active_7d": await _count(
                db, SyncDevice, SyncDevice.last_sync_at >= week_ago
            ),
        },
        "calculator": {
            **await calculator_usage(PRICING_METHODS),
            "profiles": await _count(db, UserCalculatorProfile),
            "saved_total": await _count(db, CalculatorHistoryEntry),
            "saved_30d": await _count(
                db, CalculatorHistoryEntry, CalculatorHistoryEntry.created_at >= month_ago
            ),
            "saved_by_users": await db.scalar(
                select(func.count(func.distinct(CalculatorHistoryEntry.user_id)))
            )
            or 0,
            "quotes": await _count(db, CrmQuote),
            "quotes_30d": await _count(db, CrmQuote, CrmQuote.created_at >= month_ago),
            "regular_quote_users": await regular_quote_users(db, now),
        },
        "feed_systems": {
            "total": await _count(db, MaterialSystem),
            "active": await _count(db, MaterialSystem, MaterialSystem.active == True),  # noqa: E712
            "by_kind": await _group_counts(db, MaterialSystem.kind),
            "by_provider": await _group_counts(db, MaterialSystem.provider),
            "slots": await _count(db, MaterialSlot),
            "printers_with_system": await db.scalar(
                select(func.count(func.distinct(MaterialSystem.physical_printer_id)))
            )
            or 0,
            "devices_happy_hare": await _count(
                db, UserPrinterDevice, UserPrinterDevice.supports_hh == True  # noqa: E712
            ),
            "devices_reporting_feed": await _count(
                db, UserPrinterDevice, UserPrinterDevice.reports_feed == True  # noqa: E712
            ),
            "devices_seen_7d": await _count(
                db, UserPrinterDevice, UserPrinterDevice.last_seen_at >= week_ago
            ),
            "devices_seen_30d": await _count(
                db, UserPrinterDevice, UserPrinterDevice.last_seen_at >= month_ago
            ),
        },
        "notifications": {
            "unread": await _count(db, Notification, Notification.read == False),  # noqa: E712
        },
        "operations": {
            "unread_email_threads": {
                "count": await _count(db, EmailThread, EmailThread.unread_count > 0),
                "oldest_at": await _oldest_at(
                    db, EmailThread.last_message_at, EmailThread.unread_count > 0
                ),
            },
            "unread_feedback_threads": {
                "count": await _count(db, Feedback, Feedback.admin_unread_count > 0),
                "oldest_at": await _oldest_at(
                    db, Feedback.updated_at, Feedback.admin_unread_count > 0
                ),
            },
            "open_feedback": {
                "count": await _count(db, Feedback, Feedback.status == FeedbackStatus.OPEN),
                "oldest_at": await _oldest_at(
                    db, Feedback.created_at, Feedback.status == FeedbackStatus.OPEN
                ),
            },
            "pending_presets": {
                "count": await _count(
                    db, Preset, Preset.moderation_status == PresetModerationStatus.PENDING
                ),
                "oldest_at": await _oldest_at(
                    db,
                    Preset.created_at,
                    Preset.moderation_status == PresetModerationStatus.PENDING,
                ),
            },
            "pending_brand_requests": {
                "count": await _count(
                    db, BrandRequest, BrandRequest.status == BrandRequestStatus.PENDING
                ),
                "oldest_at": await _oldest_at(
                    db,
                    BrandRequest.created_at,
                    BrandRequest.status == BrandRequestStatus.PENDING,
                ),
            },
            "pending_printer_requests": {
                "count": await _count(db, PrinterRequest, pending_printer_request),
                "oldest_at": await _oldest_at(
                    db,
                    PrinterRequest.created_at,
                    pending_printer_request,
                ),
            },
            "new_orca_fields": {
                "count": await _count(
                    db, OrcaSchemaObservation, OrcaSchemaObservation.status == "new"
                ),
                "oldest_at": await _oldest_at(
                    db,
                    OrcaSchemaObservation.first_seen_at,
                    OrcaSchemaObservation.status == "new",
                ),
            },
        },
        "catalog_quality": {
            "active_filaments": active_filaments,
            "with_density": await _count(
                db, Filament, Filament.active == True, Filament.density.isnot(None)  # noqa: E712
            ),
            "with_nozzle_range": await _count(
                db,
                Filament,
                Filament.active == True,  # noqa: E712
                Filament.recommended_nozzle_temp_min.isnot(None),
                Filament.recommended_nozzle_temp_max.isnot(None),
            ),
            "with_bed_range": await _count(
                db,
                Filament,
                Filament.active == True,  # noqa: E712
                Filament.recommended_bed_temp_min.isnot(None),
                Filament.recommended_bed_temp_max.isnot(None),
            ),
            "with_country_cell": country_cell_filaments,
            "with_public_preset": public_preset_filaments,
            "import_batches": await _count(db, CatalogImportBatch),
            "last_import_at": last_import_at.isoformat() if last_import_at else None,
        },
        "activation": {
            "definition": "first_spool",
            "activated_total": activated_users,
            "registered_30d": registered_30d,
            "activated_registered_30d": activated_registered_30d,
            "rate_30d": (
                round(activated_registered_30d * 100 / registered_30d, 1) if registered_30d else 0.0
            ),
        },
        "profile_countries": {
            "basis": "current_profile",
            "all": await _profile_countries(db),
            "registered_30d": await _profile_countries(db, created_since=month_ago),
        },
    }


async def get_admin_stats(db: AsyncSession, force_refresh: bool = False) -> dict:
    """Cached admin dashboard stats; recomputed at most once per TTL. With
    force_refresh the cache read is skipped and the fresh result is written back,
    so the dashboard refresh button always reflects the current database."""
    redis = None
    try:
        import redis.asyncio as aioredis

        redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        if not force_refresh:
            cached = await redis.get(STATS_CACHE_KEY)
            if cached:
                stats = json.loads(cached)
                await redis.aclose()
                return stats
    except Exception:
        logger.debug("admin stats cache read unavailable", exc_info=True)

    stats = await _compute(db)

    if redis is not None:
        try:
            await redis.set(STATS_CACHE_KEY, json.dumps(stats), ex=STATS_CACHE_TTL)
        except Exception:
            logger.debug("admin stats cache write failed", exc_info=True)
        finally:
            try:
                await redis.aclose()
            except Exception:
                pass
    return stats
