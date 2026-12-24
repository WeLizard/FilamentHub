"""FilamentHub FastAPI Application."""

import asyncio
import mimetypes
import posixpath
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import PLUGIN_API_LEVEL, settings
from app.core.errors import (
    ERR_CHANGED_AT_THE_SAME_TIME,
    ERR_PROTECTED_DATA_UNREADABLE,
    ERR_VALUE_NOT_STORABLE,
)
from app.core.field_encryption import FieldDecryptionError
from app.core.limiter import limiter, rate_limit_exceeded_response
from app.db.value_guard import UnstorableValueError, is_overtaken, is_refused_value
from app.middleware.catalogue_cache import CatalogueCacheMiddleware
from app.middleware.maintenance import MaintenanceMiddleware
from app.middleware.range_header import RangeHeaderMiddleware
from app.services.brand_logo_assets import LOCAL_LOGO_PREFIXES, PRIVATE_LOGO_DIR
from app.services.file_service import ensure_upload_dir_compatibility, get_upload_root_dir
from app.services.maintenance_service import get_maintenance_info
from app.services.request_region_service import geoip_database_health


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    from app.services.agent_log_sink import install_log_sink, uninstall_log_sink

    # Installed here, not at import: by now uvicorn has configured its loggers.
    install_log_sink()
    # Deliberately outside the warm-up below, whose failures are logged and tolerated.
    # A key that cannot read this database is not something to serve requests through.
    await _verify_field_encryption_key()
    try:
        await _start_background_tasks(application)
        yield
    finally:
        from app.services.printer_contact_events import broker

        await broker.close()
        await _stop_background_tasks(application)
        uninstall_log_sink()


async def _verify_field_encryption_key() -> None:
    """Stop for a key that cannot read this database, but not for an unreachable one.

    A database still starting up and a wrong key are different problems. Only the second
    one is a reason to refuse service: the first resolves itself, and blocking startup
    on it would turn an ordinary restart order into an outage.
    """
    import logging as _logging

    from sqlalchemy.exc import SQLAlchemyError

    from app.db.session import AsyncSessionLocal
    from app.services.field_key_guard import verify_field_encryption_key

    try:
        async with AsyncSessionLocal() as db:
            await verify_field_encryption_key(db)
    except (SQLAlchemyError, OSError):
        _logging.getLogger(__name__).warning(
            "Could not verify the field encryption key; the database was unreachable",
            exc_info=True,
        )


# Create FastAPI app
# Hide OpenAPI docs in production [INFRA-15]
app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    openapi_url=f"{settings.API_V1_PREFIX}/openapi.json" if settings.DEBUG else None,
    docs_url=f"{settings.API_V1_PREFIX}/docs" if settings.DEBUG else None,
    redoc_url=f"{settings.API_V1_PREFIX}/redoc" if settings.DEBUG else None,
    lifespan=_lifespan,
    # Printers, scales and tag readers in the field do not always name the type
    # of the JSON they send; they were accepted before and still are.
    strict_content_type=False,
)

# Rate limiting setup
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_response)
app.add_middleware(SlowAPIMiddleware)


@app.exception_handler(FieldDecryptionError)
async def _field_decryption_error_handler(
    _request: Request,
    _exc: FieldDecryptionError,
) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"detail": {"code": ERR_PROTECTED_DATA_UNREADABLE}},
    )


@app.exception_handler(RequestValidationError)
async def _invalid_request_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    try:
        return await request_validation_exception_handler(request, exc)
    except ValueError:
        # The answer repeats what was sent, and an infinity or a broken character
        # cannot be written as JSON. The person still gets the reason.
        errors = [
            {name: value for name, value in error.items() if name != "input"}
            for error in exc.errors()
        ]
        return await request_validation_exception_handler(request, RequestValidationError(errors))


