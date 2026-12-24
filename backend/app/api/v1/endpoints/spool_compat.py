"""Spool compatibility endpoints for Happy Hare / Moonraker integration."""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import re
from datetime import datetime, timezone
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import Field, field_validator
from sqlalchemy import or_, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.config import settings
from app.core.dependencies import warm_material_reference
from app.core.security import device_api_key_lookup_candidates
from app.core.tag_identity import (
    happy_hare_tag_value,
    normalize_tag_format,
    normalize_tag_uid,
    parse_happy_hare_tag_list,
)
from app.db.session import AsyncSessionLocal, get_db
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.material_system import MaterialSystem, PhysicalPrinterConnector
from app.models.preset import PUBLIC_PRESET_STATUSES, Preset
from app.models.preset_gate_state import PresetGateState, PresetGateStateSource
from app.models.preset_usage_event import PresetUsageEventType
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool, UserSpoolState
from app.schemas.base import BaseModel
from app.services.contact_status_service import NATIVE_MIRROR_TRANSPORTS, NativeLease
from app.services.material_contract_service import MAX_GATE_INDEX
from app.services.material_reference_service import (
    load_material_reference,
    material_reference,
    weight_from_length,
)
from app.services.orcaslicer_preset_contract import came_from_orca, is_inherited_temperature
from app.services.preset_slot_sync_service import (
    claim_printer_hostname,
    touch_device_last_seen,
)
from app.services.printer_contact_events import publish_committed_contacts
from app.services.spool_compat_resource_service import (
    CompatExtraValidationError,
    get_ref,
    get_spool_material_context,
    validate_declared_extra,
)
from app.services.spool_material_service import set_spool_filament_with_qr_guard
from app.services.spool_service import (
    assign_spool_to_gate,
    clear_spool_gate_assignments,
    clear_spool_location_projection,
    lock_spool_row,
    release_spool_location,
    shelf_spool_if_unassigned,
    spool_has_reservations,
)
from app.services.spool_tag_service import (
    SpoolTagConflict,
    find_spool_tag,
    link_spool_tag,
    list_spool_tags,
    replace_spool_tags,
    unlink_spool_tag,
)
from app.services.spool_usage_service import (
    append_spoolman_usage_checkpoint,
    find_printer_report_replay,
    find_spoolman_usage_checkpoint,
    latest_spool_balance_observation,
    mark_printer_report_replay,
    octoprint_job_ref,
    record_spool_usage,
    resolve_assigned_preset_id,
    spoolman_usage_checkpoint_meta,
)
from app.services.stock_alert_service import (
    announce_spool_out_by_estimate,
    refresh_stock_alerts,
)
from app.services.tag_scan_relay import claim_broadcast, remember_reader
from app.services.workshop_scope import (
    held_spool_filter,
    may_remove_for,
    visible_spool_clause,
    workshop_peer_ids,
)

from . import (
    spool_compat_catalog,
    spool_compat_external,
    spool_compat_fields,
    spool_compat_tags,
)
from .spool_compat_wire import SpoolmanJSONResponse, drop_none
from .spool_compat_ws import SPOOL_POOL, TAG_SCAN_POOL, Pool, spool_ws_manager

logger = logging.getLogger(__name__)

router = APIRouter(tags=["spool_compat"], dependencies=[Depends(warm_material_reference)])

_SPOOL_LINKED_TO_ORDERS = (
    "This spool is linked to orders and cannot be deleted. Archive it instead."
)

_LOCATION_PATTERN = re.compile(r"^(?P<device>.+):\s*gate\s*(?P<gate>\d+)$", re.IGNORECASE)
_LOCATION_FALLBACK_PATTERN = re.compile(r"^(?P<device>.+):\s*(?P<gate>\d+)$")
_LOCATION_HH_PATTERN = re.compile(r"^(?P<device>.+?)\s*@\s*MMU\s+Gate\s*:\s*(?P<gate>\d+)$", re.IGNORECASE)
_LOCATION_FILTER_TOOL = re.compile(r"^[Tt](\d+)$")
_LOCATION_FILTER_GATE = re.compile(r"^[Gg]ate\s*(\d+)$")
_DEFAULT_FILAMENT_DIAMETER = 1.75


class SpoolCompatSyncResponse(BaseModel):
    """Legacy response schema for deprecated /sync endpoint."""

    status: str
    message: str


class SpoolUseBody(BaseModel):
    """Compatibility body for /v1/spool/{id}/use endpoint."""

    use_length: float | None = Field(default=None, gt=0)
    use_weight: float | None = Field(default=None, gt=0)


class SpoolMeasureBody(BaseModel):
    """Compatibility body for /v1/spool/{id}/measure endpoint."""

    weight: float = Field(gt=0)


class SpoolCreateBody(BaseModel):
    """Compatibility body for POST /v1/spool."""

    filament_id: int = Field(gt=0)
    price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    spool_weight: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    first_used: datetime | None = None
    last_used: datetime | None = None
    initial_weight: float | None = Field(default=None, gt=0)
    used_weight: float | None = Field(default=None, ge=0)
    remaining_weight: float | None = Field(default=None, ge=0)
    location: str | None = Field(default=None, max_length=128)
    lot_nr: str | None = Field(default=None, max_length=100)
    comment: str | None = Field(default=None, max_length=500)
    archived: bool = Field(default=False)
    extra: dict[str, str | None] | None = None


class SpoolPatchBody(BaseModel):
    """Compatibility body for PATCH /v1/spool/{id}."""

    filament_id: int | None = Field(default=None, gt=0)
    price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    spool_weight: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    first_used: datetime | None = None
    last_used: datetime | None = None
    initial_weight: float | None = Field(default=None, gt=0)
    used_weight: float | None = Field(default=None, ge=0)
    remaining_weight: float | None = Field(default=None, ge=0)
    location: str | None = Field(default=None, max_length=128)
    lot_nr: str | None = Field(default=None, max_length=100)
    comment: str | None = Field(default=None, max_length=500)
    archived: bool | None = None
    extra: dict[str, str | None] | None = None


class SpoolTagBody(BaseModel):
    uid: str = Field(min_length=1, max_length=128)
    format: str | None = Field(default=None, max_length=32)

    @field_validator("uid")
    @classmethod
    def normalize_uid(cls, value: str) -> str:
        return normalize_tag_uid(value)

    @field_validator("format")
    @classmethod
    def normalize_format(cls, value: str | None) -> str | None:
        return normalize_tag_format(value)


class TagScanBody(SpoolTagBody):
    reader_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
    name: str | None = Field(default=None, max_length=64)
    payload_b64: str | None = Field(default=None, max_length=8192)
    # Off by default: a plain scan never creates anything.
    create: bool = False


# The Spoolman release this API is held to. Clients gate features on it.
SPOOLMAN_PARITY_VERSION = "0.27.1"


def _err(code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=code, content={"message": message})


def _spool_compat_ui_url(request: Request) -> str:
    """Return the safe frontend destination for browser-opened Spoolman URLs."""
    if settings.DEBUG:
        hostname = request.url.hostname
        trusted_dev_host = hostname == "localhost"
        if hostname and not trusted_dev_host:
            try:
                ipaddress.ip_address(hostname)
                trusted_dev_host = True
            except ValueError:
                trusted_dev_host = False

        if hostname and trusted_dev_host:
            host = f"[{hostname}]" if ":" in hostname else hostname
            return f"{request.url.scheme}://{host}:3000/profile?tab=spools"

    return f"{settings.BASE_URL.rstrip('/')}/profile?tab=spools"


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _strip_hex(value: str | None) -> str | None:
    if not value:
        return None
    return value.strip().lstrip("#")


def _length_from_weight(weight_g: float | None, density: float, diameter_mm: float) -> float | None:
    if weight_g is None or weight_g < 0 or density <= 0 or diameter_mm <= 0:
        return None
    radius = diameter_mm / 2.0
    area_mm2 = math.pi * radius * radius
    volume_mm3 = (weight_g / density) * 1000.0
    return max(volume_mm3 / area_mm2, 0.0)


def _filament_density(filament: Filament | None) -> float:
    if filament is not None and filament.density and filament.density > 0:
        return filament.density
    return material_reference().density(filament.material_type if filament is not None else None)


def _filament_diameter(filament: Filament | None) -> float:
    if filament is not None and filament.diameter and filament.diameter > 0:
        return filament.diameter
    return _DEFAULT_FILAMENT_DIAMETER


def _representative_preset(filament: Filament) -> Preset | None:
    """Pick the preset whose temperatures best represent this filament.

    Prefers official, approved, active presets (ranked by rating/usage), then
    falls back to any approved active preset. Requires filament.presets to be
    eagerly loaded by the caller (lazy access is not allowed under async).
    """
    presets = [
        p
        for p in (filament.presets or [])
        if p.active and p.moderation_status in PUBLIC_PRESET_STATUSES
    ]
    if not presets:
        return None
    officials = [p for p in presets if p.is_official]
    pool = officials or presets
    return max(pool, key=lambda p: (p.rating or 0.0, p.usage_count or 0, p.id or 0))


def _preset_temps(preset: Preset, filament: Filament | None) -> tuple[float, float]:
    """Extruder/bed temperatures of a concrete preset.

    A temperature the preset leaves to its Orca parent is only a stand-in in
    the column (200 / 60 °C); the gate gets the material's typical value
    instead, as it does for a gate with no preset.
    """
    settings = preset.orcaslicer_settings
    imported = came_from_orca(preset.import_evidence, settings)
    defaults = _material_default_temps(filament)

    def pick(field: str, value: float, default: float | None) -> float:
        if default is not None and is_inherited_temperature(
            field, value, settings, imported=imported
        ):
            return float(default)
        return float(value)

    return (
        pick("extruder_temp", preset.extruder_temp, defaults[0]),
        pick("bed_temp", preset.bed_temp, defaults[1]),
    )


