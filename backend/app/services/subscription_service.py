"""Subscription / Pro entitlement logic.

New users start without a subscription and activate their one-time trial
explicitly. Existing subscriptions remain valid, including grandfathered
trials created before the opt-in flow.

Global settings are cached in-process so synchronous serialization
(``UserResponse.model_validate``) can read them without an async DB call. The
cache is refreshed on startup, whenever an admin changes a setting, and every few
seconds: the server runs several processes, and only one of them handles the change.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.inspection import inspect as sa_inspect

from app.models.app_setting import AppSetting
from app.models.subscription import Subscription, SubscriptionStatus
from app.models.user import User, UserRole

logger = logging.getLogger(__name__)

SETTING_PAYWALL_ENFORCED = "paywall_enforced"
SETTING_TRIAL_DAYS = "trial_days"
SETTING_PRINTER_LIMIT_MODE = "printer_limit_mode"
SETTING_FREE_LIVE_PRINTERS = "free_live_printers"
DEFAULT_PAYWALL_ENFORCED = True
DEFAULT_TRIAL_DAYS = 14
# The boundary of the free tier by scale: how many live printers it is meant
# for, and what crossing it does. "off": nothing is shown. "observe": the
# person sees their count and is told once; nothing is restricted. Enforcing
# it is a later, separate step and is not a mode this code accepts yet.
PRINTER_LIMIT_MODES = ("off", "observe")
DEFAULT_PRINTER_LIMIT_MODE = "off"
DEFAULT_FREE_LIVE_PRINTERS = 4
MAX_FREE_LIVE_PRINTERS = 1000
# How long another process may keep acting on a setting that has just been changed.
SETTINGS_REFRESH_SECONDS = 10.0

# In-process cache of global settings (see module docstring).
_settings_cache: dict[str, object] = {
    "paywall_enforced": DEFAULT_PAYWALL_ENFORCED,
    "trial_days": DEFAULT_TRIAL_DAYS,
    "printer_limit_mode": DEFAULT_PRINTER_LIMIT_MODE,
    "free_live_printers": DEFAULT_FREE_LIVE_PRINTERS,
}


class TrialAlreadyUsedError(Exception):
    """Raised when a user tries to restart a consumed trial."""


class PlanInterestUnavailableError(Exception):
    """The account already has access or a billing state that must not be replaced."""


INTEREST_SOURCE = "profile_workshop_tab"


def _as_utc(value: datetime) -> datetime:
    """Normalize DB datetimes for SQLite tests and PostgreSQL runtime."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