@app.exception_handler(DBAPIError)
@app.exception_handler(UnstorableValueError)
async def _refused_write_handler(
    request: Request, exc: DBAPIError | UnstorableValueError
) -> JSONResponse:
    """Two refusals of the database that are not a server failure.

    It cannot hold the value, or the same thing has just been written by a double
    click or another window.
    """
    import logging as _logging

    # Only a browser sends Origin. A printer helper gives a report up for good on a
    # 409 but repeats it after a server error, so to a program this stays one.
    if isinstance(exc, DBAPIError) and is_overtaken(exc) and "origin" in request.headers:
        _logging.getLogger(__name__).warning(
            "%s %s was overtaken by the same change: %.300s",
            request.method,
            request.url.path,
            exc.orig,
        )
        return JSONResponse(
            status_code=409, content={"detail": {"code": ERR_CHANGED_AT_THE_SAME_TIME}}
        )
    if isinstance(exc, DBAPIError) and not is_refused_value(exc):
        raise exc
    # Kept in the log: the value may also have been produced here, and then it is ours.
    reason = str(exc.orig if isinstance(exc, DBAPIError) else exc)
    _logging.getLogger(__name__).warning(
        "The database cannot hold a value of %s %s: %.300s",
        request.method,
        request.url.path,
        reason,
    )
    return JSONResponse(status_code=422, content={"detail": {"code": ERR_VALUE_NOT_STORABLE}})


async def _start_background_tasks(application: FastAPI) -> None:
    """Warm application state and start long-running service tasks."""
    import logging as _logging

    from app.db.session import AsyncSessionLocal
    from app.services.provisional_account_service import (
        run_provisional_account_sweeper,
        sweep_abandoned_provisional_accounts,
    )
    from app.services.subscription_service import refresh_settings_cache
    from app.services.weighted_preset_reconciliation import (
        run_weighted_preset_refresh_worker,
    )

    try:
        async with AsyncSessionLocal() as db:
            await refresh_settings_cache(db)
            await sweep_abandoned_provisional_accounts(db)
    except Exception:
        _logging.getLogger(__name__).warning("Failed to warm app-settings cache", exc_info=True)

    from app.services.crm_customer_search_service import seal_open_customers
    from app.services.subscription_service import run_settings_refresher

    application.state.settings_refresh_task = asyncio.create_task(
        run_settings_refresher(AsyncSessionLocal), name="app-settings-refresher"
    )

    try:
        async with AsyncSessionLocal() as db:
            sealed = await seal_open_customers(db)
        if sealed:
            _logging.getLogger(__name__).info("Encrypted %d customers stored openly", sealed)
    except Exception:
        _logging.getLogger(__name__).warning("Failed to encrypt open customers", exc_info=True)

    # QR recovery may need to render many images after a storage restore. It is
    # deliberately detached from startup readiness; public QR endpoints still
    # repair an individual missing asset on demand while this sweep is running.
    application.state.qr_repair_task = asyncio.create_task(
        _repair_verified_qr_codes(AsyncSessionLocal),
        name="verified-brand-qr-repair",
    )

    from app.services.brand_logo_worker import run_brand_logo_worker

    application.state.brand_logo_task = asyncio.create_task(
        run_brand_logo_worker(AsyncSessionLocal), name="brand-logo-preparation"
    )

    application.state.provisional_account_sweeper_task = asyncio.create_task(
        run_provisional_account_sweeper(AsyncSessionLocal),
        name="provisional-account-sweeper",
    )

    from app.services.refresh_session_service import run_auth_state_sweeper

    application.state.auth_state_sweeper_task = asyncio.create_task(
        run_auth_state_sweeper(AsyncSessionLocal),
        name="auth-state-sweeper",
    )

    from app.services.calculator_gcode_artifact_service import run_gcode_artifact_sweeper

    application.state.gcode_artifact_sweeper_task = asyncio.create_task(
        run_gcode_artifact_sweeper(AsyncSessionLocal),
        name="calculator-gcode-artifact-sweeper",
    )

    from app.services.qr_identity_service import run_qr_binding_sweeper

    application.state.qr_binding_sweeper_task = asyncio.create_task(
        run_qr_binding_sweeper(AsyncSessionLocal),
        name="qr-binding-sweeper",
    )

    from app.services.inbound_mail_service import run_inbound_mail_poller

    application.state.inbound_mail_task = asyncio.create_task(
        run_inbound_mail_poller(AsyncSessionLocal),
        name="inbound-mail-poller",
    )

    from app.services.printer_bridge_usage_service import run_waiting_usage_sweeper

    application.state.waiting_usage_sweeper_task = asyncio.create_task(
        run_waiting_usage_sweeper(AsyncSessionLocal),
        name="waiting-usage-sweeper",
    )

    application.state.weighted_preset_refresh_task = asyncio.create_task(
        run_weighted_preset_refresh_worker(AsyncSessionLocal),
        name="weighted-preset-refresh-worker",
    )

    from app.services.agent_access_log import run_access_log_sweeper

    application.state.agent_access_log_sweeper_task = asyncio.create_task(
        run_access_log_sweeper(AsyncSessionLocal),
        name="agent-access-log-sweeper",
    )

    from app.services.catalog_quote_queue import run_quote_check_worker

    application.state.catalog_quote_check_task = asyncio.create_task(
        run_quote_check_worker(AsyncSessionLocal),
        name="catalog-quote-check-worker",
    )

    # The document renderer is a heavy native library loaded on first use, which
    # made the first person to ask for a quote after every deploy wait a second
    # and a half for someone else's import. Pay it here, in the background,
    # where nobody is waiting.
    application.state.pdf_warmup_task = asyncio.create_task(
        _warm_pdf_renderer(), name="pdf-renderer-warmup"
    )


