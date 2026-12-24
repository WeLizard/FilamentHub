"""Endpoints for OrcaSlicer preset-slot synchronisation (HH integration)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import (
    get_current_active_user,
    require_material_topology_read,
    require_material_topology_report,
    require_material_topology_write,
)
from app.core.errors import ERR_DEVICE_NOT_FOUND, raise_error
from app.db.session import get_db
from app.models.preset_gate_state import PresetGateStateSource
from app.models.user import User
from app.schemas.preset_slot_sync import (
    GateStateResponse,
    HeartbeatRequest,
    HeartbeatResponse,
    HHReconciliationRequest,
    HHReconciliationResponse,
    HHSnapshotRequest,
    HHSnapshotResponse,
    ManualAssignmentRequest,
    ManualAssignmentResponse,
    MoonrakerSlotsSnapshotRequest,
    MoonrakerSlotsSnapshotResponse,
    PluginMaterialTopologyContextResponse,
    SlotStateResponse,
    UsageEstimateRequest,
    UsageEstimateResponse,
)
from app.services.preset_slot_sync_service import (
    adopt_hh_reconciliation,
    build_hh_reconciliation_preview,
    build_plugin_material_topology_context,
    get_device_by_fingerprint,
    get_gate_states,
    handle_heartbeat,
    handle_hh_snapshot,
    handle_manual_assignment,
    handle_moonraker_slots_snapshot,
    handle_usage_estimate,
)

router = APIRouter(
    prefix="/orcaslicer/preset-slot-sync",
    tags=["orca-preset-slot-sync"],
)


@router.get(
    "/plugin-context",
    response_model=PluginMaterialTopologyContextResponse,
)
async def get_plugin_material_topology_context(
    source_instance_id: Annotated[str, Query(min_length=16, max_length=100)],
    current_user: Annotated[User, Depends(require_material_topology_read)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PluginMaterialTopologyContextResponse:
    """Minimal owned topology for the calling Orca plugin installation."""
    return await build_plugin_material_topology_context(
        db,
        current_user.id,
        source_instance_id,
    )


@router.post("/device/heartbeat", response_model=HeartbeatResponse)
async def device_heartbeat(
    payload: HeartbeatRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> HeartbeatResponse:
    """Register or update device presence. Called on Orca startup / printer connect."""
    device = await handle_heartbeat(
        db,
        current_user,
        fingerprint=payload.device_fingerprint,
        device_name=payload.device_name,
        supports_hh=payload.supports_hh,
        gate_count=payload.gate_count,
    )
    return HeartbeatResponse(device_id=device.id)


@router.post("/hh/snapshot", response_model=HHSnapshotResponse)
async def hh_snapshot(
    payload: HHSnapshotRequest,
    current_user: Annotated[User, Depends(require_material_topology_report)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> HHSnapshotResponse:
    """Upload a Happy Hare gate snapshot from OrcaSlicer."""
    device, updated, mismatches = await handle_hh_snapshot(db, current_user, payload)
    return HHSnapshotResponse(
        device_id=device.id,
        updated_gates=updated,
        mismatches=mismatches,
    )


@router.post("/moonraker/snapshot", response_model=MoonrakerSlotsSnapshotResponse)
async def moonraker_slots_snapshot(
    payload: MoonrakerSlotsSnapshotRequest,
    current_user: Annotated[User, Depends(require_material_topology_report)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> MoonrakerSlotsSnapshotResponse:
    """Upload slots (e.g. QIDI Box) read through Moonraker by the OrcaSlicer plugin."""
    device, seen = await handle_moonraker_slots_snapshot(db, current_user, payload)
    return MoonrakerSlotsSnapshotResponse(device_id=device.id, slots_seen=seen)


@router.post(
    "/hh/reconciliation/preview",
    response_model=HHReconciliationResponse,
)
async def hh_reconciliation_preview(
    payload: HHReconciliationRequest,
    current_user: Annotated[User, Depends(require_material_topology_read)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> HHReconciliationResponse:
    """Preview both safe directions without changing desired assignments."""
    return await build_hh_reconciliation_preview(db, current_user, payload)


@router.post(
    "/hh/reconciliation/adopt",
    response_model=HHReconciliationResponse,
)
async def hh_reconciliation_adopt(
    payload: HHReconciliationRequest,
    current_user: Annotated[User, Depends(require_material_topology_write)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> HHReconciliationResponse:
    """Accept the provider map after an explicit, current user preview."""
    return await adopt_hh_reconciliation(db, current_user, payload)


@router.post("/manual/assignment", response_model=ManualAssignmentResponse)
async def manual_assignment(
    payload: ManualAssignmentRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> ManualAssignmentResponse:
    """Manually assign a preset to a gate from OrcaSlicer."""
    state = await handle_manual_assignment(
        db, current_user, payload, PresetGateStateSource.manual_orca
    )
    return ManualAssignmentResponse(gate_state_id=state.id)


@router.post("/usage/estimate", response_model=UsageEstimateResponse)
async def usage_estimate(
    payload: UsageEstimateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UsageEstimateResponse:
    """Submit filament usage estimate after a print job."""
    event = await handle_usage_estimate(db, current_user, payload)
    return UsageEstimateResponse(event_id=event.id)


@router.get("/state", response_model=SlotStateResponse)
async def get_slot_state(
    device_fingerprint: Annotated[str, Query(max_length=200)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SlotStateResponse:
    """Get current slot map for a device (called by Orca on open/refresh)."""
    device = await get_device_by_fingerprint(db, current_user.id, device_fingerprint)
    if device is None:
        raise_error(404, ERR_DEVICE_NOT_FOUND)

    states = await get_gate_states(db, device.id)
    return SlotStateResponse(
        device_id=device.id,
        device_fingerprint=device.device_fingerprint,
        gate_count=device.gate_count,
        gates=[GateStateResponse.model_validate(s) for s in states],
    )
