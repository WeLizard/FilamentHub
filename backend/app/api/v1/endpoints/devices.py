"""Endpoints for user printer device management."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_active_user
from app.core.security import device_api_key_verifier, generate_api_key
from app.db.session import get_db
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.schemas.preset_slot_sync import (
    DeviceCreateWithKeyRequest,
    DeviceCreateWithKeyResponse,
    DeviceRegenerateKeyResponse,
    DeviceRegisterRequest,
    DeviceResponse,
    DeviceStateResponse,
    DeviceUpdateRequest,
    GateStateResponse,
)
from app.services.material_contract_service import ensure_material_topology
from app.services.preset_slot_sync_service import (
    get_gate_states,
    list_user_devices,
    register_or_update_device,
    require_device,
    update_device,
)
from app.services.printer_confirmation_service import confirm_printer_if_needed

router = APIRouter(prefix="/devices", tags=["devices"])


@router.get("", response_model=list[DeviceResponse])
async def list_devices(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[DeviceResponse]:
    """List all printer devices registered by the current user."""
    devices = await list_user_devices(db, current_user.id)
    return [DeviceResponse.model_validate(d) for d in devices]


@router.post("/register-or-update", response_model=DeviceResponse)
async def register_or_update(
    payload: DeviceRegisterRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> DeviceResponse:
    """Register a new device or update an existing one by fingerprint."""
    device = await register_or_update_device(db, current_user, payload)
    return DeviceResponse.model_validate(device)


@router.patch("/{device_id}", response_model=DeviceResponse)
async def patch_device(
    device_id: int,
    payload: DeviceUpdateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> DeviceResponse:
    """Update device settings (name, gate_count, supports_hh)."""
    device = await update_device(db, current_user.id, device_id, payload)
    return DeviceResponse.model_validate(device)


@router.get("/{device_id}/state", response_model=DeviceStateResponse)
async def get_device_state(
    device_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> DeviceStateResponse:
    """Get a device with its current gate states."""
    device = await require_device(db, current_user.id, device_id)
    gate_states = await get_gate_states(db, device.id)
    return DeviceStateResponse(
        device=DeviceResponse.model_validate(device),
        gates=[GateStateResponse.model_validate(g) for g in gate_states],
    )


@router.post("/create-with-key", response_model=DeviceCreateWithKeyResponse)
async def create_device_with_key(
    payload: DeviceCreateWithKeyRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> DeviceCreateWithKeyResponse:
    """Create a new printer device and generate an API key for it."""
    new_key = generate_api_key()
    fingerprint = f"manual-{uuid.uuid4().hex[:12]}"
    device = UserPrinterDevice(
        user_id=current_user.id,
        name=payload.name.strip(),
        device_fingerprint=fingerprint,
        api_key=device_api_key_verifier(new_key),
        supports_hh=True,
        printer_id=payload.printer_id,
        gate_count=payload.gate_count,
    )
    confirm_printer_if_needed(device)
    db.add(device)
    await ensure_material_topology(db, device)
    await db.commit()
    await db.refresh(device)
    return DeviceCreateWithKeyResponse(
        device=DeviceResponse.model_validate(device),
        api_key=new_key,
    )


@router.post("/{device_id}/regenerate-key", response_model=DeviceRegenerateKeyResponse)
async def regenerate_device_key(
    device_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> DeviceRegenerateKeyResponse:
    """Issue a replacement API key for a device.

    A device that already has a key keeps it working until the first request
    with the new one, so replacing the key never leaves the printer without a
    link while the new key is being pasted.
    """
    device = await require_device(db, current_user.id, device_id)
    new_key = generate_api_key()
    if device.api_key is None:
        device.api_key = device_api_key_verifier(new_key)
        device.reports_feed = False
        device.last_seen_at = None
    else:
        device.pending_api_key = device_api_key_verifier(new_key)
    if device.device_fingerprint is None:
        device.device_fingerprint = f"manual-{uuid.uuid4().hex[:12]}"
    await ensure_material_topology(db, device)
    await db.commit()
    return DeviceRegenerateKeyResponse(api_key=new_key)


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_device(
    device_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    """Delete a printer device and all its gate states.

    A device and a physical printer are one record, so this goes through the same
    path as deleting a printer: spools loaded in its gates return to the shelf
    with their weight before the gates disappear.
    """
    from app.services.material_contract_service import delete_physical_printer

    await delete_physical_printer(db, current_user.id, device_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
