"""Endpoints for physical printers, Orca configurations, and material systems."""

import asyncio
import base64
import binascii
import json
import random
import time
from contextlib import suppress
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy import func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_active_user, require_printer_bundle_read
from app.core.errors import (
    ERR_DEVICE_NOT_FOUND,
    ERR_EXPORT_PRINTER_DISABLED,
    ERR_PHYSICAL_PRINTER_CURSOR_INVALID,
    ERR_PRINTER_ECONOMICS_RESIDUAL_ABOVE_PURCHASE,
    ERR_SERVER_BUSY,
    raise_error,
)
from app.core.security import decode_access_token, token_fingerprint
from app.db.session import get_db
from app.models.preset_usage_event import PresetUsageEvent, PresetUsageEventType
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool
from app.schemas.material_contract import (
    DifferentPrinters,
    DuplicatePrinterPair,
    MaterialSlotAssignmentUpdate,
    MaterialSystemAssignmentsClearRequest,
    MaterialSystemCreate,
    MaterialSystemUpdate,
    PhysicalPrinterConfigurationsUpdate,
    PhysicalPrinterConnectionSetup,
    PhysicalPrinterConnectorCreate,
    PhysicalPrinterCreate,
    PhysicalPrinterFeedResponse,
    PhysicalPrinterMergeRequest,
    PhysicalPrinterResponse,
    PhysicalPrinterSuggestion,
    PhysicalPrinterUpdate,
    PrinterSuggestionOutcome,
    PrinterSuggestionsResolve,
    PrinterUsageSetupResponse,
)
from app.schemas.orca_sync import OrcaPrinterRecoveryPlanRequest
from app.schemas.printer_economics import (
    POWER_PART_FIELDS,
    PRINTER_ECONOMICS_FIELDS,
    EconomicsReadinessContract,
    PrinterEconomicsResponse,
    PrinterEconomicsSuggestion,
    PrinterEconomicsSuggestionApply,
    PrinterEconomicsUpdate,
    residual_exceeds_purchase,
)
from app.services.contact_status_service import native_leases
from app.services.material_assignment_service import (
    clear_material_system_assignments,
    update_material_slot_assignment,
)
from app.services.material_contract_service import (
    create_material_system,
    create_physical_printer,
    current_bambu_tag_spools,
    delete_material_system,
    delete_physical_printer,
    list_physical_printer_page,
    list_physical_printers,
    require_physical_printer,
    set_physical_printer_configurations,
    update_material_system,
    update_physical_printer,
    upsert_physical_printer_connector,
)
from app.services.orca_printer_bundle_service import (
    build_orca_printer_archive,
    build_orca_printer_bundle,
    build_orca_printer_recovery_bundle,
)
from app.services.printer_bridge_service import (
    reconnect_klipper_connector_for_user,
    revoke_connector_for_user,
)
from app.services.printer_confirmation_service import (
    list_printer_suggestions,
    resolve_printer_suggestions,
    set_printer_confirmation,
)
from app.services.printer_contact_events import (
    CONTACT_PROTOCOL,
    STREAM_SECONDS,
    StreamLimitReached,
    StreamUnavailable,
    broker,
)
from app.services.printer_duplicate_service import (
    find_duplicate_printers,
    mark_printers_different,
)
from app.services.printer_economics_service import (
    DEFAULT_USAGE,
    ECONOMICS_SOURCES,
    USAGE_LIFE_HOURS,
    resolve_economics,
    suggest_economics,
)
from app.services.spool_shelf_filters import AVAILABLE_STATES
from app.services.workshop_scope import visible_printer_clause, visible_spool_clause
from app.services.workshop_service import printer_owner

router = APIRouter(prefix="/physical-printers", tags=["physical-printers"])


async def _respond_all(
    db: AsyncSession, printers: list[UserPrinterDevice], viewer: User,
) -> list[PhysicalPrinterResponse]:
    leases = await native_leases([printer.id for printer in printers if printer.api_key])
    bambu_tag_spools = await current_bambu_tag_spools(db, printers)
    # The identity, not ``viewer.id``: a service may have expired the session,
    # and reading an attribute would reload the user outside the event loop.
    viewer_id = sa_inspect(viewer).identity[0]
    foreign_owner_ids = {printer.user_id for printer in printers} - {viewer_id}
    owner_names: dict[int, str] = {}
    if foreign_owner_ids:
        rows = await db.execute(
            select(User.id, User.username).where(User.id.in_(foreign_owner_ids))
        )
        owner_names = {int(user_id): name for user_id, name in rows.all()}
    return [
        PhysicalPrinterResponse.from_model(
            printer, None if leases is None else leases.get(printer.id, False),
            bambu_tag_spools=bambu_tag_spools,
            viewer_id=viewer_id,
            owner_name=owner_names.get(printer.user_id),
        )
        for printer in printers
    ]