def _material_default_temps(filament: Filament | None) -> tuple[float | None, float | None]:
    """Typical temperatures of the material, used when no preset is available.

    Happy Hare maps these onto the gate map and runs int(temp) on them, so a
    None value crashes the whole MMU_GATE_MAP update. The filament's own
    published range wins; then the catalog's typical values for its type; a
    type the catalog knows nothing about gets the catalog-wide typical values.
    """
    if filament is None:
        return None, None
    own_nozzle = _midpoint(filament.recommended_nozzle_temp_min, filament.recommended_nozzle_temp_max)
    own_bed = _midpoint(filament.recommended_bed_temp_min, filament.recommended_bed_temp_max)
    typical_nozzle, typical_bed = material_reference().temperatures(filament.material_type)
    return (
        own_nozzle if own_nozzle is not None else typical_nozzle,
        own_bed if own_bed is not None else typical_bed,
    )


def _midpoint(low: int | None, high: int | None) -> float | None:
    points = [float(value) for value in (low, high) if value is not None]
    return sum(points) / len(points) if points else None


def _filament_temps(filament: Filament | None) -> tuple[float | None, float | None]:
    """Gate-less temperatures for a filament (e.g. the filament catalog).

    With no gate binding to read a concrete preset from, prefer the filament's
    representative preset, then fall back to per-material defaults.
    """
    if filament is None:
        return None, None
    preset = _representative_preset(filament)
    if preset is not None:
        return _preset_temps(preset, filament)
    return _material_default_temps(filament)


def _filament_payload(
    filament: Filament | None,
    fallback_id: int,
    initial_weight: float | None = None,
    temp_override: tuple[float | None, float | None] | None = None,
) -> dict:
    density = _filament_density(filament)
    diameter = _filament_diameter(filament)
    extruder_temp, bed_temp = temp_override if temp_override is not None else _filament_temps(filament)
    brand = filament.brand if filament is not None else None
    # Spoolman filament.weight = net weight of filament in a full spool (grams).
    # Use filament.spool_weight from DB; fallback to spool's initial_weight_g
    # when the filament-level field is not populated.
    filament_weight = (filament.spool_weight if filament is not None else None) or initial_weight
    return {
        "id": filament.id if filament is not None else fallback_id,
        "registered": _iso(filament.created_at) if filament is not None else _iso(datetime.now(timezone.utc)),
        "name": filament.name if filament is not None else f"Spool {fallback_id}",
        "vendor": (
            {
                "id": brand.id,
                "registered": _iso(brand.created_at),
                "name": brand.name,
                "comment": brand.description,
                "empty_spool_weight": None,
                "external_id": None,
                "extra": {},
            }
            if brand is not None
            else None
        ),
        "material": filament.material_type if filament is not None else "Unknown",
        "price": filament.price_per_kg if filament is not None else None,
        "density": density,
        "diameter": diameter,
        "weight": filament_weight,
        "spool_weight": filament.empty_spool_weight_g if filament is not None else None,
        "article_number": None,
        "comment": None,
        "settings_extruder_temp": extruder_temp,
        "settings_bed_temp": bed_temp,
        "color_hex": _strip_hex(filament.color_hex if filament is not None else None),
        "multi_color_hexes": None,
        "multi_color_direction": None,
        "external_id": None,
        "extra": {},
    }


def _spool_price(spool: UserSpool, filament: Filament | None) -> float | None:
    if spool.price is not None:
        return round(spool.price, 4)
    if filament is None or filament.price_per_kg is None:
        return None
    if filament.price_per_kg < 0 or spool.initial_weight_g <= 0:
        return None
    return round((filament.price_per_kg * spool.initial_weight_g) / 1000.0, 4)


async def _resolve_user_and_device(
    db: AsyncSession, api_key: str | None
) -> tuple[User | None, UserPrinterDevice | None]:
    """Resolve user and device by per-device API key."""
    if not api_key:
        return None, None
    lookup_candidates = device_api_key_lookup_candidates(api_key)
    row = await db.execute(
        select(UserPrinterDevice, User)
        .join(User, UserPrinterDevice.user_id == User.id)
        .where(
            or_(
                UserPrinterDevice.api_key.in_(lookup_candidates),
                UserPrinterDevice.pending_api_key.in_(lookup_candidates),
            ),
            User.active.is_(True),
        )
    )
    result = row.first()
    if result is None:
        return None, None
    device, user = result
    if device.pending_api_key in lookup_candidates:
        # First request with the replacement key: it takes over and the old one
        # stops working, exactly once.
        device.api_key, device.pending_api_key = device.pending_api_key, None
    touch_device_last_seen(device)
    device.native_last_seen_at = device.last_seen_at
    return user, device


async def _accept_printer_name_hint(
    db: AsyncSession,
    device: UserPrinterDevice,
    printer_name: str | None,
) -> None:
    normalized = printer_name.strip() if printer_name is not None else ""
    if not normalized:
        return
    await claim_printer_hostname(db, device, normalized)
    await db.flush()


async def _build_location_map(
    db: AsyncSession, user_id: int, *, spool_ids: list[int] | None = None
) -> tuple[dict[int, str], dict[int, tuple[str, int, str, Preset | None]]]:
    """Return (location_map, gate_meta_map).

    The workshop shares its printers and spools, so this covers every
    member's printer.

    location_map:  spool_id → "DeviceName @ MMU Gate:N"
    gate_meta_map: spool_id → (device_name, gate_index, printer_hostname, gate_preset)

    gate_preset is the preset bound to that gate from the web/profile UI, or
    None when the gate has no preset assigned.
    """
    peers = await workshop_peer_ids(db, user_id)
    result = await db.execute(
        select(PresetGateState, UserPrinterDevice)
        .join(UserPrinterDevice, UserPrinterDevice.id == PresetGateState.device_id)
        .options(joinedload(PresetGateState.preset))
        .where(
            PresetGateState.user_id.in_(peers),
            PresetGateState.spool_id.is_not(None),
            PresetGateState.is_active.is_(True),
            *([PresetGateState.spool_id.in_(spool_ids)] if spool_ids is not None else []),
        )
        .order_by(PresetGateState.updated_at.desc())
    )
    location_map: dict[int, str] = {}
    gate_meta_map: dict[int, tuple[str, int, str, Preset | None]] = {}
    for gate_state, device in result.all():
        if gate_state.spool_id is None or gate_state.spool_id in location_map:
            continue
        device_name = device.name or device.device_fingerprint
        hostname = device.printer_hostname or ""
        location_map[gate_state.spool_id] = f"{device_name} @ MMU Gate:{gate_state.gate_index}"
        gate_meta_map[gate_state.spool_id] = (
            device_name,
            gate_state.gate_index,
            hostname,
            gate_state.preset,
        )
    return location_map, gate_meta_map


def _to_spool_payload(
    spool: UserSpool,
    location_map: dict[int, str],
    gate_meta_map: dict[int, tuple[str, int, str, Preset | None]] | None = None,
    tag_map: dict[int, list] | None = None,
) -> dict:
    filament = spool.filament
    density = _filament_density(filament)
    diameter = _filament_diameter(filament)
    remaining_weight = max(spool.initial_weight_g - spool.used_weight_g, 0.0)
    location = location_map.get(spool.id)

    # Gate temperatures: a preset bound to the gate (web/profile UI) wins; when
    # the gate has no preset we fall back to per-material defaults so Happy Hare
    # never receives None. Left None here for spools that are not on any gate,
    # in which case _filament_payload derives gate-less defaults.
    temp_override: tuple[float | None, float | None] | None = None

    # Merge extra: start from stored spool.extra, then fill in HH gate fields
    # from our PresetGateState if the stored values are empty/unset.
    extra: dict = dict(spool.extra or {})
    extra.pop("rfid_tag", None)
    tags = list((tag_map or {}).get(spool.id, []))
    if tags:
        extra["rfid_tag"] = happy_hare_tag_value([tag.uid for tag in tags])
    if gate_meta_map and spool.id in gate_meta_map:
        _device_name, gate_index, printer_hostname, gate_preset = gate_meta_map[spool.id]
        temp_override = (
            _preset_temps(gate_preset, filament)
            if gate_preset is not None
            else _material_default_temps(filament)
        )
        # HH reads: json.loads(extra.get('printer_name', '""')) and int(extra.get('mmu_gate_map', -1))
        # So printer_name must be JSON-encoded string ('"voron"'), mmu_gate_map must be string int ('0')
        # IMPORTANT: printer_name must match the Klipper printer hostname, NOT the device display name.
        # Always derive the compatibility fields from the authoritative hostname.
        # A device display name is only a UI label and must never become an HH
        # printer identifier (e.g. "Voron R2.4 350" does not match "voron").
        # Until HH has bootstrapped its real hostname, expose this spool as
        # unassigned to HH while keeping the canonical PresetGateState intact.
        if printer_hostname:
            extra["printer_name"] = json.dumps(printer_hostname)
            extra["mmu_gate_map"] = json.dumps(gate_index)
        else:
            extra["printer_name"] = json.dumps("")
            extra["mmu_gate_map"] = json.dumps(-1)

    # Sanitize extra values for HH compatibility: bare empty strings are not
    # valid JSON and cause json.loads("") → ValueError in HH mmu_server.py.
    # Ensure printer_name is a JSON-encoded string and mmu_gate_map is a
    # JSON-encoded integer so HH can safely parse them.
    if "printer_name" in extra and extra["printer_name"] == "":
        extra["printer_name"] = json.dumps("")
    if "mmu_gate_map" in extra and extra["mmu_gate_map"] == "":
        extra["mmu_gate_map"] = json.dumps(-1)

    return {
        "id": spool.id,
        "registered": _iso(spool.created_at),
        "first_used": _iso(spool.first_used_at),
        "last_used": _iso(spool.last_used_at),
        "filament": _filament_payload(filament, spool.id, spool.initial_weight_g, temp_override=temp_override),
        "filament_id": spool.filament_id,
        "price": _spool_price(spool, filament),
        "remaining_weight": round(remaining_weight, 3),
        "initial_weight": round(spool.initial_weight_g, 3),
        "spool_weight": filament.empty_spool_weight_g if filament is not None else None,
        "used_weight": round(spool.used_weight_g, 3),
        "remaining_length": _length_from_weight(remaining_weight, density, diameter),
        "used_length": _length_from_weight(spool.used_weight_g, density, diameter) or 0.0,
        "location": location,
        "lot_nr": spool.lot_nr,
        "comment": spool.comment,
        # Spoolman-compatible consumers only have an archived flag. A fully
        # consumed spool is historical inventory too: exposing it as active
        # makes Happy Hare offer a 0 g spool for loading.
        "archived": spool.state in {UserSpoolState.archived, UserSpoolState.empty},
        "extra": extra,
        "tags": [
            {"uid": tag.uid, **({"format": tag.format} if tag.format is not None else {})}
            for tag in tags
        ],
    }