async def _warm_pdf_renderer() -> None:
    import logging as _logging

    from starlette.concurrency import run_in_threadpool

    def load() -> None:
        from weasyprint import HTML  # noqa: F401

    try:
        await run_in_threadpool(load)
    except Exception:  # noqa: BLE001 — a missing renderer must not stop the server
        _logging.getLogger(__name__).warning("PDF renderer unavailable", exc_info=True)


async def _repair_verified_qr_codes(session_factory) -> None:
    import logging as _logging

    from app.services.qr_service import repair_verified_brand_qr_codes

    try:
        async with session_factory() as db:
            repaired = await repair_verified_brand_qr_codes(db)
            await db.commit()
        if repaired:
            _logging.getLogger(__name__).info(
                "Restored %d missing verified-brand QR codes", repaired
            )
    except Exception:  # noqa: BLE001 — recovery must never make the API unavailable
        # The public QR endpoint and representative fallback can still repair
        # individual labels if the background sweep cannot complete.
        _logging.getLogger(__name__).warning(
            "Failed to repair verified-brand QR codes", exc_info=True
        )


async def _stop_background_tasks(application: FastAPI) -> None:
    for name in (
        "settings_refresh_task",
        "brand_logo_task",
        "provisional_account_sweeper_task",
        "auth_state_sweeper_task",
        "gcode_artifact_sweeper_task",
        "qr_binding_sweeper_task",
        "inbound_mail_task",
        "waiting_usage_sweeper_task",
        "weighted_preset_refresh_task",
        "agent_access_log_sweeper_task",
        "catalog_quote_check_task",
        "pdf_warmup_task",
        "qr_repair_task",
    ):
        task = getattr(application.state, name, None)
        if task is None:
            continue
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


# Catalogue caching sits inside maintenance and CORS: a maintenance block must
# never be cached, and the CORS headers must reach even a 304.
app.add_middleware(CatalogueCacheMiddleware)

app.add_middleware(RangeHeaderMiddleware)

# Maintenance mode middleware (должен быть перед CORS для блокировки запросов)
app.add_middleware(MaintenanceMiddleware)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-API-Key",
        "X-CSRF-Token",
        "Idempotency-Key",
        "Accept",
        "Origin",
    ],
)

# Static files for uploaded files
upload_dir = get_upload_root_dir()
ensure_upload_dir_compatibility()

# The Python 3.11 slim runtime may not include /etc/mime.types.
mimetypes.add_type("image/webp", ".webp")