async def _respond(
    db: AsyncSession, printer: UserPrinterDevice, viewer: User
) -> PhysicalPrinterResponse:
    return (await _respond_all(db, [printer], viewer))[0]


def _encode_printer_cursor(printer: UserPrinterDevice) -> str:
    created_at = printer.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    payload = json.dumps(
        [created_at.astimezone(timezone.utc).isoformat(), printer.id],
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_printer_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        payload = json.loads(raw.decode("utf-8"))
        if (
            not isinstance(payload, list)
            or len(payload) != 2
            or not isinstance(payload[0], str)
            or not isinstance(payload[1], int)
            or isinstance(payload[1], bool)
            or not 1 <= payload[1] <= 2_147_483_647
        ):
            raise ValueError("invalid cursor payload")
        created_at = datetime.fromisoformat(payload[0])
        if created_at.tzinfo is None:
            raise ValueError("cursor timestamp must include timezone")
        return created_at.astimezone(timezone.utc), payload[1]
    except (
        binascii.Error,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        TypeError,
        OverflowError,
    ):
        raise_error(status.HTTP_422_UNPROCESSABLE_CONTENT, ERR_PHYSICAL_PRINTER_CURSOR_INVALID)


@router.post("/contact-ticket")
async def contact_ticket(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    response: Response,
) -> dict:
    from app.services.account_session_service import current_session_id

    session_id = current_session_id(request)
    user_id = current_user.id
    authorization = request.headers.get("authorization", "")
    token = (
        authorization.split(" ", 1)[1]
        if authorization.lower().startswith("bearer ")
        else request.cookies.get(settings.AUTH_ACCESS_COOKIE_NAME, "")
    )
    # Authentication above is authoritative. This second decode only bounds the
    # connection by the authenticated token's expiry. The one-use ticket travels
    # in the WebSocket subprotocol header, never a URL or persistent storage.
    payload = decode_access_token(token) or {}
    lifetime = max(0, min(random.uniform(STREAM_SECONDS * 0.8, STREAM_SECONDS), float(payload.get("exp", 0)) - time.time()))
    expires_at = time.time() + lifetime
    # The socket has no database dependency at all. Release this short auth
    # transaction before Redis; even a waiting ticket request holds no DB slot.
    await db.close()
    try:
        ticket = await broker.issue_ticket(
            user_id,
            token_fingerprint(token),
            expires_at,
            current_user.auth_version,
            session_id,
        )
    except StreamLimitReached:
        raise_error(429, ERR_SERVER_BUSY, headers={"Retry-After": "15"})
    except StreamUnavailable:
        raise_error(503, ERR_SERVER_BUSY, headers={"Retry-After": "30"})
    response.headers["Cache-Control"] = "private, no-store"
    return {"ticket": ticket}


@router.websocket("/contact-events")
async def contact_events(websocket: WebSocket) -> None:
    origin = websocket.headers.get("origin")
    protocols = websocket.scope.get("subprotocols", [])
    tickets = [value.removeprefix("fh-ticket.") for value in protocols if value.startswith("fh-ticket.")]
    if (origin and origin not in settings.CORS_ORIGINS) or CONTACT_PROTOCOL not in protocols or len(tickets) != 1:
        await websocket.close(code=1008)
        return
    try:
        session = await broker.consume_ticket(tickets[0])
        if not session or session["expires_at"] <= time.time():
            await websocket.close(code=1008)
            return
        async with broker.subscribe(
            session["user_id"],
            session["token_id"],
            session.get("auth_version", 0),
            session.get("session_id"),
        ) as subscription:
            if session["expires_at"] <= time.time() or not subscription.can_deliver():
                return
            await websocket.accept(subprotocol=CONTACT_PROTOCOL)
            # Uvicorn closes WebSockets with 1012 before draining requests on
            # shutdown. An HTTP event stream would instead delay a reload.
            disconnected = asyncio.create_task(websocket.receive())
            next_event = None
            try:
                async with asyncio.timeout(5):
                    await websocket.send_json({"type": "ready"})
                while (remaining := session["expires_at"] - time.time()) > 0:
                    next_event = asyncio.create_task(subscription.queue.get())
                    done, _ = await asyncio.wait(
                        {disconnected, next_event}, timeout=remaining,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    # This is a server-to-screen channel, not a command API:
                    # both disconnect and unsolicited client data end it.
                    if disconnected in done or next_event not in done:
                        break
                    update = next_event.result()
                    if update is None or not subscription.can_deliver():
                        break
                    async with asyncio.timeout(5):
                        await websocket.send_json(update)
            finally:
                tasks = [disconnected] + ([next_event] if next_event is not None else [])
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except (StreamUnavailable, WebSocketDisconnect, TimeoutError):
        # Expected disconnect/overload: reconnect uses backoff and fresh auth.
        return
    finally:
        with suppress(WebSocketDisconnect, RuntimeError):
            await websocket.close(code=1000)


@router.get("/{physical_printer_id}/merge-preview")
async def merge_preview(
    physical_printer_id: int, target_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict:
    from app.services.printer_merge_service import preview_printer_merge
    return await preview_printer_merge(db, current_user.id, physical_printer_id, target_id)


@router.post("/{physical_printer_id}/merge", status_code=status.HTTP_204_NO_CONTENT)
async def merge_items(
    physical_printer_id: int, payload: PhysicalPrinterMergeRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    from app.services.printer_merge_service import merge_printers
    await merge_printers(db, current_user.id, physical_printer_id, payload.target_id, payload.revision)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("", response_model=list[PhysicalPrinterResponse])
async def list_items(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[PhysicalPrinterResponse]:
    printers = await list_physical_printers(
        db, current_user.id, scope=await visible_printer_clause(db, current_user.id)
    )
    return await _respond_all(db, printers, current_user)


@router.get("/feed", response_model=PhysicalPrinterFeedResponse)
async def list_feed(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    size: Annotated[int, Query(ge=1, le=50)] = 12,
    cursor: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
) -> PhysicalPrinterFeedResponse:
    cursor_created_at, cursor_id = (
        _decode_printer_cursor(cursor) if cursor is not None else (None, None)
    )
    printers, total, has_more = await list_physical_printer_page(
        db,
        current_user.id,
        size=size,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
        scope=await visible_printer_clause(db, current_user.id),
    )
    return PhysicalPrinterFeedResponse(
        items=await _respond_all(db, printers, current_user),
        next_cursor=(_encode_printer_cursor(printers[-1]) if has_more and printers else None),
        has_more=has_more,
        total=total,
    )


@router.get("/usage-setup", response_model=PrinterUsageSetupResponse)
async def printer_usage_setup(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrinterUsageSetupResponse:
    """Facts the printer cards need to show the next step towards accounting."""
    has_spools = await db.scalar(
        select(UserSpool.id)
        .where(
            await visible_spool_clause(db, current_user.id),
            UserSpool.state.in_(AVAILABLE_STATES),
        )
        .limit(1)
    )
    rows = await db.execute(
        select(PresetUsageEvent.device_id, func.max(PresetUsageEvent.created_at))
        .where(
            # By the printer, not by the spool's owner: in a shared printer the
            # spool that was charged may be another workshop member's.
            PresetUsageEvent.device_id.in_(
                select(UserPrinterDevice.id).where(
                    await visible_printer_clause(db, current_user.id)
                )
            ),
            PresetUsageEvent.event_type == PresetUsageEventType.printer_report,
        )
        .group_by(PresetUsageEvent.device_id)
    )
    return PrinterUsageSetupResponse(
        has_spools=has_spools is not None,
        last_usage_at=dict(rows.tuples().all()),
    )


@router.get("/duplicates", response_model=list[DuplicatePrinterPair])
async def list_duplicates(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[dict]:
    """Pairs of workshop cards that look like one machine, for a merge hint."""
    return await find_duplicate_printers(db, current_user.id)


@router.post("/duplicates/different", status_code=status.HTTP_204_NO_CONTENT)
async def answer_different_printers(
    payload: DifferentPrinters,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    """The two cards are two machines: do not suggest this merge again."""
    await mark_printers_different(db, current_user.id, *payload.printer_ids)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/suggestions", response_model=list[PhysicalPrinterSuggestion])
async def list_suggestions(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[dict]:
    return await list_printer_suggestions(db, current_user.id)


@router.post("/suggestions/resolve", response_model=list[PrinterSuggestionOutcome])
async def resolve_suggestions(
    payload: PrinterSuggestionsResolve,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[dict]:
    return await resolve_printer_suggestions(
        db,
        current_user.id,
        [(item.id, item.action == "dismiss") for item in payload.items],
    )


@router.post("/{physical_printer_id}/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_item(
    physical_printer_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    await set_printer_confirmation(db, current_user.id, physical_printer_id, dismiss=False)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{physical_printer_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT)
async def dismiss_item(
    physical_printer_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    await set_printer_confirmation(db, current_user.id, physical_printer_id, dismiss=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/orcaslicer-recovery-plan", response_model=None)
async def get_orcaslicer_recovery_plan(
    payload: OrcaPrinterRecoveryPlanRequest,
    current_user: Annotated[User, Depends(require_printer_bundle_read)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict:
    """Preview recoverable profiles for one exact Orca account on user action."""

    if not (
        current_user.allow_printer_profiles_export
        or current_user.allow_print_profiles_export
    ):
        raise_error(status.HTTP_403_FORBIDDEN, ERR_EXPORT_PRINTER_DISABLED)
    return await build_orca_printer_recovery_bundle(
        db=db,
        user_id=current_user.id,
        source_instance_id=payload.source_instance_id,
        account_id=payload.account_id,
        include_machine_profiles=current_user.allow_printer_profiles_export,
        include_process_profiles=current_user.allow_print_profiles_export,
        machine_snapshot_complete=payload.machine_snapshot_complete,
        machine_present_local_profile_ids=set(
            payload.machine_present_local_profile_ids
        ),
        process_snapshot_complete=payload.process_snapshot_complete,
        process_present_local_profile_ids=set(
            payload.process_present_local_profile_ids
        ),
    )


@router.post(
    "", response_model=PhysicalPrinterResponse, status_code=status.HTTP_201_CREATED
)
async def create_item(
    payload: PhysicalPrinterCreate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    printer = await create_physical_printer(db, current_user.id, payload)
    return await _respond(db, printer, current_user)


@router.get("/{physical_printer_id}", response_model=PhysicalPrinterResponse)
async def get_item(
    physical_printer_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    owner = await printer_owner(db, current_user, physical_printer_id)
    printer = await require_physical_printer(db, owner.id, physical_printer_id)
    return await _respond(db, printer, current_user)


@router.post("/{physical_printer_id}/connection-setup", response_model=PhysicalPrinterResponse)
async def setup_connection(
    physical_printer_id: int,
    payload: PhysicalPrinterConnectionSetup,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    from app.services.orca_import_guard import hold_account_import_lock
    from app.services.printer_setup_service import attach_setup_connection, setup_material_system

    await hold_account_import_lock(db, current_user.id)
    await require_physical_printer(db, current_user.id, physical_printer_id)
    await attach_setup_connection(db, current_user.id, physical_printer_id, payload.connection)
    if payload.material_system_update is not None:
        await update_material_system(
            db, current_user.id, physical_printer_id, payload.material_system_id,
            payload.material_system_update, commit=False,
        )
    await setup_material_system(db, current_user.id, physical_printer_id, payload.material_system)
    await db.commit()
    return await _respond(
        db,
        await require_physical_printer(db, current_user.id, physical_printer_id),
        current_user,
    )


@router.get("/{physical_printer_id}/orcaslicer-bundle", response_model=None)
async def get_orcaslicer_bundle(
    physical_printer_id: int,
    current_user: Annotated[User, Depends(require_printer_bundle_read)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    archive: bool = False,
) -> dict | Response:
    """Build a user-requested managed Orca bundle for one physical printer."""
    if not current_user.allow_printer_profiles_export:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_EXPORT_PRINTER_DISABLED)
    owner = await printer_owner(db, current_user, physical_printer_id)
    printer = await require_physical_printer(db, owner.id, physical_printer_id)
    bundle = await build_orca_printer_bundle(
        db=db,
        physical_printer=printer,
        user_id=owner.id,
        include_process_profiles=current_user.allow_print_profiles_export,
    )
    if archive:
        return Response(
            content=build_orca_printer_archive(bundle),
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="filamenthub-printer-{physical_printer_id}.zip"'
                )
            },
        )
    return bundle


@router.delete("/{physical_printer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_item(
    physical_printer_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> None:
    """Remove a physical printer the user no longer has.

    Spools loaded in its gates go back to the shelf first: they are real
    material the person still owns, and the foreign keys would otherwise leave
    them pointing at gates that no longer exist. Material systems, gate states,
    configuration links and connection bindings go with the printer; print
    history keeps its rows and simply loses the device reference.
    """
    await delete_physical_printer(db, current_user.id, physical_printer_id)


@router.patch("/{physical_printer_id}", response_model=PhysicalPrinterResponse)
async def patch_item(
    physical_printer_id: int,
    payload: PhysicalPrinterUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    owner = await printer_owner(db, current_user, physical_printer_id, write=True)
    printer = await update_physical_printer(db, owner.id, physical_printer_id, payload)
    return await _respond(db, printer, current_user)


@router.put(
    "/{physical_printer_id}/configurations",
    response_model=PhysicalPrinterResponse,
)
async def replace_configurations(
    physical_printer_id: int,
    payload: PhysicalPrinterConfigurationsUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    printer = await set_physical_printer_configurations(
        db, current_user.id, physical_printer_id, payload
    )
    return await _respond(db, printer, current_user)


@router.post(
    "/{physical_printer_id}/material-systems",
    response_model=PhysicalPrinterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_material_system(
    physical_printer_id: int,
    payload: MaterialSystemCreate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    owner = await printer_owner(db, current_user, physical_printer_id, write=True)
    printer = await create_material_system(db, owner.id, physical_printer_id, payload)
    return await _respond(db, printer, current_user)


@router.patch(
    "/{physical_printer_id}/material-systems/{material_system_id}",
    response_model=PhysicalPrinterResponse,
)
async def patch_material_system(
    physical_printer_id: int,
    material_system_id: int,
    payload: MaterialSystemUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    owner = await printer_owner(db, current_user, physical_printer_id, write=True)
    printer = await update_material_system(
        db, owner.id, physical_printer_id, material_system_id, payload
    )
    return await _respond(db, printer, current_user)


@router.delete(
    "/{physical_printer_id}/material-systems/{material_system_id}",
    response_model=PhysicalPrinterResponse,
)
async def remove_material_system(
    physical_printer_id: int,
    material_system_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    owner = await printer_owner(db, current_user, physical_printer_id, write=True)
    printer = await delete_material_system(
        db, owner.id, physical_printer_id, material_system_id
    )
    return await _respond(db, printer, current_user)


@router.delete(
    "/{physical_printer_id}/connectors/{connector_id}",
    response_model=PhysicalPrinterResponse,
)
async def revoke_connector(
    physical_printer_id: int,
    connector_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    """Revoke one helper's link; the printer and its other links stay."""
    await revoke_connector_for_user(
        db,
        user_id=current_user.id,
        physical_printer_id=physical_printer_id,
        connector_id=connector_id,
    )
    return await _respond(
        db,
        await require_physical_printer(db, current_user.id, physical_printer_id),
        current_user,
    )


@router.post(
    "/{physical_printer_id}/connectors/{connector_id}/reconnect",
    response_model=PhysicalPrinterResponse,
)
async def reconnect_klipper_connector(
    physical_printer_id: int,
    connector_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    await reconnect_klipper_connector_for_user(
        db, user_id=current_user.id, physical_printer_id=physical_printer_id, connector_id=connector_id,
    )
    return await _respond(
        db,
        await require_physical_printer(db, current_user.id, physical_printer_id),
        current_user,
    )


@router.put(
    "/{physical_printer_id}/connectors",
    response_model=PhysicalPrinterResponse,
)
async def upsert_connector(
    physical_printer_id: int,
    payload: PhysicalPrinterConnectorCreate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    printer = await upsert_physical_printer_connector(
        db, current_user.id, physical_printer_id, payload
    )
    return await _respond(db, printer, current_user)


@router.patch(
    "/{physical_printer_id}/material-slots/{material_slot_id}",
    response_model=PhysicalPrinterResponse,
)
async def patch_material_slot_assignment(
    physical_printer_id: int,
    material_slot_id: int,
    payload: MaterialSlotAssignmentUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    # The slot is the owner's: a member's change is made as the owner, and the
    # assignment service checks the spool against everyone the printer takes.
    owner = await printer_owner(db, current_user, physical_printer_id, write=True)
    owner_id = owner.id
    await update_material_slot_assignment(
        db,
        owner,
        physical_printer_id=physical_printer_id,
        material_slot_id=material_slot_id,
        payload=payload,
    )
    printer = await require_physical_printer(db, owner_id, physical_printer_id)
    return await _respond(db, printer, current_user)


@router.post(
    "/{physical_printer_id}/material-systems/{material_system_id}/clear",
    response_model=PhysicalPrinterResponse,
)
async def clear_material_system(
    physical_printer_id: int,
    material_system_id: int,
    payload: MaterialSystemAssignmentsClearRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PhysicalPrinterResponse:
    owner = await printer_owner(db, current_user, physical_printer_id, write=True)
    owner_id = owner.id
    await clear_material_system_assignments(
        db,
        owner,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        payload=payload,
    )
    printer = await require_physical_printer(db, owner_id, physical_printer_id)
    return await _respond(db, printer, current_user)


async def _economics_response(
    db: AsyncSession, printer: UserPrinterDevice
) -> PrinterEconomicsResponse:
    resolved = await resolve_economics(db, printer)
    if resolved.readiness is None:
        raise RuntimeError("economics readiness was not resolved")
    return PrinterEconomicsResponse(
        printer_id=printer.id,
        configured=any(
            value is not None
            for value in (
                printer.purchase_cost,
                printer.residual_value,
                printer.useful_life_hours,
                printer.average_power_watts,
                printer.power_hotend_w,
                printer.power_bed_w,
                printer.power_steppers_w,
                printer.power_electronics_w,
                printer.maintenance_cost_per_hour,
                printer.machine_hour_rate,
            )
        ),
        purchase_cost=printer.purchase_cost,
        residual_value=printer.residual_value,
        useful_life_hours=printer.useful_life_hours,
        average_power_watts=printer.average_power_watts,
        power_hotend_w=printer.power_hotend_w,
        power_bed_w=printer.power_bed_w,
        power_steppers_w=printer.power_steppers_w,
        power_electronics_w=printer.power_electronics_w,
        maintenance_cost_per_hour=printer.maintenance_cost_per_hour,
        machine_hour_rate=printer.machine_hour_rate,
        economics_currency=printer.economics_currency,
        calculator_currency=resolved.currency,
        depreciation_per_hour=round(resolved.depreciation_per_hour, 2),
        electricity_per_hour=round(resolved.electricity_per_hour, 2),
        maintenance_per_hour=round(resolved.maintenance_per_hour, 2),
        machine_cost_per_hour=round(resolved.machine_cost_per_hour, 2),
        effective_machine_hour_rate=round(resolved.machine_hour_rate, 2),
        rate_below_cost=resolved.rate_below_cost,
        calculator_printer_power_w=round(resolved.printer_power_w, 2),
        calculator_printing_rate_per_hour=round(resolved.printing_rate_per_hour, 2),
        calculator_amortization_rate_per_hour=round(
            resolved.amortization_rate_per_hour, 2
        ),
        calculator_electricity_cost_per_kwh=round(resolved.electricity_cost_per_kwh, 2),
        sources=resolved.sources,
        applied_sources=resolved.applied_sources,
        field_sources={
            field_name: source
            for field_name, source in (printer.economics_field_sources or {}).items()
            if field_name in PRINTER_ECONOMICS_FIELDS and source in ECONOMICS_SOURCES
        },
        readiness=EconomicsReadinessContract.model_validate(asdict(resolved.readiness)),
    )


async def _locked_economics_printer(
    db: AsyncSession, user_id: int, physical_printer_id: int
) -> UserPrinterDevice:
    """Lock values and their provenance so sparse writes cannot lose each other."""
    printer = await db.scalar(
        select(UserPrinterDevice)
        .where(
            UserPrinterDevice.id == physical_printer_id,
            UserPrinterDevice.user_id == user_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if printer is None:
        raise_error(404, ERR_DEVICE_NOT_FOUND)
    return printer


@router.get("/{physical_printer_id}/economics", response_model=PrinterEconomicsResponse)
async def get_economics(
    physical_printer_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrinterEconomicsResponse:
    """What this machine costs to run, and what the calculator will charge."""
    owner = await printer_owner(db, current_user, physical_printer_id)
    printer = await require_physical_printer(db, owner.id, physical_printer_id)
    return await _economics_response(db, printer)


@router.patch("/{physical_printer_id}/economics", response_model=PrinterEconomicsResponse)
async def update_economics(
    physical_printer_id: int,
    payload: PrinterEconomicsUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrinterEconomicsResponse:
    """Set once, change whenever. Fields left out keep their current value."""
    printer = await _locked_economics_printer(
        db, current_user.id, physical_printer_id
    )
    purchase_cost = (
        payload.purchase_cost
        if "purchase_cost" in payload.model_fields_set
        else printer.purchase_cost
    )
    residual_value = (
        payload.residual_value
        if "residual_value" in payload.model_fields_set
        else printer.residual_value
    )
    if residual_exceeds_purchase(purchase_cost, residual_value):
        raise_error(422, ERR_PRINTER_ECONOMICS_RESIDUAL_ABOVE_PURCHASE)
    field_sources = dict(printer.economics_field_sources or {})
    for field_name in payload.model_fields_set:
        value = getattr(payload, field_name)
        setattr(printer, field_name, value)
        if value is None:
            field_sources.pop(field_name, None)
        else:
            field_sources[field_name] = "printer_explicit"
    # A complete part breakdown outranks the total when resolving power, so a
    # typed total would otherwise be stored and silently ignored.
    if (
        payload.average_power_watts is not None
        and not payload.model_fields_set & POWER_PART_FIELDS
    ):
        for field_name in POWER_PART_FIELDS:
            setattr(printer, field_name, None)
            field_sources.pop(field_name, None)
    printer.economics_field_sources = field_sources
    await db.commit()
    await db.refresh(printer)
    return await _economics_response(db, printer)


@router.post(
    "/{physical_printer_id}/economics/apply-suggestion",
    response_model=PrinterEconomicsResponse,
)
async def apply_economics_suggestion(
    physical_printer_id: int,
    payload: PrinterEconomicsSuggestionApply,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PrinterEconomicsResponse:
    """Persist only server-computed physical estimates with catalog provenance."""
    printer = await _locked_economics_printer(
        db, current_user.id, physical_printer_id
    )
    suggestion = await suggest_economics(db, printer, payload.usage)
    field_sources = dict(printer.economics_field_sources or {})
    for field_name in payload.fields:
        setattr(printer, field_name, getattr(suggestion, field_name))
        field_sources[field_name] = "catalog_estimate"
    printer.economics_field_sources = field_sources
    await db.commit()
    await db.refresh(printer)
    return await _economics_response(db, printer)


@router.get(
    "/{physical_printer_id}/economics/suggestion",
    response_model=PrinterEconomicsSuggestion,
)
async def get_economics_suggestion(
    physical_printer_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    usage: str = DEFAULT_USAGE,
) -> PrinterEconomicsSuggestion:
    """Starting numbers, so nobody has to know their printer's wattage first."""
    owner = await printer_owner(db, current_user, physical_printer_id)
    printer = await require_physical_printer(db, owner.id, physical_printer_id)
    suggestion = await suggest_economics(
        db, printer, usage if usage in USAGE_LIFE_HOURS else DEFAULT_USAGE
    )
    machine = suggestion.machine
    return PrinterEconomicsSuggestion(
        printer_id=printer.id,
        machine_class=machine.machine_class,
        confidence=machine.confidence,
        vendor=machine.vendor,
        model_name=machine.model_name,
        bed_max_mm=machine.bed_max_mm,
        extruders=machine.extruders,
        usage=suggestion.usage,
        average_power_watts=suggestion.average_power_watts,
        power_hotend_w=suggestion.power_hotend_w,
        power_bed_w=suggestion.power_bed_w,
        power_steppers_w=suggestion.power_steppers_w,
        power_electronics_w=suggestion.power_electronics_w,
        useful_life_hours=suggestion.useful_life_hours,
        maintenance_cost_per_hour=suggestion.maintenance_cost_per_hour,
        orca_time_cost=machine.orca_time_cost,
    )