async def _material_parameters(db: AsyncSession, spool: UserSpool) -> tuple[float, float]:
    await load_material_reference(db)
    if spool.filament is not None:
        return _filament_density(spool.filament), _filament_diameter(spool.filament)
    ref = await get_spool_material_context(db, user_id=spool.user_id, spool=spool)
    source = ref.latest_payload or {} if ref is not None else {}
    try:
        density, diameter = float(source["density"]), float(source["diameter"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Imported filament requires density and diameter for length consumption.") from exc
    if not math.isfinite(density) or not math.isfinite(diameter) or min(density, diameter) <= 0:
        raise ValueError("Imported filament density and diameter must be positive finite numbers.")
    return density, diameter


async def _spool_tare(db: AsyncSession, spool: UserSpool) -> float | None:
    if spool.empty_spool_weight_g is not None:
        return spool.empty_spool_weight_g
    if spool.filament is not None:
        return spool.filament.empty_spool_weight_g
    ref = await get_spool_material_context(db, user_id=spool.user_id, spool=spool)
    # Use the same source projection as clients, including a vendor's default
    # tare when the pending material has no override.
    material = (
        await spool_compat_catalog.project_filament(db, user_id=spool.user_id, ref=ref)
        if ref is not None else {}
    )
    value = material.get("spool_weight")
    if value is None:
        return None
    try:
        tare = float(value)
    except (TypeError, ValueError):
        return None
    return tare if math.isfinite(tare) and tare >= 0 else None


async def project_gate_material(db: AsyncSession, spool: UserSpool, ref, gate_meta_map: dict) -> dict:
    """Shared native gate-material projection for HTTP inventory and Edge targets."""
    await load_material_reference(db)
    material = await spool_compat_catalog.project_filament(db, user_id=spool.user_id, ref=ref)
    if spool.id in gate_meta_map:
        gate_preset = gate_meta_map[spool.id][3]
        if gate_preset is not None:
            material["settings_extruder_temp"], material["settings_bed_temp"] = _preset_temps(
                gate_preset, spool.filament
            )
        elif spool.filament is not None:
            material["settings_extruder_temp"], material["settings_bed_temp"] = _material_default_temps(spool.filament)
    return material


async def _project_spool(
    db: AsyncSession,
    spool: UserSpool,
    location_map: dict,
    gate_meta_map: dict | None = None,
    tag_map: dict | None = None,
) -> dict:
    payload = _to_spool_payload(spool, location_map, gate_meta_map, tag_map)
    ref = await get_spool_material_context(db, user_id=spool.user_id, spool=spool)
    if ref is None:
        raise ValueError("Spool material reference is missing; run the compatibility migration.")
    material = await project_gate_material(db, spool, ref, gate_meta_map or {})
    payload["filament"] = material
    payload["filament_id"] = ref.wire_id
    payload["spool_weight"] = await _spool_tare(db, spool)
    try:
        density, diameter = await _material_parameters(db, spool)
    except ValueError:
        payload["remaining_length"] = None
        payload["used_length"] = None
    else:
        payload["remaining_length"] = _length_from_weight(spool.remaining_weight_g, density, diameter)
        payload["used_length"] = _length_from_weight(spool.used_weight_g, density, diameter)
    return payload


def _match_filter(value: str | None, filter_raw: str | None) -> bool:
    if filter_raw is None:
        return True
    normalized = (value or "").strip().lower()
    terms = [term.strip() for term in filter_raw.split(",")]
    for term in terms:
        if term == "":
            if normalized == "":
                return True
            continue
        if term.startswith('"') and term.endswith('"') and len(term) >= 2:
            if normalized == term[1:-1].lower():
                return True
            continue
        if term.lower() in normalized:
            return True
    return False


def _extract_gate_index(location: str | None) -> int | None:
    """Extract gate index from our internal location format."""
    if not location:
        return None
    m = _LOCATION_HH_PATTERN.match(location.strip())
    if m:
        return int(m.group("gate"))
    m = _LOCATION_PATTERN.match(location.strip())
    if m:
        return int(m.group("gate"))
    m = _LOCATION_FALLBACK_PATTERN.match(location.strip())
    if m:
        return int(m.group("gate"))
    return None


def _match_location_filter(location: str | None, filter_raw: str | None) -> bool:
    """Match location with support for T<N> and Gate <N> shorthand filters.

    Moonraker and Happy Hare may filter by tool index (T0, T1) or gate (Gate 0).
    Our location format is "DeviceName @ MMU Gate:N", so plain substring match
    on "T0" would not work. This function handles both shorthand and regular
    substring matching.
    """
    if filter_raw is None:
        return True
    terms = [term.strip() for term in filter_raw.split(",")]
    for term in terms:
        if not term:
            if not (location or "").strip():
                return True
            continue

        # Check T<N> pattern (e.g. "T0" → gate 0)
        m = _LOCATION_FILTER_TOOL.match(term)
        if m:
            gate = _extract_gate_index(location)
            if gate is not None and gate == int(m.group(1)):
                return True
            continue

        # Check "Gate <N>" pattern (e.g. "Gate 0" → gate 0)
        m = _LOCATION_FILTER_GATE.match(term)
        if m:
            gate = _extract_gate_index(location)
            if gate is not None and gate == int(m.group(1)):
                return True
            continue

        # Fallback: standard substring/exact match via _match_filter
        if _match_filter(location, term):
            return True

    return False


def _parse_int_list(raw: str | None) -> set[int] | None:
    if raw is None:
        return None
    values = set()
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            values.add(int(item))
        except ValueError:
            continue
    return values if values else set()


def _sort_key(payload: dict, field_name: str):
    if field_name == "filament.name":
        value = payload["filament"].get("name")
    elif field_name == "filament.vendor.id":
        vendor = payload["filament"].get("vendor")
        value = vendor.get("id") if isinstance(vendor, dict) else None
    else:
        value = payload.get(field_name)
    return (value is None, value)


async def _apply_location_assignment(
    db: AsyncSession,
    user: User,
    spool: UserSpool,
    location: str | None,
    device_from_key: UserPrinterDevice | None = None,
) -> tuple[bool, str | None]:
    # A request carrying the printer's own key is the printer talking, not a
    # person clicking on the site, and the record has to say so.
    source = (
        PresetGateStateSource.hh_snapshot
        if device_from_key is not None
        else PresetGateStateSource.web_manual
    )

    if location is None or location.strip() == "":
        await release_spool_location(db, spool, source=source)
        return True, None

    if (
        spool.remaining_weight_g <= 0
        or spool.state in {UserSpoolState.archived, UserSpoolState.empty}
    ):
        return False, "An archived or empty spool cannot be assigned to an MMU gate."

    location_clean = location.strip()
    match = (
        # HH's canonical format also matches the generic "device:gate"
        # pattern, so it must be checked first or the device becomes
        # "voron @ MMU Gate" instead of "voron".
        _LOCATION_HH_PATTERN.match(location_clean)
        or _LOCATION_PATTERN.match(location_clean)
        or _LOCATION_FALLBACK_PATTERN.match(location_clean)
    )
    if not match:
        return False, "Invalid location format. Expected '<device>:Gate<index>'."

    device_hint = match.group("device").strip()
    gate_index = int(match.group("gate"))
    if gate_index > MAX_GATE_INDEX:
        return False, f"Gate index above {MAX_GATE_INDEX} is not supported."

    device = device_from_key
    if device is None:
        return False, "This endpoint requires the printer's own API key."

    if device_hint and device.printer_hostname != device_hint:
        await claim_printer_hostname(db, device, device_hint)
    device.supports_hh = True
    device.reports_feed = True

    await assign_spool_to_gate(
        db,
        user_id=user.id,
        spool=spool,
        device=device,
        gate_index=gate_index,
        source=source,
    )
    return True, None


def _parse_hh_assignment(extra: dict) -> tuple[str, int]:
    """Validate the wire values before any assignment or balance mutation."""
    raw_printer = extra.get("printer_name")
    raw_gate = extra.get("mmu_gate_map")
    try:
        printer_name = json.loads(raw_printer) if raw_printer else ""
    except (json.JSONDecodeError, TypeError):
        printer_name = raw_printer
    if not isinstance(printer_name, str):
        raise ValueError("printer_name must contain a string.")
    try:
        gate_index = json.loads(raw_gate) if raw_gate is not None else -1
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("mmu_gate_map must contain an integer.") from exc
    if isinstance(gate_index, bool) or not isinstance(gate_index, int):
        raise ValueError("mmu_gate_map must contain an integer.")
    if not -1 <= gate_index <= MAX_GATE_INDEX:
        raise ValueError(f"mmu_gate_map must be between -1 and {MAX_GATE_INDEX}.")
    return printer_name.strip(), gate_index


async def _sync_extra_to_gate_state(
    db: AsyncSession,
    user: User,
    spool: UserSpool,
    device: UserPrinterDevice | None = None,
) -> None:
    """Sync HH extra fields (printer_name, mmu_gate_map) to PresetGateState.

    When Happy Hare PATCHes spool.extra with gate assignment info,
    this ensures our internal PresetGateState records stay in sync.
    """
    printer_name, gate_index = _parse_hh_assignment(spool.extra or {})

    if not printer_name or gate_index < 0:
        await release_spool_location(
            db, spool, source=PresetGateStateSource.hh_snapshot
        )
        return

    if (
        spool.remaining_weight_g <= 0
        or spool.state in {UserSpoolState.archived, UserSpoolState.empty}
    ):
        await lock_spool_row(db, spool.id)
        await clear_spool_gate_assignments(
            db, spool, source=PresetGateStateSource.hh_snapshot
        )
        await db.flush()
        clear_spool_location_projection(spool)
        return

    if device is None:
        raise HTTPException(status_code=400, detail="This endpoint requires the printer's own API key.")

    await _accept_printer_name_hint(db, device, printer_name)
    device.supports_hh = True
    device.reports_feed = True
    await assign_spool_to_gate(
        db,
        user_id=user.id,
        spool=spool,
        device=device,
        gate_index=gate_index,
        source=PresetGateStateSource.hh_snapshot,
    )


async def _get_user_spool(
    db: AsyncSession,
    user_id: int,
    spool_id: int,
    *,
    for_update: bool = False,
    nowait: bool = False,
) -> UserSpool | None:
    """A spool the person works with: any spool of their workshop.

    A spool still sitting in one of their slots stays reachable too, so the
    printer can read it and report what it used after its owner left.
    """
    db.info.pop("spool_compat_projection", None)
    owned = or_(await visible_spool_clause(db, user_id), held_spool_filter(user_id))
    if for_update:
        try:
            locked_id = await db.scalar(
                select(UserSpool.id)
                .where(UserSpool.id == spool_id, owned)
                .with_for_update(nowait=nowait)
            )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "55P03":
                await db.rollback()
                raise HTTPException(status_code=409, detail="Spool is being changed; refresh and retry.") from exc
            raise
        if locked_id is None:
            return None

    query = (
        select(UserSpool)
        .options(
            joinedload(UserSpool.filament).joinedload(Filament.brand),
            joinedload(UserSpool.filament).selectinload(Filament.presets),
        )
        .where(UserSpool.id == spool_id, owned)
    )
    query = query.execution_options(populate_existing=True)
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def _lock_material_target(db: AsyncSession, filament_id: int | None) -> Filament | None:
    if filament_id is None:
        return None
    try:
        return await db.scalar(select(Filament).where(Filament.id == filament_id)
            .with_for_update(nowait=True).execution_options(populate_existing=True))
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            await db.rollback()
            raise HTTPException(status_code=409, detail="Material is being changed; refresh and retry.") from exc
        raise


async def broadcast_change(user_id: int, resource: str, event_type: str, payload: dict) -> None:
    """Announce one changed resource to the account's sockets that follow it."""
    try:
        await spool_ws_manager.broadcast(
            user_id,
            {
                "type": event_type,
                "resource": resource,
                "date": _iso(datetime.now(timezone.utc)),
                # Events carry Spoolman's wire shape: unset fields are absent.
                "payload": drop_none(payload),
            },
            pool=(resource, str(payload.get("id", ""))),
        )
    except Exception:
        # A listener that cannot be reached must never fail the request that changed the data.
        logger.warning("Could not announce a %s change", resource, exc_info=True)


async def _broadcast_spool_event(
    db: AsyncSession, user_id: int, event_type: str, payload: dict
) -> None:
    """Tell every workshop member's listening printers: the spools are common."""
    for member_id in sorted(await workshop_peer_ids(db, user_id)):
        await broadcast_change(member_id, "spool", event_type, payload)


async def announce_spool_changes(
    db: AsyncSession, *, user_id: int, spool_ids: list[int], event_type: str = "updated"
) -> None:
    """Tell the workshop's connected printers about spools changed on the site.

    A change made through this API is announced where it happens. A change
    made on FilamentHub itself reaches the same sockets through here, so a
    printer hears it without polling. It is best effort: nothing is projected
    unless one of the account's printers holds a live socket, and a failure
    never reaches the request that changed the spools.
    """
    if not spool_ids:
        return
    try:
        listening = await db.scalar(
            select(UserPrinterDevice.id)
            .where(
                UserPrinterDevice.user_id.in_(await workshop_peer_ids(db, user_id)),
                UserPrinterDevice.ws_connected_at.is_not(None),
                or_(
                    UserPrinterDevice.ws_disconnected_at.is_(None),
                    UserPrinterDevice.ws_disconnected_at < UserPrinterDevice.ws_connected_at,
                ),
            )
            .limit(1)
        )
        if listening is None:
            return
        if event_type == "deleted":
            for spool_id in spool_ids:
                await _broadcast_spool_event(db, user_id, "deleted", {"id": spool_id})
            return
        location_map, gate_meta_map = await _build_location_map(db, user_id)
        tag_map = await list_spool_tags(db, user_id=user_id, spool_ids=spool_ids)
        payloads = [
            await _project_spool(db, spool, location_map, gate_meta_map, tag_map)
            for spool_id in spool_ids
            if (spool := await _get_user_spool(db, user_id, spool_id)) is not None
        ]
        await db.commit()
        for payload in payloads:
            await _broadcast_spool_event(db, user_id, event_type, payload)
    except Exception:
        await db.rollback()
        logger.warning("Could not announce a spool change", exc_info=True)


@router.get("/sync", response_model=SpoolCompatSyncResponse)
async def sync_spool_compat() -> SpoolCompatSyncResponse:
    """Deprecated endpoint kept for backward compatibility."""
    return SpoolCompatSyncResponse(
        status="deprecated",
        message=(
            "Use spool_compat API: /api/v1/spool_compat/{api_key}/v1/* "
            "(or /api/v1/spool_compat/v1/* with X-API-Key header)."
        ),
    )


@router.get("/v1/health")
async def spool_compat_health() -> dict:
    """Compatibility health endpoint."""
    return {"status": "healthy"}


@router.get("/{api_key}/v1/health")
@router.get("/{api_key}/api/v1/health")
async def spool_compat_health_scoped(api_key: str) -> dict:
    """Compatibility health endpoint (scoped path)."""
    # Intentionally does not validate key to match upstream health semantics.
    _ = api_key
    return {"status": "healthy"}


@router.get("/v1/info")
async def spool_compat_info() -> dict:
    """Compatibility info endpoint."""
    return {
        "version": SPOOLMAN_PARITY_VERSION,
        "debug_mode": settings.DEBUG,
        "automatic_backups": False,
        "data_dir": "filamenthub",
        "logs_dir": "filamenthub",
        "backups_dir": "filamenthub",
        "db_type": "postgres",
        "git_commit": None,
        "build_date": None,
    }


@router.get("/{api_key}/v1/info")
@router.get("/{api_key}/api/v1/info")
async def spool_compat_info_scoped(api_key: str) -> dict:
    """Compatibility info endpoint (scoped path)."""
    _ = api_key
    return await spool_compat_info()


@router.get("/{api_key}")
async def spool_compat_root(api_key: str, request: Request) -> RedirectResponse:
    """Open FilamentHub's spool inventory when a browser hits the configured server URL."""
    _ = api_key
    return RedirectResponse(
        url=_spool_compat_ui_url(request),
        status_code=status.HTTP_302_FOUND,
    )


@router.websocket("/v1/spool")
async def spool_ws(websocket: WebSocket) -> None:
    # Without a device key there is no user to scope events to. Refusing the
    # handshake makes Moonraker report the missing key instead of "connected"
    # while every HTTP request is answered with 401.
    await websocket.accept()
    await websocket.close(code=1008)


@router.websocket("/{api_key}/v1/spool")
@router.websocket("/{api_key}/api/v1/spool")
async def spool_ws_scoped(websocket: WebSocket, api_key: str) -> None:
    await serve_event_socket(websocket, api_key, SPOOL_POOL)


async def serve_event_socket(
    websocket: WebSocket, api_key: str, pool: Pool, *, holds_lease: bool = True
) -> None:
    """Serve one keyed event socket until its client leaves.

    ``holds_lease`` marks the socket as the printer's own live link. A socket
    that only watches, such as a tag scan viewer, does not hold one.
    """
    async with AsyncSessionLocal() as db:
        user, device = await _resolve_user_and_device(db, api_key)
        device_id = device.id if device is not None else None
        if user is not None and device is not None and holds_lease:
            # Fresh session: the only dirty objects are the device's contact
            # touch and the socket transition - persist them, unlike HTTP paths
            # this session has no get_db commit behind it.
            device.ws_connected_at = datetime.now(timezone.utc)
            await db.commit()
            await publish_committed_contacts(db)

    if user is None or device_id is None:
        await websocket.accept()
        await websocket.close(code=1008)
        return

    user_id = user.id
    await websocket.accept()
    spool_ws_manager.connect(user_id, websocket, pool)
    lease = (
        NativeLease(device_id, touch=lambda: _touch_native_contact(device_id))
        if holds_lease else None
    )
    if lease is not None:
        await lease.start()
    try:
        while True:
            # Any text is a liveness probe, answered the way Spoolman answers it.
            if await websocket.receive_text():
                await websocket.send_json({"status": "healthy"})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        spool_ws_manager.disconnect(user_id, websocket)
        if lease is not None:
            await lease.stop()
            await _record_ws_closed(device_id)


async def _touch_native_contact(device_id: int) -> None:
    async with AsyncSessionLocal() as db:
        device = await db.get(UserPrinterDevice, device_id)
        if device is None:
            return
        touch_device_last_seen(device)
        device.native_last_seen_at = device.last_seen_at
        await db.execute(
            update(PhysicalPrinterConnector)
            .where(
                PhysicalPrinterConnector.physical_printer_id == device_id,
                PhysicalPrinterConnector.transport.in_(NATIVE_MIRROR_TRANSPORTS),
            )
            .values(last_seen_at=device.last_seen_at)
        )
        await db.commit()
        await publish_committed_contacts(db)


async def _record_ws_closed(device_id: int) -> None:
    # Another socket of the same device may still be open (reconnect overlap);
    # the lease set, not this transition, decides whether the link is live.
    try:
        async with AsyncSessionLocal() as db:
            device = await db.get(UserPrinterDevice, device_id)
            if device is not None:
                device.ws_disconnected_at = datetime.now(timezone.utc)
                await db.commit()
                await publish_committed_contacts(db)
    except Exception:
        logger.warning("Could not record native websocket close", exc_info=True)


@router.get("/v1/spool")
@router.get("/api/v1/spool")
async def list_spools_with_header_key(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    x_api_key: Annotated[str | None, Query(alias="api_key")] = None,
    header_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    printer_name: Annotated[
        str | None,
        Header(alias="X-Printer-Name", max_length=200),
    ] = None,
    allow_archived: bool = False,
    location: str | None = None,
    lot_nr: str | None = None,
    filament_name: Annotated[str | None, Query(alias="filament.name")] = None,
    filament_material: Annotated[str | None, Query(alias="filament.material")] = None,
    filament_vendor_name: Annotated[str | None, Query(alias="filament.vendor.name")] = None,
    filament_material_old: Annotated[str | None, Query(alias="filament_material")] = None,
    vendor_name_old: Annotated[str | None, Query(alias="vendor_name")] = None,
    filament_vendor_id: Annotated[str | None, Query(alias="filament.vendor.id")] = None,
    filament_id: Annotated[str | None, Query(alias="filament.id")] = None,
    tag: str | None = None,
    sort: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    api_key = x_api_key or header_api_key
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None or _device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key.")
    await _accept_printer_name_hint(db, _device, printer_name)

    return await _list_spools_impl(
        db=db,
        user=user,
        allow_archived=allow_archived,
        location=location,
        lot_nr=lot_nr,
        filament_name=filament_name,
        filament_material=filament_material if filament_material is not None else filament_material_old,
        filament_vendor_name=filament_vendor_name if filament_vendor_name is not None else vendor_name_old,
        filament_vendor_id=filament_vendor_id,
        filament_id=filament_id,
        tag=tag,
        sort=sort,
        limit=limit,
        offset=offset,
        device=_device,
    )


@router.get("/{api_key}/v1/spool")
@router.get("/{api_key}/api/v1/spool")
async def list_spools(
    api_key: str,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    printer_name: Annotated[
        str | None,
        Header(alias="X-Printer-Name", max_length=200),
    ] = None,
    allow_archived: bool = False,
    location: str | None = None,
    lot_nr: str | None = None,
    filament_name: Annotated[str | None, Query(alias="filament.name")] = None,
    filament_material: Annotated[str | None, Query(alias="filament.material")] = None,
    filament_vendor_name: Annotated[str | None, Query(alias="filament.vendor.name")] = None,
    filament_material_old: Annotated[str | None, Query(alias="filament_material")] = None,
    vendor_name_old: Annotated[str | None, Query(alias="vendor_name")] = None,
    filament_vendor_id: Annotated[str | None, Query(alias="filament.vendor.id")] = None,
    filament_id: Annotated[str | None, Query(alias="filament.id")] = None,
    tag: str | None = None,
    sort: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None or _device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")
    await _accept_printer_name_hint(db, _device, printer_name)

    return await _list_spools_impl(
        db=db,
        user=user,
        allow_archived=allow_archived,
        location=location,
        lot_nr=lot_nr,
        filament_name=filament_name,
        filament_material=filament_material if filament_material is not None else filament_material_old,
        filament_vendor_name=filament_vendor_name if filament_vendor_name is not None else vendor_name_old,
        filament_vendor_id=filament_vendor_id,
        filament_id=filament_id,
        tag=tag,
        sort=sort,
        limit=limit,
        offset=offset,
        device=_device,
    )


async def _list_spools_impl(
    db: AsyncSession,
    user: User,
    allow_archived: bool,
    location: str | None,
    lot_nr: str | None,
    filament_name: str | None,
    filament_material: str | None,
    filament_vendor_name: str | None,
    filament_vendor_id: str | None,
    filament_id: str | None,
    tag: str | None,
    sort: str | None,
    limit: int | None,
    offset: int,
    device: UserPrinterDevice | None = None,
) -> JSONResponse:
    from app.services.spool_compat_query_service import filtered_inventory

    location_map, gate_meta_map = await _build_location_map(db, user.id)
    tag_spool_id = None
    if tag is not None:
        try:
            binding = await find_spool_tag(db, user_id=user.id, uid=tag)
        except ValueError as exc:
            return _err(status.HTTP_400_BAD_REQUEST, str(exc))
        tag_spool_id = binding.spool_id if binding is not None else -1
    try:
        spools, total_count = await filtered_inventory(
            db, user_id=user.id, allow_archived=allow_archived,
            filters={
                "lot_nr": lot_nr, "filament.name": filament_name,
                "filament.material": filament_material,
                "filament.vendor.name": filament_vendor_name,
            },
            id_filters={
                "filament.id": _parse_int_list(filament_id),
                "filament.vendor.id": _parse_int_list(filament_vendor_id),
            },
            location_spool_ids=(
                [sid for sid, value in location_map.items() if _match_location_filter(value, location)]
                if location is not None else None
            ),
            location_include_unassigned=_match_location_filter(None, location),
            assigned_spool_ids=list(location_map),
            tag_spool_id=tag_spool_id, sort=sort, limit=limit, offset=offset,
        )
    except ValueError as exc:
        return _err(status.HTTP_400_BAD_REQUEST, str(exc))
    tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[spool.id for spool in spools])
    from .spool_compat_catalog import prepare_projection

    await prepare_projection(
        db, user_id=user.id,
        refs=[spool.compat_filament_ref for spool in spools if spool.compat_filament_ref is not None],
    )
    payloads = [
        await _project_spool(db, spool, location_map, gate_meta_map, tag_map)
        for spool in spools
    ]
    if device is not None:
        device.reports_feed = True
    await db.commit()
    return SpoolmanJSONResponse(content=payloads, headers={"x-total-count": str(total_count)})


async def _get_spool_impl(
    db: AsyncSession,
    user: User,
    spool_id: int,
) -> JSONResponse:
    spool = await _get_user_spool(db, user.id, spool_id)
    if spool is None:
        return _err(status.HTTP_404_NOT_FOUND, f"No spool with ID {spool_id} found.")

    location_map, gate_meta_map = await _build_location_map(db, user.id)
    tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[spool.id])
    payload = await _project_spool(db, spool, location_map, gate_meta_map, tag_map)
    await db.commit()
    return SpoolmanJSONResponse(content=payload)


@router.get("/v1/spool/{spool_id}")
@router.get("/api/v1/spool/{spool_id}")
async def get_spool_with_header_key(
    spool_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    x_api_key: Annotated[str | None, Query(alias="api_key")] = None,
    header_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> JSONResponse:
    api_key = x_api_key or header_api_key
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key.")
    return await _get_spool_impl(db, user, spool_id)


@router.get("/{api_key}/v1/spool/{spool_id}")
@router.get("/{api_key}/api/v1/spool/{spool_id}")
async def get_spool(
    api_key: str,
    spool_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")
    return await _get_spool_impl(db, user, spool_id)


async def _link_tag_impl(
    db: AsyncSession,
    *,
    user: User,
    spool_id: int,
    body: SpoolTagBody,
) -> JSONResponse:
    try:
        tag = await link_spool_tag(
            db,
            user_id=user.id,
            spool_id=spool_id,
            uid=body.uid,
            technology="unknown",
            tag_format=body.format,
            source="spoolman_tag_api",
        )
    except SpoolTagConflict as exc:
        await db.rollback()
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"message": str(exc), "spool_id": exc.spool_id},
        )
    if tag is None:
        await db.rollback()
        return _err(status.HTTP_404_NOT_FOUND, f"No spool with ID {spool_id} found.")
    await db.commit()
    updated = await _get_user_spool(db, user.id, spool_id)
    if updated is None:
        return _err(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to update spool.")
    location_map, gate_meta_map = await _build_location_map(db, user.id)
    tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[spool_id])
    payload = await _project_spool(db, updated, location_map, gate_meta_map, tag_map)
    await db.commit()
    await _broadcast_spool_event(db, user.id, "updated", payload)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={"uid": tag.uid, **({"format": tag.format} if tag.format else {})},
    )


@router.post("/v1/spool/{spool_id}/tag")
@router.post("/api/v1/spool/{spool_id}/tag")
async def link_tag_with_header_key(
    spool_id: int,
    body: SpoolTagBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    x_api_key: Annotated[str | None, Query(alias="api_key")] = None,
    header_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, x_api_key or header_api_key)
    if user is None or _device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key.")
    return await _link_tag_impl(db, user=user, spool_id=spool_id, body=body)


@router.post("/{api_key}/v1/spool/{spool_id}/tag")
@router.post("/{api_key}/api/v1/spool/{spool_id}/tag")
async def link_tag(
    api_key: str,
    spool_id: int,
    body: SpoolTagBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None or _device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")
    return await _link_tag_impl(db, user=user, spool_id=spool_id, body=body)


async def _unlink_tag_impl(
    db: AsyncSession,
    *,
    user: User,
    spool_id: int,
    uid: str,
) -> Response:
    try:
        removed = await unlink_spool_tag(
            db,
            user_id=user.id,
            spool_id=spool_id,
            uid=uid,
        )
    except ValueError as exc:
        return _err(status.HTTP_400_BAD_REQUEST, str(exc))
    if not removed:
        await db.rollback()
        return _err(status.HTTP_404_NOT_FOUND, f"Spool {spool_id} has no tag with UID {uid}.")
    await db.commit()
    updated = await _get_user_spool(db, user.id, spool_id)
    if updated is not None:
        location_map, gate_meta_map = await _build_location_map(db, user.id)
        tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[spool_id])
        payload = await _project_spool(db, updated, location_map, gate_meta_map, tag_map)
        await db.commit()
        await _broadcast_spool_event(db, user.id, "updated", payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/v1/spool/{spool_id}/tag/{uid}")
@router.delete("/api/v1/spool/{spool_id}/tag/{uid}")
async def unlink_tag_with_header_key(
    spool_id: int,
    uid: str,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    x_api_key: Annotated[str | None, Query(alias="api_key")] = None,
    header_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> Response:
    user, _device = await _resolve_user_and_device(db, x_api_key or header_api_key)
    if user is None or _device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key.")
    return await _unlink_tag_impl(db, user=user, spool_id=spool_id, uid=uid)


@router.delete("/{api_key}/v1/spool/{spool_id}/tag/{uid}")
@router.delete("/{api_key}/api/v1/spool/{spool_id}/tag/{uid}")
async def unlink_tag(
    api_key: str,
    spool_id: int,
    uid: str,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None or _device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")
    return await _unlink_tag_impl(db, user=user, spool_id=spool_id, uid=uid)


async def _scan_tag_impl(
    db: AsyncSession,
    *,
    user: User,
    device: UserPrinterDevice,
    body: TagScanBody,
) -> JSONResponse:
    try:
        # Echoed back in its stored shape, so an agent can see what its tag resolves under.
        uid = normalize_tag_uid(body.uid)
    except ValueError as exc:
        return _err(status.HTTP_400_BAD_REQUEST, str(exc))
    binding = await find_spool_tag(db, user_id=user.id, uid=uid)
    decoded = spool_compat_tags.decode_scan(body.format, body.payload_b64, uid)
    created = False
    if binding is None and body.create and decoded is not None:
        created = await spool_compat_tags.create_spool_from_tag(
            db, user_id=user.id, decoded=decoded, uid=uid, tag_format=body.format
        )
        # Whether this scan created the spool or lost a race to another one, the tag is linked now.
        binding = await find_spool_tag(db, user_id=user.id, uid=uid)
    spool_payload = None
    if binding is not None:
        spool = await _get_user_spool(db, user.id, binding.spool_id)
        if spool is not None:
            location_map, gate_meta_map = await _build_location_map(db, user.id)
            tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[spool.id])
            spool_payload = await _project_spool(db, spool, location_map, gate_meta_map, tag_map)
            await db.commit()
    reader_id = body.reader_id or f"device-{device.id}"
    matched_spool_id = binding.spool_id if binding is not None else None
    result = {
        "uid": uid,
        "reader_id": reader_id,
        **({"name": body.name} if body.name else {}),
        **({"format": body.format} if body.format else {}),
        **({"payload_b64": body.payload_b64} if body.payload_b64 else {}),
        # "No match" is the answer to the device's question, so both keys are
        # always present. FilamentHub links tags to spools only.
        "matched_spool_id": matched_spool_id,
        "matched_filament_id": None,
        **({"spool": spool_payload} if spool_payload is not None else {}),
        **({"decoded": decoded.as_response()} if decoded is not None else {}),
        "created": created,
    }
    if created and spool_payload is not None:
        await _broadcast_spool_event(db, user.id, "added", spool_payload)
    await remember_reader(user.id, reader_id, body.name, uid)
    match = ("spool", matched_spool_id) if matched_spool_id is not None else None
    if await claim_broadcast(user.id, uid, reader_id, match):
        try:
            await spool_ws_manager.broadcast(
                user.id,
                {
                    "type": "scanned",
                    "resource": "tag_scan",
                    "date": _iso(datetime.now(timezone.utc)),
                    "payload": result,
                },
                pool=(TAG_SCAN_POOL, reader_id),
            )
        except Exception:
            logger.warning("Could not announce a tag scan", exc_info=True)
    return JSONResponse(content=result)


@router.post("/v1/tag/scan")
@router.post("/api/v1/tag/scan")
async def scan_tag_with_header_key(
    body: TagScanBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    x_api_key: Annotated[str | None, Query(alias="api_key")] = None,
    header_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> JSONResponse:
    user, device = await _resolve_user_and_device(db, x_api_key or header_api_key)
    if user is None or device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key.")
    return await _scan_tag_impl(db, user=user, device=device, body=body)


@router.post("/{api_key}/v1/tag/scan")
@router.post("/{api_key}/api/v1/tag/scan")
async def scan_tag(
    api_key: str,
    body: TagScanBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> JSONResponse:
    user, device = await _resolve_user_and_device(db, api_key)
    if user is None or device is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")
    return await _scan_tag_impl(db, user=user, device=device, body=body)


@router.post("/{api_key}/v1/spool")
@router.post("/{api_key}/api/v1/spool")
async def create_spool(
    api_key: str,
    body: SpoolCreateBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")

    if body.remaining_weight is not None and body.used_weight is not None:
        return _err(status.HTTP_400_BAD_REQUEST, "Only specify either remaining_weight or used_weight.")
    if body.extra is not None:
        try:
            await validate_declared_extra(db, user_id=user.id, kind="spool", extra=body.extra)
        except CompatExtraValidationError as exc:
            return _err(status.HTTP_400_BAD_REQUEST, str(exc))
    try:
        tag_uids = (
            parse_happy_hare_tag_list(body.extra.get("rfid_tag"))
            if body.extra is not None and "rfid_tag" in body.extra
            else []
        )
    except ValueError as exc:
        return _err(status.HTTP_400_BAD_REQUEST, str(exc))
    stored_extra = dict(body.extra or {})
    stored_extra.pop("rfid_tag", None)
    stored_extra = {key: value for key, value in stored_extra.items() if value is not None}
    assignment_changed = bool({"printer_name", "mmu_gate_map"} & stored_extra.keys())
    if assignment_changed:
        try:
            _parse_hh_assignment(stored_extra)
        except ValueError as exc:
            return _err(status.HTTP_400_BAD_REQUEST, str(exc))

    ref = await get_ref(
        db, user_id=user.id, kind="filament", wire_id=body.filament_id, for_update=True
    )
    if ref is None:
        return _err(status.HTTP_404_NOT_FOUND, f"No filament with ID {body.filament_id} found.")
    filament = await _lock_material_target(db, ref.filament_id)
    draft_id = await db.scalar(select(Preset.id).where(
        Preset.user_id == user.id,
        Preset.external_id == f"spoolman:filament:{ref.id}",
        Preset.active.is_(False),
    ))
    if draft_id is not None:
        stored_extra["import_draft_id"] = str(draft_id)
    source_weight = filament.spool_weight if filament is not None else (ref.latest_payload or {}).get("weight")
    initial_weight = body.initial_weight if body.initial_weight is not None else (source_weight or 1000.0)
    if body.used_weight is not None:
        used_weight = body.used_weight
    elif body.remaining_weight is not None:
        used_weight = max(initial_weight - body.remaining_weight, 0.0)
    else:
        used_weight = 0.0

    if body.used_weight is not None and body.used_weight >= initial_weight:
        return _err(status.HTTP_400_BAD_REQUEST, "A new spool must have remaining filament.")
    if body.remaining_weight is not None and (
        body.remaining_weight <= 0 or body.remaining_weight > initial_weight
    ):
        return _err(
            status.HTTP_400_BAD_REQUEST,
            "Remaining weight must be greater than zero and not exceed initial weight.",
        )

    spool = UserSpool(
        user_id=user.id,
        filament_id=ref.filament_id,
        compat_filament_ref_id=ref.id,
        price=body.price,
        empty_spool_weight_g=body.spool_weight,
        first_used_at=body.first_used,
        last_used_at=body.last_used,
        initial_weight_g=float(initial_weight),
        used_weight_g=float(min(max(used_weight, 0.0), initial_weight)),
        state=UserSpoolState.archived if body.archived else UserSpoolState.shelf,
        source="spool_compat",
        lot_nr=body.lot_nr,
        comment=body.comment,
        extra=stored_extra,
    )
    db.add(spool)
    await db.flush()
    if spool.used_weight_g > 0:
        await record_spool_usage(
            db,
            spool=spool,
            event_type=PresetUsageEventType.reconcile_adjust,
            delta_weight_g=spool.used_weight_g,
            meta={
                "reason": "opening_balance",
                "balance_observed_at": datetime.now(timezone.utc).isoformat(),
                "measured_remaining_g": spool.remaining_weight_g,
            },
        )
    try:
        await replace_spool_tags(
            db,
            user_id=user.id,
            spool_id=spool.id,
            uids=tag_uids,
            technology="unknown",
            source="happy_hare_extra",
        )
    except SpoolTagConflict as exc:
        await db.rollback()
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"message": str(exc), "spool_id": exc.spool_id},
        )

    ok, err = await _apply_location_assignment(db, user, spool, body.location, device_from_key=_device)
    if not ok:
        await db.rollback()
        return _err(status.HTTP_400_BAD_REQUEST, err or "Failed to assign spool location.")
    if assignment_changed and "location" not in body.model_fields_set:
        await _sync_extra_to_gate_state(db, user, spool, device=_device)

    await db.commit()
    created = await _get_user_spool(db, user.id, spool.id)
    if created is None:
        return _err(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to create spool.")
    location_map, gate_meta_map = await _build_location_map(db, user.id)
    tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[created.id])
    payload = await _project_spool(db, created, location_map, gate_meta_map, tag_map)
    await db.commit()
    await _broadcast_spool_event(db, user.id, "added", payload)
    return SpoolmanJSONResponse(content=payload)


@router.patch("/{api_key}/v1/spool/{spool_id}")
@router.patch("/{api_key}/api/v1/spool/{spool_id}")
async def patch_spool(
    api_key: str,
    spool_id: int,
    body: SpoolPatchBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")

    target_ref = None
    if body.extra is not None:
        try:
            await validate_declared_extra(db, user_id=user.id, kind="spool", extra=body.extra)
        except CompatExtraValidationError as exc:
            return _err(status.HTTP_400_BAD_REQUEST, str(exc))
    if body.filament_id is not None:
        # Resolution locks the import before its spools; attachment uses the
        # same order so newly attached spools cannot miss a concurrent resolve.
        target_ref = await get_ref(
            db, user_id=user.id, kind="filament",
            wire_id=body.filament_id, for_update=True,
        )
        if target_ref is None:
            return _err(status.HTTP_404_NOT_FOUND, f"No filament with ID {body.filament_id} found.")
        await _lock_material_target(db, target_ref.filament_id)
    spool = await _get_user_spool(
        db, user.id, spool_id, for_update=True, nowait=target_ref is not None
    )
    if spool is None:
        return _err(status.HTTP_404_NOT_FOUND, f"No spool with ID {spool_id} found.")
    if target_ref is not None and target_ref.user_id not in (None, spool.user_id):
        # The material is private to this account; the spool's owner cannot see it.
        return _err(status.HTTP_404_NOT_FOUND, f"No filament with ID {body.filament_id} found.")

    if body.remaining_weight is not None and body.used_weight is not None:
        return _err(status.HTTP_400_BAD_REQUEST, "Only specify either remaining_weight or used_weight.")

    fields_set = body.model_fields_set
    assignment_changed = bool(
        body.extra is not None and {"printer_name", "mmu_gate_map"} & body.extra.keys()
    )
    assignment_extra = None
    if assignment_changed:
        assignment_extra = dict(spool.extra or {})
        _, existing_gates = await _build_location_map(db, user.id)
        if spool.id in existing_gates:
            _, current_gate, current_hostname, _ = existing_gates[spool.id]
            assignment_extra.update(
                printer_name=json.dumps(current_hostname or ""),
                mmu_gate_map=json.dumps(current_gate if current_hostname else -1),
            )
        assignment_extra.update(body.extra)
        try:
            _parse_hh_assignment(assignment_extra)
        except ValueError as exc:
            return _err(status.HTTP_400_BAD_REQUEST, str(exc))
    requested_tag_uids: list[str] | None = None
    if "extra" in fields_set and body.extra is not None and "rfid_tag" in body.extra:
        try:
            requested_tag_uids = parse_happy_hare_tag_list(body.extra["rfid_tag"])
        except ValueError as exc:
            return _err(status.HTTP_400_BAD_REQUEST, str(exc))

    if body.filament_id is not None:
        spool = await set_spool_filament_with_qr_guard(
            db,
            spool=spool,
            filament_id=target_ref.filament_id,
            compat_filament_ref_id=target_ref.id,
        )

    before_used = spool.used_weight_g
    # Only a stated used/remaining amount is a balance observation; changing the
    # label weight is not, and must not hide a delayed report from the ledger.
    asserts_balance = body.used_weight is not None or body.remaining_weight is not None
    if body.initial_weight is not None:
        spool.initial_weight_g = float(body.initial_weight)
        spool.used_weight_g = float(min(spool.used_weight_g, spool.initial_weight_g))
    if body.used_weight is not None:
        spool.used_weight_g = float(min(max(body.used_weight, 0.0), spool.initial_weight_g))
    if body.remaining_weight is not None:
        computed_used = max(spool.initial_weight_g - body.remaining_weight, 0.0)
        spool.used_weight_g = float(min(max(computed_used, 0.0), spool.initial_weight_g))
    if (
        spool.used_weight_g != before_used
        or asserts_balance
        or body.initial_weight is not None
    ):
        await record_spool_usage(
            db,
            spool=spool,
            event_type=PresetUsageEventType.manual_adjust,
            delta_weight_g=spool.used_weight_g - before_used,
            device_id=_device.id if _device is not None else None,
            meta=(
                {"balance_observed_at": datetime.now(timezone.utc).isoformat()}
                if asserts_balance
                else {"reason": "spool_edit"}
            ),
        )
    if "lot_nr" in fields_set:
        spool.lot_nr = body.lot_nr
    if "comment" in fields_set:
        spool.comment = body.comment
    for field, attr in (
        ("price", "price"), ("spool_weight", "empty_spool_weight_g"),
        ("first_used", "first_used_at"), ("last_used", "last_used_at"),
    ):
        if field in fields_set:
            setattr(spool, attr, getattr(body, field))
    if body.archived is not None:
        spool.state = UserSpoolState.archived if body.archived else UserSpoolState.active
    elif (
        spool.state == UserSpoolState.empty
        and asserts_balance
        and spool.used_weight_g < spool.initial_weight_g
    ):
        # A stated remaining amount on an empty spool says it is not empty.
        spool.state = UserSpoolState.shelf
    if spool.used_weight_g >= spool.initial_weight_g:
        spool.state = UserSpoolState.empty

    if "location" in fields_set:
        ok, err = await _apply_location_assignment(db, user, spool, body.location, device_from_key=_device)
        if not ok:
            await db.rollback()
            return _err(status.HTTP_400_BAD_REQUEST, err or "Failed to assign spool location.")

    await refresh_stock_alerts(db, spool)

    if body.extra is not None:
        merged_extra = assignment_extra if assignment_extra is not None else dict(spool.extra or {})
        for key, value in body.extra.items():
            if value is None:
                merged_extra.pop(key, None)
            else:
                merged_extra[key] = value
        merged_extra.pop("rfid_tag", None)
        spool.extra = merged_extra

    if requested_tag_uids is not None:
        try:
            await replace_spool_tags(
                db,
                user_id=user.id,
                spool_id=spool.id,
                uids=requested_tag_uids,
                technology="unknown",
                source="happy_hare_extra",
            )
        except SpoolTagConflict as exc:
            await db.rollback()
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={"message": str(exc), "spool_id": exc.spool_id},
            )

    # Sync HH extra fields (printer_name, mmu_gate_map) to PresetGateState
    # so gate assignments from Happy Hare are reflected in our internal model.
    if assignment_changed and "location" not in fields_set:
        await _sync_extra_to_gate_state(db, user, spool, device=_device)

    if spool.state in {UserSpoolState.archived, UserSpoolState.empty}:
        await clear_spool_gate_assignments(
            db, spool, source=PresetGateStateSource.provider_report
        )
        clear_spool_location_projection(spool)
    elif body.archived is False and "location" not in fields_set and "extra" not in fields_set:
        await shelf_spool_if_unassigned(db, spool)

    await db.commit()
    updated = await _get_user_spool(db, user.id, spool.id)
    if updated is None:
        return _err(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to update spool.")
    location_map, gate_meta_map = await _build_location_map(db, user.id)
    tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[updated.id])
    payload = await _project_spool(db, updated, location_map, gate_meta_map, tag_map)
    await db.commit()
    await _broadcast_spool_event(db, user.id, "updated", payload)
    return SpoolmanJSONResponse(content=payload)


async def _use_spool_impl(
    api_key: str,
    spool_id: int,
    body: SpoolUseBody,
    db: AsyncSession,
    idempotency_key: str | None,
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")

    spool = await _get_user_spool(db, user.id, spool_id, for_update=True)
    if spool is None:
        return _err(status.HTTP_404_NOT_FOUND, f"No spool with ID {spool_id} found.")

    if _device is not None:
        # Reporting what was actually extruded is the printer speaking, whichever
        # host does it, and it is the whole point of handing out the key.
        _device.reports_feed = True

    if body.use_weight is not None and body.use_length is not None:
        return _err(status.HTTP_400_BAD_REQUEST, "Only specify either use_weight or use_length.")
    if body.use_weight is None and body.use_length is None:
        return _err(status.HTTP_400_BAD_REQUEST, "Either use_weight or use_length must be specified.")

    conversion_meta = {}
    if body.use_length is not None:
        try:
            density, diameter = await _material_parameters(db, spool)
        except ValueError as exc:
            return _err(status.HTTP_400_BAD_REQUEST, str(exc))
        delta_weight = weight_from_length(body.use_length, density, diameter)
        conversion_meta = {
            "density_g_cm3": density, "diameter_mm": diameter,
            "compat_filament_ref_id": spool.compat_filament_ref_id,
        }
    else:
        delta_weight = body.use_weight or 0.0

    normalized_idempotency_key = (
        idempotency_key.strip() if idempotency_key is not None else None
    )
    if idempotency_key is not None and not normalized_idempotency_key:
        return _err(status.HTTP_400_BAD_REQUEST, "Idempotency-Key must not be empty.")

    provider = None
    if _device is not None and normalized_idempotency_key is None:
        provider = await db.scalar(
            select(MaterialSystem.provider)
            .where(
                MaterialSystem.physical_printer_id == _device.id,
                MaterialSystem.active.is_(True),
            )
            .order_by(MaterialSystem.id)
        )

    replay, conflict, replay_reason = await find_printer_report_replay(
        db,
        spool_id=spool.id,
        device_id=_device.id if _device is not None else None,
        provider=provider,
        reported_weight_g=delta_weight,
        idempotency_key=normalized_idempotency_key,
    )
    if replay is not None and conflict:
        return _err(
            status.HTTP_409_CONFLICT,
            "Idempotency-Key was already used with a different usage amount.",
        )
    if replay is not None:
        mark_printer_report_replay(
            replay,
            reason=replay_reason or "unknown",
        )
        await db.commit()
        updated = await _get_user_spool(db, user.id, spool.id)
        if updated is None:
            return _err(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to use spool.")
        location_map, gate_meta_map = await _build_location_map(db, user.id)
        tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[updated.id])
        payload = await _project_spool(db, updated, location_map, gate_meta_map, tag_map)
        await db.commit()
        return JSONResponse(
            content=payload,
            headers={"X-FilamentHub-Deduplicated": "true"},
        )

    now = datetime.now(timezone.utc)
    before_used = spool.used_weight_g
    available_weight = max(0.0, spool.initial_weight_g - before_used)
    applied_weight = min(delta_weight, available_weight)
    spool.used_weight_g = before_used + applied_weight
    preset_id = (
        await resolve_assigned_preset_id(
            db,
            user_id=user.id,
            spool_id=spool.id,
            physical_printer_id=_device.id,
        )
        if _device is not None
        else None
    )
    aggregate_spoolman_deltas = (
        _device is not None
        and normalized_idempotency_key is None
        and provider in {"happy_hare", "moonraker"}
    )
    checkpoint = None
    if aggregate_spoolman_deltas:
        checkpoint = await find_spoolman_usage_checkpoint(
            db,
            spool_id=spool.id,
            device_id=_device.id,
            preset_id=preset_id,
        )
    if checkpoint is not None:
        # A weighing after the checkpoint opened already includes its grams;
        # merging into it would make reverting it undo the measurement.
        balance_boundary = await latest_spool_balance_observation(db, spool.id)
        created_at = checkpoint.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        if balance_boundary is not None and balance_boundary >= created_at:
            checkpoint = None
    if checkpoint is not None:
        if conversion_meta and any(
            (checkpoint.meta or {}).get(key) != value for key, value in conversion_meta.items()
        ):
            checkpoint = None
    if checkpoint is not None:
        append_spoolman_usage_checkpoint(
            checkpoint,
            spool=spool,
            applied_weight_g=applied_weight,
            reported_weight_g=delta_weight,
            used_length_mm=body.use_length,
            reported_at=now,
        )
        # Most of a print arrives as these small portions, so this is where a
        # spool usually falls below its owner's threshold.
        await refresh_stock_alerts(db, spool)
    else:
        usage_meta = {
            **conversion_meta,
            "consumption_source": (
                "extruder_counter" if body.use_length is not None else "reported_weight"
            ),
            **({"used_length_mm": body.use_length} if body.use_length is not None else {}),
            **({"adapter": provider} if provider is not None else {}),
        }
        if aggregate_spoolman_deltas:
            usage_meta.update(
                spoolman_usage_checkpoint_meta(
                    reported_at=now, reported_weight_g=delta_weight
                )
            )
        await record_spool_usage(
            db,
            spool=spool,
            event_type=PresetUsageEventType.printer_report,
            delta_weight_g=applied_weight,
            device_id=_device.id if _device is not None else None,
            preset_id=preset_id,
            job_ref=(
                octoprint_job_ref(normalized_idempotency_key)
                if normalized_idempotency_key is not None
                else None
            ),
            meta=usage_meta,
            reported_weight_g=delta_weight,
        )
    if spool.first_used_at is None:
        spool.first_used_at = now
    spool.last_used_at = now
    if applied_weight > 0 and spool.used_weight_g >= spool.initial_weight_g:
        # The printer's figure is an estimate: the spool keeps its slot, later
        # reports stay in its history, and the owner is asked to weigh it.
        await announce_spool_out_by_estimate(db, spool)

    await db.commit()
    updated = await _get_user_spool(db, user.id, spool.id)
    if updated is None:
        return _err(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to use spool.")
    location_map, gate_meta_map = await _build_location_map(db, user.id)
    tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[updated.id])
    payload = await _project_spool(db, updated, location_map, gate_meta_map, tag_map)
    await db.commit()
    if checkpoint is None:
        await _broadcast_spool_event(db, user.id, "updated", payload)
    return SpoolmanJSONResponse(
        content=payload,
        headers=(
            {"X-FilamentHub-Coalesced": "true"}
            if checkpoint is not None
            else None
        ),
    )


@router.put("/v1/spool/{spool_id}/use")
@router.put("/api/v1/spool/{spool_id}/use")
async def use_spool_with_header_key(
    spool_id: int,
    body: SpoolUseBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    x_api_key: Annotated[str | None, Query(alias="api_key")] = None,
    header_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", max_length=128),
    ] = None,
) -> JSONResponse:
    """Commit OctoPrint usage without putting its device secret in the URL."""
    api_key = x_api_key or header_api_key
    if api_key is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key.")
    return await _use_spool_impl(
        api_key=api_key,
        spool_id=spool_id,
        body=body,
        db=db,
        idempotency_key=idempotency_key,
    )


@router.put("/{api_key}/v1/spool/{spool_id}/use")
@router.put("/{api_key}/api/v1/spool/{spool_id}/use")
async def use_spool(
    api_key: str,
    spool_id: int,
    body: SpoolUseBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", max_length=128),
    ] = None,
) -> JSONResponse:
    """Compatibility path for clients which cannot send an API-key header."""
    return await _use_spool_impl(
        api_key=api_key,
        spool_id=spool_id,
        body=body,
        db=db,
        idempotency_key=idempotency_key,
    )


@router.put("/{api_key}/v1/spool/{spool_id}/measure")
@router.put("/{api_key}/api/v1/spool/{spool_id}/measure")
async def measure_spool(
    api_key: str,
    spool_id: int,
    body: SpoolMeasureBody,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")

    spool = await _get_user_spool(db, user.id, spool_id, for_update=True)
    if spool is None:
        return _err(status.HTTP_404_NOT_FOUND, f"No spool with ID {spool_id} found.")

    tare = await _spool_tare(db, spool)
    if tare is None:
        return _err(status.HTTP_400_BAD_REQUEST, "Spool tare is unknown. Set an individual spool weight first.")
    remaining_weight = max(body.weight - tare, 0.0)
    if remaining_weight > spool.initial_weight_g:
        return _err(status.HTTP_400_BAD_REQUEST, "Measured net weight exceeds the initial filament weight.")
    before_used = spool.used_weight_g
    spool.used_weight_g = float(min(spool.initial_weight_g, max(spool.initial_weight_g - remaining_weight, 0.0)))
    await record_spool_usage(
        db,
        spool=spool,
        event_type=PresetUsageEventType.reconcile_adjust,
        delta_weight_g=spool.used_weight_g - before_used,
        device_id=_device.id if _device is not None else None,
        # The measured amount is the only fact here; the gap against our own count
        # is how much the reports had drifted, in whichever direction.
        meta={
            "measured_gross_g": body.weight,
            "tare_weight_g": tare,
            "measured_remaining_g": remaining_weight,
            "our_remaining_g": spool.initial_weight_g - before_used,
            "balance_observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    now = datetime.now(timezone.utc)
    if spool.first_used_at is None:
        spool.first_used_at = now
    spool.last_used_at = now
    if spool.state == UserSpoolState.empty and spool.used_weight_g < spool.initial_weight_g:
        spool.state = UserSpoolState.shelf
    if spool.used_weight_g >= spool.initial_weight_g:
        spool.state = UserSpoolState.empty
        await clear_spool_gate_assignments(
            db, spool, source=PresetGateStateSource.provider_report
        )
        clear_spool_location_projection(spool)

    await db.commit()
    updated = await _get_user_spool(db, user.id, spool.id)
    if updated is None:
        return _err(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to update spool measurement.")
    location_map, gate_meta_map = await _build_location_map(db, user.id)
    tag_map = await list_spool_tags(db, user_id=user.id, spool_ids=[updated.id])
    payload = await _project_spool(db, updated, location_map, gate_meta_map, tag_map)
    await db.commit()
    await _broadcast_spool_event(db, user.id, "updated", payload)
    return SpoolmanJSONResponse(content=payload)


@router.delete("/{api_key}/v1/spool/{spool_id}")
@router.delete("/{api_key}/api/v1/spool/{spool_id}")
async def delete_spool(
    api_key: str,
    spool_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> JSONResponse:
    user, _device = await _resolve_user_and_device(db, api_key)
    if user is None:
        return _err(status.HTTP_401_UNAUTHORIZED, "Invalid API key.")

    spool = await _get_user_spool(db, user.id, spool_id)
    if spool is None:
        return _err(status.HTTP_404_NOT_FOUND, f"No spool with ID {spool_id} found.")
    if not await may_remove_for(db, user.id, spool.user_id):
        return _err(status.HTTP_403_FORBIDDEN, "Only the spool's owner or a workshop administrator may delete it.")

    if await spool_has_reservations(db, spool.id):
        return _err(
            status.HTTP_409_CONFLICT,
            _SPOOL_LINKED_TO_ORDERS,
        )
    await clear_spool_gate_assignments(db, spool)
    await db.delete(spool)
    try:
        await db.commit()
    except IntegrityError:
        # A reservation was created between the check and the commit.
        await db.rollback()
        return _err(status.HTTP_409_CONFLICT, _SPOOL_LINKED_TO_ORDERS)
    await _broadcast_spool_event(db, user.id, "deleted", {"id": spool_id})
    return JSONResponse(content={"message": "Success!"})


def _vendor_payload(brand: Brand) -> dict:
    return {
        "id": brand.id,
        "registered": _iso(brand.created_at),
        "name": brand.name,
        "comment": brand.description,
        "empty_spool_weight": None,
        "external_id": None,
        "extra": {},
    }


router.include_router(spool_compat_catalog.router)
router.include_router(spool_compat_fields.router)
router.include_router(spool_compat_external.router)
router.include_router(spool_compat_tags.router)
