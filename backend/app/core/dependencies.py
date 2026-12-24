"""FastAPI dependencies for authentication."""

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.agent_scopes import READ_LIMIT_PER_MINUTE, WRITE_LIMIT_PER_MINUTE
from app.core.config import settings
from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_AUTH_REQUIRED,
    ERR_COULD_NOT_VALIDATE,
    ERR_EMAIL_NOT_VERIFIED,
    ERR_LEGAL_ACCEPTANCE_REQUIRED,
    ERR_NOT_ADMIN,
    ERR_NOT_BRAND_USER,
    ERR_SERVICE_RATE_LIMITED,
    ERR_SERVICE_SCOPE_REQUIRED,
    ERR_USER_INACTIVE,
    ERR_USER_NOT_FOUND,
    raise_error,
)
from app.core.limiter import hit_service_key_limit
from app.core.security import (
    decode_access_token,
    decode_plugin_token,
    get_unverified_token_type,
    token_auth_version_matches,
    token_fingerprint,
)
from app.db.session import get_db
from app.models.catalog_curation_service_account import CatalogCurationServiceAccount
from app.models.revoked_token import RevokedToken
from app.models.user import User, UserRole
from app.services.account_session_service import validate_access_family
from app.services.legal_acceptance_service import requires_current_legal_acceptance
from app.services.material_reference_service import load_material_reference
from app.services.workstation_key_service import (
    WORKSTATION_KEY_PREFIX,
    authenticate_workstation_key,
)

logger = logging.getLogger(__name__)

security = HTTPBearer(auto_error=False)

_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _cookie_auth_enabled() -> bool:
    return settings.AUTH_WEB_MODE in {"cookie", "dual"}


def _validate_cookie_csrf(request: Request) -> None:
    """Enforce CSRF only for cookie-authenticated mutating requests."""
    if request.method.upper() not in _STATE_CHANGING_METHODS:
        return

    csrf_cookie = request.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    csrf_header = request.headers.get(settings.AUTH_CSRF_HEADER_NAME)

    if not csrf_cookie or not csrf_header or csrf_cookie != csrf_header:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCESS_DENIED)


async def is_token_revoked(token: str, db: AsyncSession) -> bool:
    """Check whether JWT token was explicitly revoked via logout."""
    fingerprint = token_fingerprint(token)
    result = await db.execute(
        select(RevokedToken.id).where(RevokedToken.jti == fingerprint)
    )
    return result.scalar_one_or_none() is not None