class PublicStaticFiles(StaticFiles):
    """Uploads mount minus assets that require an authorization decision.

    Proof files are served only via the authed endpoints
    /brand-requests/{id}/proof/{file} and /printer-requests/{id}/proof/{file}.
    Managed Wiki media is served via /api/v1/wiki/media/{public_id}.webp so staged
    assets cannot bypass the publication and ownership checks.
    """

    _protected_prefixes = (
        f"{PRIVATE_LOGO_DIR}/",
        "brand_requests/",
        "printer_requests/",
        "database_dumps/",
        "wiki_media/",
        "feedback_media/",
        "calculator_gcode_artifacts/",
    )
    _immutable_prefixes = (
        "avatars/",
        "brand_logos/",
    )

    async def get_response(self, path: str, scope):
        normalized_path = posixpath.normpath("/" + path.replace("\\", "/").lstrip("/")).lstrip("/").casefold()
        if (normalized_path + "/").startswith(self._protected_prefixes):
            raise StarletteHTTPException(status_code=404)
        if ("/uploads/" + normalized_path).startswith(LOCAL_LOGO_PREFIXES) and not normalized_path.lower().endswith(
            (".png", ".jpg", ".jpeg", ".bmp", ".webp")
        ):
            raise StarletteHTTPException(status_code=404)
        response = await super().get_response(path, scope)
        if response.status_code == 200 and normalized_path.startswith(self._immutable_prefixes):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


app.mount("/uploads", PublicStaticFiles(directory=str(upload_dir)), name="uploads")

# Static files for distributions (OrcaSlicer builds)
distributions_dir = Path(__file__).parent.parent / settings.DISTRIBUTIONS_DIR
distributions_dir.mkdir(parents=True, exist_ok=True)
app.mount("/distributions", StaticFiles(directory=str(distributions_dir)), name="distributions")

# Static files for QR codes (изображения QR-кодов для печати)
qr_codes_dir = Path(__file__).parent.parent / settings.QR_CODES_DIR
qr_codes_dir.mkdir(parents=True, exist_ok=True)
app.mount("/qr_codes", StaticFiles(directory=str(qr_codes_dir)), name="qr_codes")

# Static files for Wiki images
# Картинки лежат в wiki_content/images/, доступны по /wiki_content/images/
wiki_images_dir = Path(__file__).parent.parent / "wiki_content" / "images"
wiki_images_dir.mkdir(parents=True, exist_ok=True)
app.mount("/wiki_content/images", StaticFiles(directory=str(wiki_images_dir)), name="wiki-images")


# Health check endpoint
@app.get("/health")
async def health_check() -> dict[str, object]:
    """Health check endpoint."""
    from app.services.inbound_mail_service import mail_storage_health

    maintenance_info = get_maintenance_info()
    return {
        "status": "ok",
        "version": settings.VERSION,
        "plugin_api_level": PLUGIN_API_LEVEL,
        "project": settings.PROJECT_NAME,
        "maintenance_mode": maintenance_info["enabled"],
        "maintenance_message": maintenance_info["message"] if maintenance_info["enabled"] else None,
        "auth_region": geoip_database_health(),
        "inbound_mail_storage": mail_storage_health(),
    }


# Root endpoint
@app.get("/")
async def root() -> dict[str, str]:
    """Root endpoint."""
    return {
        "message": f"Welcome to {settings.PROJECT_NAME} API",
        "version": settings.VERSION,
        "docs": f"{settings.API_V1_PREFIX}/docs",
        "api": f"{settings.API_V1_PREFIX}",
    }


# Include API routers
from app.api.v1.api import api_router
from app.api.v1.endpoints import sitemap, spool_compat

app.include_router(api_router, prefix=settings.API_V1_PREFIX)
# Sitemap доступен без префикса API для SEO
app.include_router(sitemap.router)
# Clean spool_compat mount: /spool_compat/{api_key}/api/v1/spool
# Moonraker config: server: https://filamenthub.ru/spool_compat/{api_key}
app.include_router(spool_compat.router, prefix="/spool_compat")