# --------------------------------------------------------------------------- #
# Global settings (app_settings table + in-process cache)
# --------------------------------------------------------------------------- #
async def _write_setting(db: AsyncSession, key: str, value: str | None) -> None:
    row = (await db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    await db.commit()


async def refresh_settings_cache(db: AsyncSession) -> None:
    """Load global settings from the DB into the in-process cache."""
    keys = (
        SETTING_PAYWALL_ENFORCED,
        SETTING_TRIAL_DAYS,
        SETTING_PRINTER_LIMIT_MODE,
        SETTING_FREE_LIVE_PRINTERS,
    )
    rows = await db.execute(
        select(AppSetting.key, AppSetting.value).where(AppSetting.key.in_(keys))
    )
    stored = dict(rows.tuples().all())
    _settings_cache["paywall_enforced"] = (
        stored[SETTING_PAYWALL_ENFORCED] == "true"
        if SETTING_PAYWALL_ENFORCED in stored
        else DEFAULT_PAYWALL_ENFORCED
    )
    trial = stored.get(SETTING_TRIAL_DAYS)
    _settings_cache["trial_days"] = (
        int(trial)
        if trial not in (None, "")
        else None if SETTING_TRIAL_DAYS in stored
        else DEFAULT_TRIAL_DAYS
    )
    mode = stored.get(SETTING_PRINTER_LIMIT_MODE)
    _settings_cache["printer_limit_mode"] = (
        mode if mode in PRINTER_LIMIT_MODES else DEFAULT_PRINTER_LIMIT_MODE
    )
    free = stored.get(SETTING_FREE_LIVE_PRINTERS)
    _settings_cache["free_live_printers"] = (
        int(free)
        if free is not None and free.isdigit() and 1 <= int(free) <= MAX_FREE_LIVE_PRINTERS
        else DEFAULT_FREE_LIVE_PRINTERS
    )


async def run_settings_refresher(
    session_factory: async_sessionmaker[AsyncSession],
    interval_seconds: float = SETTINGS_REFRESH_SECONDS,
) -> None:
    """Pick up settings an administrator changed through another process."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            async with session_factory() as db:
                await refresh_settings_cache(db)
        except Exception:
            logger.warning("Failed to refresh app settings", exc_info=True)


def paywall_enforced() -> bool:
    """Cached: is the calculator paywall currently enforced?"""
    return bool(_settings_cache["paywall_enforced"])


def trial_days() -> int | None:
    """Cached: trial length in days for new subscriptions (None = permanent)."""
    value = _settings_cache["trial_days"]
    return int(value) if isinstance(value, int) else None


def printer_limit_mode() -> str:
    """Cached: what crossing the free tier's printer boundary does ("off" or "observe")."""
    return str(_settings_cache["printer_limit_mode"])


def free_live_printers() -> int:
    """Cached: how many live printers the free tier is meant for."""
    return int(_settings_cache["free_live_printers"])  # type: ignore[call-overload]


async def set_printer_limit(db: AsyncSession, mode: str, free_printers: int) -> None:
    if mode not in PRINTER_LIMIT_MODES or not 1 <= free_printers <= MAX_FREE_LIVE_PRINTERS:
        raise ValueError("invalid printer limit settings")
    await _write_setting(db, SETTING_PRINTER_LIMIT_MODE, mode)
    await _write_setting(db, SETTING_FREE_LIVE_PRINTERS, str(free_printers))
    await refresh_settings_cache(db)


async def set_paywall_enforced(db: AsyncSession, enabled: bool) -> None:
    await _write_setting(db, SETTING_PAYWALL_ENFORCED, "true" if enabled else "false")
    await refresh_settings_cache(db)


async def set_trial_days(db: AsyncSession, days: int | None) -> None:
    await _write_setting(db, SETTING_TRIAL_DAYS, str(days) if days is not None else None)
    await refresh_settings_cache(db)


# --------------------------------------------------------------------------- #
# Subscriptions
# --------------------------------------------------------------------------- #
def _trial_end_for_new() -> datetime | None:
    days = trial_days()
    if days is None:
        return None
    return datetime.now(timezone.utc) + timedelta(days=days)


async def get_or_create_subscription(db: AsyncSession, user: User) -> Subscription:
    """Return a subscription row for administrative entitlement changes.

    User-facing trial activation must use :func:`start_trial`; this helper is
    retained for admin grants and legacy callers.
    """
    sub = (
        await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    ).scalar_one_or_none()
    if sub is None:
        sub = Subscription(
            user_id=user.id,
            status=SubscriptionStatus.TRIALING,
            trial_ends_at=_trial_end_for_new(),
        )
        db.add(sub)
        await db.commit()
        await db.refresh(sub)
    return sub


def _locked_subscription(user_id: int) -> Select[tuple[Subscription]]:
    # Authentication may already have loaded this row before we acquired the lock.
    return (
        select(Subscription)
        .where(Subscription.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def start_trial(db: AsyncSession, user: User) -> Subscription:
    """Start a user's one-time trial, or return the already active entitlement.

    Repeated clicks are idempotent and never extend the trial. A consumed trial
    cannot be restarted without an explicit administrative grant.
    """
    user_id = user.id
    query = _locked_subscription(user_id)
    sub = await db.scalar(query)

    if sub is None:
        sub = Subscription(
            user_id=user_id,
            status=SubscriptionStatus.TRIALING,
            trial_ends_at=_trial_end_for_new(),
        )
        db.add(sub)
        try:
            await db.commit()
            await db.refresh(sub)
            return sub
        except IntegrityError:
            # The unique user_id constraint resolves concurrent inserts.
            await db.rollback()
            sub = (await db.execute(query)).scalar_one()

    now = datetime.now(timezone.utc)
    if sub.is_comp or sub.status == SubscriptionStatus.ACTIVE:
        return sub
    if sub.status == SubscriptionStatus.TRIALING:
        if sub.trial_ends_at is None or _as_utc(sub.trial_ends_at) > now:
            return sub
        sub.status = SubscriptionStatus.EXPIRED
        await db.commit()

    if sub.status in {SubscriptionStatus.INTERESTED, SubscriptionStatus.WITHDRAWN}:
        if sub.trial_ends_at is not None:
            raise TrialAlreadyUsedError
        sub.status = SubscriptionStatus.TRIALING
        sub.trial_ends_at = _trial_end_for_new()
        await db.commit()
        await db.refresh(sub)
        return sub

    raise TrialAlreadyUsedError


async def join_workshop_interest(db: AsyncSession, user: User) -> Subscription:
    """Record waitlist interest on the account's single subscription row.

    The row stays the source of truth for the future paid period: ``interested``
    grants no access and can later become a trial or an active subscription.
    Repeated joins are idempotent and keep the original timestamp.
    """
    user_id = user.id
    query = _locked_subscription(user_id)
    sub = await db.scalar(query)
    now = datetime.now(timezone.utc)

    if sub is None:
        sub = Subscription(
            user_id=user_id,
            status=SubscriptionStatus.INTERESTED,
            interested_at=now,
            interest_source=INTEREST_SOURCE,
        )
        db.add(sub)
        try:
            await db.commit()
            await db.refresh(sub)
            return sub
        except IntegrityError:
            # Another request created the row while we were joining.
            await db.rollback()
            sub = (await db.execute(query)).scalar_one()
            now = datetime.now(timezone.utc)

    if sub.is_comp:
        raise PlanInterestUnavailableError
    if (
        sub.status == SubscriptionStatus.TRIALING
        and sub.trial_ends_at is not None
        and _as_utc(sub.trial_ends_at) <= now
    ):
        sub.status = SubscriptionStatus.EXPIRED
    if (
        sub.status == SubscriptionStatus.ACTIVE
        and sub.current_period_end is not None
        and _as_utc(sub.current_period_end) <= now
    ):
        sub.status = SubscriptionStatus.EXPIRED
    if sub.status in {
        SubscriptionStatus.ACTIVE,
        SubscriptionStatus.TRIALING,
        SubscriptionStatus.PAST_DUE,
    }:
        raise PlanInterestUnavailableError
    if sub.status == SubscriptionStatus.INTERESTED:
        return sub

    if sub.status != SubscriptionStatus.WITHDRAWN and sub.trial_ends_at is None:
        # Preserve ineligibility when replacing a legacy status with no end
        # date, for example when an unlimited trial was revoked.
        sub.trial_ends_at = now
    sub.status = SubscriptionStatus.INTERESTED
    sub.interested_at = now
    sub.interest_source = INTEREST_SOURCE
    await db.commit()
    await db.refresh(sub)
    return sub


async def leave_workshop_interest(db: AsyncSession, user: User) -> bool:
    """Leave the waitlist without deleting the subscription/trial history."""
    sub = await db.scalar(_locked_subscription(user.id))

    if sub is None:
        return False
    if sub.status == SubscriptionStatus.INTERESTED:
        sub.status = SubscriptionStatus.WITHDRAWN
        await db.commit()
        return True
    if sub.status == SubscriptionStatus.WITHDRAWN:
        return False
    if sub.is_comp or sub.status in {
        SubscriptionStatus.ACTIVE,
        SubscriptionStatus.TRIALING,
        SubscriptionStatus.PAST_DUE,
    }:
        raise PlanInterestUnavailableError
    return False


def _loaded_subscription(user: User) -> Subscription | None:
    """Return user.subscription only if already loaded (never triggers async lazy load)."""
    if "subscription" in sa_inspect(user).unloaded:
        return None
    return user.subscription


def pro_active(user: User) -> bool:
    """Effective Pro (calculator) access. Uses cached global settings + loaded subscription.

    admin → always; explicitly open paywall → everyone; otherwise a valid
    subscription (active / trialing-not-expired / complimentary).
    """
    if user.role == UserRole.ADMIN:
        return True
    if not paywall_enforced():
        return True
    sub = _loaded_subscription(user)
    if sub is None:
        return False
    now = datetime.now(timezone.utc)
    if sub.is_comp:
        return True
    if sub.status == SubscriptionStatus.ACTIVE:
        return sub.current_period_end is None or _as_utc(sub.current_period_end) > now
    if sub.status == SubscriptionStatus.TRIALING:
        return sub.trial_ends_at is None or _as_utc(sub.trial_ends_at) > now
    return False


def subscription_summary(user: User) -> dict | None:
    """Serializable subscription summary for API responses (None if not loaded)."""
    sub = _loaded_subscription(user)
    if sub is None:
        return None
    return {
        "status": sub.status.value,
        "trial_ends_at": sub.trial_ends_at,
        "current_period_end": sub.current_period_end,
        "cancel_at_period_end": sub.cancel_at_period_end,
        "is_comp": sub.is_comp,
        "interested_at": sub.interested_at,
    }