async def get_current_user_for_legal_onboarding(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Authenticate an active account without requiring legal onboarding.

    This dependency is intentionally restricted to the onboarding allow-list:
    current-user information, legal acceptance, and logout.
    """
    token: str | None = None
    using_cookie_auth = False

    if credentials is not None and credentials.credentials:
        token = credentials.credentials
    elif _cookie_auth_enabled():
        token = request.cookies.get(settings.AUTH_ACCESS_COOKIE_NAME)
        using_cookie_auth = bool(token)

    if not token:
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_AUTH_REQUIRED, headers={"WWW-Authenticate": "Bearer"})

    # Never pass service credentials into JWT decoding or its invalid-token logs.
    if token.startswith("fhca_"):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_COULD_NOT_VALIDATE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if using_cookie_auth:
        _validate_cookie_csrf(request)

    token_preview = token[:20] + "..." if len(token) > 20 else token

    payload = decode_access_token(token)

    if payload is None:
        # decode_access_token has logged the reason; an expired token is ordinary.
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_COULD_NOT_VALIDATE, headers={"WWW-Authenticate": "Bearer"})

    if await is_token_revoked(token, db):
        logger.info("JWT token is revoked (preview: %s)", token_preview)
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_COULD_NOT_VALIDATE, headers={"WWW-Authenticate": "Bearer"})

    email: str | None = payload.get("sub")
    if email is None:
        logger.warning("JWT token payload missing 'sub' field (preview: %s)", token_preview)
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_COULD_NOT_VALIDATE, headers={"WWW-Authenticate": "Bearer"})

    result = await db.execute(
        select(User).options(selectinload(User.subscription)).where(User.email == email)
    )
    user = result.scalar_one_or_none()

    if user is None:
        logger.warning("Token names an account that no longer exists")
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_USER_NOT_FOUND, headers={"WWW-Authenticate": "Bearer"})

    if not user.active:
        logger.warning("Inactive account tried to authenticate: user_id=%d", user.id)
        raise_error(status.HTTP_403_FORBIDDEN, ERR_USER_INACTIVE)
    if not token_auth_version_matches(payload, user.auth_version):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_COULD_NOT_VALIDATE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not await validate_access_family(db, payload=payload, user=user, request=request):
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_COULD_NOT_VALIDATE,
                    headers={"WWW-Authenticate": "Bearer"})
    return user


async def get_current_user(
    current_user: Annotated[User, Depends(get_current_user_for_legal_onboarding)],
) -> User:
    """Get an authenticated user who accepted the current legal documents."""
    if requires_current_legal_acceptance(current_user):
        raise_error(status.HTTP_403_FORBIDDEN, ERR_LEGAL_ACCEPTANCE_REQUIRED)
    return current_user


async def _get_current_user_or_plugin_scope(
    *,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    db: AsyncSession,
    required_scope: str,
) -> User:
    """Authenticate a normal web session or a narrowly scoped plugin token."""
    token: str | None = None
    using_cookie_auth = False
    if credentials is not None and credentials.credentials:
        token = credentials.credentials
    elif _cookie_auth_enabled():
        token = request.cookies.get(settings.AUTH_ACCESS_COOKIE_NAME)
        using_cookie_auth = bool(token)

    if not token:
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_AUTH_REQUIRED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if token.startswith("fhca_"):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_COULD_NOT_VALIDATE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if token.startswith(WORKSTATION_KEY_PREFIX) and not using_cookie_auth:
        return await authenticate_workstation_key(db, token, required_scope)

    if using_cookie_auth:
        _validate_cookie_csrf(request)

    token_type = get_unverified_token_type(token)
    if token_type == "access":
        payload = decode_access_token(token)
    elif token_type == "plugin" and not using_cookie_auth:
        payload = decode_plugin_token(token)
        scopes = payload.get("scopes", []) if payload else []
        if payload is not None and required_scope not in scopes:
            raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCESS_DENIED)
    else:
        payload = None

    if payload is None or await is_token_revoked(token, db):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_COULD_NOT_VALIDATE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload.get("user_id")
    email = payload.get("sub")
    if not isinstance(user_id, int) and not isinstance(email, str):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_COULD_NOT_VALIDATE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    query = select(User).options(selectinload(User.subscription))
    query = (
        query.where(User.id == user_id)
        if isinstance(user_id, int)
        else query.where(User.email == email)
    )
    user = (await db.execute(query)).scalar_one_or_none()
    if user is None:
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_USER_NOT_FOUND,
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.active:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_USER_INACTIVE)
    if not token_auth_version_matches(payload, user.auth_version):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_COULD_NOT_VALIDATE,
            headers={"WWW-Authenticate": "Bearer"},
        )
    if requires_current_legal_acceptance(user):
        raise_error(status.HTTP_403_FORBIDDEN, ERR_LEGAL_ACCEPTANCE_REQUIRED)
    if token_type == "access" and not await validate_access_family(
        db, payload=payload, user=user, request=request,
    ):
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_COULD_NOT_VALIDATE,
                    headers={"WWW-Authenticate": "Bearer"})
    return user


async def require_preset_read(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="presets:read",
    )


async def optional_preset_read(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User | None:
    """``require_preset_read`` for callers that may also be anonymous.

    No credentials at all means an anonymous reader (``None``); credentials
    that are present are validated exactly like ``require_preset_read``, so an
    expired or foreign token still answers 401 instead of silently downgrading.
    """
    has_bearer = credentials is not None and bool(credentials.credentials)
    has_cookie = _cookie_auth_enabled() and bool(
        request.cookies.get(settings.AUTH_ACCESS_COOKIE_NAME)
    )
    if not has_bearer and not has_cookie:
        return None
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="presets:read",
    )


async def require_preset_write(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="presets:write",
    )


async def require_sync_report(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Allow a browser session or the plugin to report device-scoped sync facts."""
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="sync:report",
    )


async def require_printer_bundle_read(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Allow a browser session or the plugin to read one owned printer bundle."""
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="printer-bundles:read",
    )


async def require_stock_alerts_read(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Read the account's low-stock alerts (site session, plugin capability or workstation key)."""
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="stock-alerts:read",
    )


async def require_material_topology_read(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Read the owned printer/slot binding needed by a local adapter."""
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="material-topology:read",
    )


async def require_material_topology_report(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Accept an owned material-topology observation from a local adapter."""
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="material-topology:report",
    )


async def require_material_topology_write(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Apply a user-confirmed material assignment through the local plugin."""
    return await _get_current_user_or_plugin_scope(
        request=request,
        credentials=credentials,
        db=db,
        required_scope="material-topology:write",
    )


async def get_current_active_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Compatibility dependency for endpoints requiring an active user."""
    return current_user


async def get_current_verified_user(
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> User:
    """An action that reaches other people needs a confirmed address.

    Reading and syncing stay open to everyone: confirmation guards what affects
    others — a brand claim nobody could answer, a rating on someone's material,
    a trial that a throwaway mailbox could take again and again.
    """
    from app.services.account_trust_service import account_is_trusted

    if not account_is_trusted(current_user):
        raise_error(status.HTTP_403_FORBIDDEN, ERR_EMAIL_NOT_VERIFIED)
    return current_user


async def get_current_active_user_optional(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User | None:
    """Get current active user if authenticated, otherwise return None."""
    authorization = request.headers.get("Authorization")
    token: str | None = None
    using_cookie_auth = False

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1]
    elif _cookie_auth_enabled():
        token = request.cookies.get(settings.AUTH_ACCESS_COOKIE_NAME)
        using_cookie_auth = bool(token)

    if not token:
        return None

    # Cookie-authenticated mutating requests must carry a valid CSRF token, same
    # as in get_current_user. A real anonymous caller has no cookie and returns
    # above; only a forged cross-site request (cookie present, header missing)
    # is rejected here.
    if using_cookie_auth:
        _validate_cookie_csrf(request)

    payload = decode_access_token(token)

    if payload is None:
        return None

    if await is_token_revoked(token, db):
        return None

    email: str | None = payload.get("sub")
    if email is None:
        return None

    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    if (
        user is None
        or not user.active
        or not token_auth_version_matches(payload, user.auth_version)
        or requires_current_legal_acceptance(user)
    ):
        return None

    if not await validate_access_family(db, payload=payload, user=user, request=request):
        return None
    return user


async def get_current_brand_user(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> User:
    """Get a user with an authorized active brand workspace."""
    if not current_user.brand_id:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_NOT_BRAND_USER)
    from app.services.organization_access import get_active_workspace_membership

    membership = await get_active_workspace_membership(
        db, current_user, current_user.brand_id
    )
    if membership is None:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_NOT_BRAND_USER)
    return current_user


async def get_current_admin_user(
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> User:
    """Get current user with admin role."""
    if current_user.role != UserRole.ADMIN:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_NOT_ADMIN)
    return current_user


SERVICE_KEY_PREFIX = "fhca_"
# Writing last_used_at on every read would turn an agent's reading into writes.
LAST_USED_RESOLUTION = timedelta(minutes=1)


async def authenticate_service_account(
    credentials: HTTPAuthorizationCredentials | None, db: AsyncSession
) -> CatalogCurationServiceAccount:
    """Resolve a live agent key; scopes are checked by the caller."""
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else None
    if not token or not token.startswith(SERVICE_KEY_PREFIX):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_AUTH_REQUIRED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    key_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    account = await db.scalar(
        select(CatalogCurationServiceAccount).where(
            CatalogCurationServiceAccount.key_hash == key_hash
        )
    )
    now = datetime.now(timezone.utc)
    expires_at = account.expires_at if account is not None else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if (
        account is None
        or account.revoked_at is not None
        or expires_at <= now
    ):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_COULD_NOT_VALIDATE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    last_used = account.last_used_at
    if last_used is not None and last_used.tzinfo is None:
        last_used = last_used.replace(tzinfo=timezone.utc)
    if last_used is None or now - last_used >= LAST_USED_RESOLUTION:
        await db.execute(
            update(CatalogCurationServiceAccount)
            .where(CatalogCurationServiceAccount.id == account.id)
            .values(last_used_at=now)
        )
        await db.commit()
        account.last_used_at = now
    return account


def require_service_scope(scope: str):
    """Authenticate an agent key, require one scope and log the request either way."""

    async def dependency(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
        db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    ) -> AsyncIterator[CatalogCurationServiceAccount]:
        from app.services.agent_access_log import noted_status, record_service_access

        account = await authenticate_service_account(credentials, db)
        if scope not in (account.scopes or []):
            await record_service_access(
                db, account.id, request, status.HTTP_403_FORBIDDEN, failed=True
            )
            raise_error(
                status.HTTP_403_FORBIDDEN, ERR_SERVICE_SCOPE_REQUIRED, params={"scope": scope}
            )
        reading = request.method in ("GET", "HEAD")
        per_minute = READ_LIMIT_PER_MINUTE if reading else WRITE_LIMIT_PER_MINUTE
        allowed = await asyncio.to_thread(
            hit_service_key_limit, account.id, "read" if reading else "write", per_minute
        )
        if not allowed:
            await record_service_access(
                db, account.id, request, status.HTTP_429_TOO_MANY_REQUESTS, failed=True
            )
            raise_error(
                status.HTTP_429_TOO_MANY_REQUESTS,
                ERR_SERVICE_RATE_LIMITED,
                params={"limit": per_minute},
                headers={"Retry-After": "60"},
            )
        route = request.scope.get("route")
        status_code = getattr(route, "status_code", None) or status.HTTP_200_OK
        failed = False
        try:
            yield account
        except HTTPException as exc:
            status_code, failed = exc.status_code, True
            raise
        except RequestValidationError:
            status_code, failed = status.HTTP_422_UNPROCESSABLE_CONTENT, True
            raise
        except Exception:
            status_code, failed = status.HTTP_500_INTERNAL_SERVER_ERROR, True
            raise
        finally:
            if not failed:
                status_code = noted_status(request, status_code)
            await record_service_access(db, account.id, request, status_code, failed=failed)

    return dependency


# Account-level API-key dependencies were retired; device credentials remain
# scoped to their adapter endpoints.


async def warm_material_reference(db: Annotated[AsyncSession, Depends(get_db, scope="function")]) -> None:
    """Load typical material values before a router's synchronous payload builders read them."""
    await load_material_reference(db)
