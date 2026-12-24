"""Regression tests for HH snapshot ingestion (MATERIAL-FOUNDATION-1).

Locks the observed/desired boundary of handle_hh_snapshot:
- snapshots only ever write the observed hh_* fields; desired assignment
  (preset_id/spool_id) is never touched and rows are never deleted;
- an explicit empty gates list is a fresh "all gates empty" observation;
- out-of-order snapshots are ignored per gate.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset import Preset
from app.models.preset_gate_state import PresetGateState, PresetGateStateSource
from app.models.printer_bridge_observation import MaterialSlotObservation
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.schemas.preset_slot_sync import (
    HHBypassObservation,
    HHGateItem,
    HHSnapshotRequest,
)
from app.services.material_contract_service import HAPPY_HARE_BYPASS_PROVIDER_INDEX
from app.services.preset_slot_sync_service import handle_hh_snapshot

FINGERPRINT = "device-hh-snapshot-regression"


async def _seed_user_device(db: AsyncSession) -> tuple[User, UserPrinterDevice]:
    user = User(
        email="hh-snapshot-regression@example.com",
        username="hh_snapshot_regression_user",
        password_hash="not-used",
        active=True,
    )
    device = UserPrinterDevice(
        user=user,
        name="HH Regression Device",
        device_fingerprint=FINGERPRINT,
        supports_hh=True,
        gate_count=4,
    )
    db.add_all([user, device])
    await db.commit()
    await db.refresh(user)
    await db.refresh(device)
    return user, device


async def _seed_gate_states(
    db: AsyncSession, user: User, device: UserPrinterDevice, ts: datetime
) -> list[PresetGateState]:
    db.add(Preset(id=101, name="Assigned preset", extruder_temp=200, bed_temp=60))
    await db.flush()
    states = [
        PresetGateState(
            user_id=user.id,
            device_id=device.id,
            gate_index=0,
            preset_id=101,
            spool_id=None,
            hh_material="PLA",
            hh_color_hex="FFFFFF",
            hh_status=1,
            source=PresetGateStateSource.hh_snapshot,
            source_ts=ts,
            is_active=True,
        ),
        PresetGateState(
            user_id=user.id,
            device_id=device.id,
            gate_index=1,
            preset_id=None,
            spool_id=None,
            hh_material="PETG",
            hh_color_hex="B2C9E6",
            hh_status=2,
            source=PresetGateStateSource.hh_snapshot,
            source_ts=ts,
            is_active=True,
        ),
    ]
    db.add_all(states)
    await db.commit()
    for state in states:
        await db.refresh(state)
    return states


def _snapshot(gates: list[HHGateItem], ts: datetime, gate_count: int = 4) -> HHSnapshotRequest:
    return HHSnapshotRequest(
        device_fingerprint=FINGERPRINT,
        gate_count=gate_count,
        snapshot_ts=ts,
        gates=gates,
    )


@pytest.mark.asyncio
async def test_empty_snapshot_is_a_fresh_all_empty_observation(db_session: AsyncSession):
    """gates=[] marks every known gate as observed-empty without touching
    desired assignment or deleting rows."""
    user, device = await _seed_user_device(db_session)
    old_ts = datetime.now(timezone.utc) - timedelta(minutes=10)
    await _seed_gate_states(db_session, user, device, old_ts)

    new_ts = datetime.now(timezone.utc)
    _, updated, mismatches = await handle_hh_snapshot(
        db_session, user, _snapshot([], new_ts)
    )

    assert updated == 2
    assert mismatches == []
    result = await db_session.execute(
        select(PresetGateState)
        .where(PresetGateState.device_id == device.id)
        .order_by(PresetGateState.gate_index)
    )
    states = list(result.scalars().all())
    assert len(states) == 2  # no rows deleted, none created
    for state in states:
        assert state.hh_status == 0
        assert state.hh_material is None
        assert state.hh_color_hex is None
    assert states[0].preset_id == 101  # desired assignment untouched

    await db_session.refresh(device)
    assert device.last_seen_at is not None


@pytest.mark.asyncio
async def test_stale_empty_snapshot_is_ignored(db_session: AsyncSession):
    """An empty snapshot older than the stored gate state changes nothing."""
    user, device = await _seed_user_device(db_session)
    current_ts = datetime.now(timezone.utc)
    await _seed_gate_states(db_session, user, device, current_ts)

    stale_ts = current_ts - timedelta(minutes=5)
    _, updated, _ = await handle_hh_snapshot(db_session, user, _snapshot([], stale_ts))

    assert updated == 0
    result = await db_session.execute(
        select(PresetGateState)
        .where(PresetGateState.device_id == device.id)
        .order_by(PresetGateState.gate_index)
    )
    states = list(result.scalars().all())
    assert states[0].hh_material == "PLA"
    assert states[0].hh_status == 1
    assert states[1].hh_material == "PETG"
    assert states[1].hh_status == 2


@pytest.mark.asyncio
async def test_status_zero_gate_keeps_desired_assignment(db_session: AsyncSession):
    """A gate reported empty updates observed fields only — the assigned
    preset stays (the observed/desired boundary of #14798 discussions)."""
    user, device = await _seed_user_device(db_session)
    old_ts = datetime.now(timezone.utc) - timedelta(minutes=10)
    await _seed_gate_states(db_session, user, device, old_ts)

    new_ts = datetime.now(timezone.utc)
    _, updated, _ = await handle_hh_snapshot(
        db_session,
        user,
        _snapshot([HHGateItem(gate=0, status=0)], new_ts),
    )

    assert updated == 1
    result = await db_session.execute(
        select(PresetGateState).where(
            PresetGateState.device_id == device.id,
            PresetGateState.gate_index == 0,
        )
    )
    state = result.scalars().one()
    assert state.hh_status == 0
    assert state.hh_material is None
    assert state.preset_id == 101


@pytest.mark.asyncio
async def test_partial_snapshot_leaves_missing_gates_untouched(db_session: AsyncSession):
    """Gates absent from the payload keep their previous observation."""
    user, device = await _seed_user_device(db_session)
    old_ts = datetime.now(timezone.utc) - timedelta(minutes=10)
    await _seed_gate_states(db_session, user, device, old_ts)

    new_ts = datetime.now(timezone.utc)
    _, updated, _ = await handle_hh_snapshot(
        db_session,
        user,
        _snapshot([HHGateItem(gate=0, status=1, material="ABS", color_hex="112233")], new_ts),
    )

    assert updated == 1
    result = await db_session.execute(
        select(PresetGateState)
        .where(PresetGateState.device_id == device.id)
        .order_by(PresetGateState.gate_index)
    )
    states = list(result.scalars().all())
    assert states[0].hh_material == "ABS"
    assert states[1].hh_material == "PETG"  # untouched
    assert states[1].source_ts.replace(tzinfo=timezone.utc) == old_ts


@pytest.mark.asyncio
async def test_out_of_order_gate_snapshot_is_ignored(db_session: AsyncSession):
    """A per-gate item older than the stored state does not overwrite it."""
    user, device = await _seed_user_device(db_session)
    current_ts = datetime.now(timezone.utc)
    await _seed_gate_states(db_session, user, device, current_ts)

    stale_ts = current_ts - timedelta(minutes=3)
    _, updated, _ = await handle_hh_snapshot(
        db_session,
        user,
        _snapshot([HHGateItem(gate=1, status=0, material="TPU")], stale_ts),
    )

    assert updated == 0
    result = await db_session.execute(
        select(PresetGateState).where(
            PresetGateState.device_id == device.id,
            PresetGateState.gate_index == 1,
        )
    )
    state = result.scalars().one()
    assert state.hh_material == "PETG"
    assert state.hh_status == 2


@pytest.mark.asyncio
async def test_snapshot_autoregisters_unknown_device(db_session: AsyncSession):
    """Current behavior lock: an unknown fingerprint registers a device with
    supports_hh, the payload gate_count and a fresh adapter-link touch."""
    user = User(
        email="hh-snapshot-autoreg@example.com",
        username="hh_snapshot_autoreg_user",
        password_hash="not-used",
        active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    device, updated, _ = await handle_hh_snapshot(
        db_session,
        user,
        HHSnapshotRequest(
            device_fingerprint="orca:autoreg:printer",
            gate_count=8,
            snapshot_ts=datetime.now(timezone.utc),
            gates=[],
        ),
    )

    assert device.id is not None
    assert device.supports_hh is True
    assert device.gate_count == 8
    assert device.last_seen_at is not None
    assert updated == 0  # no known gates yet — nothing to mark empty
    system = await db_session.scalar(
        select(MaterialSystem).where(MaterialSystem.physical_printer_id == device.id)
    )
    assert system is not None
    assert system.declared_slot_count == 8
    slots = list(
        (
            await db_session.execute(
                select(MaterialSlot)
                .where(MaterialSlot.material_system_id == system.id)
                .order_by(MaterialSlot.provider_index)
            )
        )
        .scalars()
        .all()
    )
    assert [slot.provider_index for slot in slots] == list(range(8))


@pytest.mark.asyncio
async def test_snapshot_can_target_owned_physical_printer_without_fingerprint(
    db_session: AsyncSession,
):
    """The Orca plugin binds by the owned physical-printer id and must not
    create a second device merely because connection discovery has no legacy
    device fingerprint."""
    user, device = await _seed_user_device(db_session)
    device.device_fingerprint = None
    await db_session.commit()

    resolved, _, _ = await handle_hh_snapshot(
        db_session,
        user,
        HHSnapshotRequest(
            physical_printer_id=device.id,
            gate_count=6,
            snapshot_ts=datetime.now(timezone.utc),
            gates=[],
        ),
    )

    assert resolved.id == device.id
    assert resolved.device_fingerprint is None
    assert resolved.gate_count == 6
    device_ids = list(
        (
            await db_session.execute(
                select(UserPrinterDevice.id).where(UserPrinterDevice.user_id == user.id)
            )
        ).scalars()
    )
    assert device_ids == [device.id]


@pytest.mark.asyncio
async def test_snapshot_normalizes_legacy_happy_hare_system_to_mmu(
    db_session: AsyncSession,
):
    user, device = await _seed_user_device(db_session)
    system = MaterialSystem(
        user_id=user.id,
        physical_printer_id=device.id,
        name="Happy Hare",
        kind="direct_feed",
        provider="happy_hare",
        capabilities=[],
    )
    db_session.add(system)
    await db_session.commit()

    await handle_hh_snapshot(
        db_session,
        user,
        _snapshot([], datetime.now(timezone.utc), gate_count=8),
    )

    await db_session.refresh(system)
    assert system.kind == "mmu"
    assert system.declared_slot_count == 8


@pytest.mark.asyncio
async def test_snapshot_creates_one_stable_bypass_route_and_only_updates_observation(
    db_session: AsyncSession,
):
    user, device = await _seed_user_device(db_session)
    first_ts = datetime.now(timezone.utc)
    payload = HHSnapshotRequest(
        physical_printer_id=device.id,
        gate_count=4,
        snapshot_ts=first_ts,
        gates=[],
        has_bypass=True,
        bypass=HHBypassObservation(selected=True, present=True),
    )

    await handle_hh_snapshot(db_session, user, payload)
    await handle_hh_snapshot(db_session, user, payload)

    system = await db_session.scalar(
        select(MaterialSystem).where(MaterialSystem.physical_printer_id == device.id)
    )
    assert system is not None
    routes = list(
        (
            await db_session.execute(
                select(MaterialSlot)
                .where(MaterialSlot.material_system_id == system.id)
                .order_by(MaterialSlot.provider_index)
            )
        ).scalars()
    )
    assert [slot.provider_index for slot in routes] == [
        0,
        1,
        2,
        3,
        HAPPY_HARE_BYPASS_PROVIDER_INDEX,
    ]
    bypass = routes[-1]
    assert bypass.kind == "bypass"
    assert bypass.active is True
    assert bypass.assignment_revision == 0
    assert await db_session.scalar(
        select(MaterialSlotAssignment.id).where(
            MaterialSlotAssignment.material_slot_id == bypass.id
        )
    ) is None

    observations = list(
        (
            await db_session.execute(
                select(MaterialSlotObservation).where(
                    MaterialSlotObservation.material_slot_id == bypass.id
                )
            )
        ).scalars()
    )
    assert len(observations) == 1
    assert observations[0].source == "happy_hare_moonraker"
    assert observations[0].active_feed is True
    assert observations[0].present is True

    await handle_hh_snapshot(
        db_session,
        user,
        payload.model_copy(
            update={
                "snapshot_ts": first_ts - timedelta(seconds=1),
                "bypass": HHBypassObservation(selected=False, present=None),
            }
        ),
    )
    await db_session.refresh(observations[0])
    assert observations[0].active_feed is True
    assert observations[0].present is True

    await handle_hh_snapshot(
        db_session,
        user,
        payload.model_copy(
            update={
                "snapshot_ts": first_ts + timedelta(seconds=1),
                "bypass": HHBypassObservation(selected=False, present=None),
            }
        ),
    )
    await db_session.refresh(bypass)
    await db_session.refresh(observations[0])
    assert bypass.assignment_revision == 0
    assert await db_session.scalar(
        select(MaterialSlotAssignment.id).where(
            MaterialSlotAssignment.material_slot_id == bypass.id
        )
    ) is None
    assert observations[0].active_feed is False
    assert observations[0].present is None


@pytest.mark.asyncio
async def test_snapshot_preserves_bypass_for_legacy_adapter_then_retires_explicit_absence(
    db_session: AsyncSession,
):
    user, device = await _seed_user_device(db_session)
    first_ts = datetime.now(timezone.utc)
    await handle_hh_snapshot(
        db_session,
        user,
        HHSnapshotRequest(
            physical_printer_id=device.id,
            gate_count=4,
            snapshot_ts=first_ts,
            gates=[],
            has_bypass=True,
            bypass=HHBypassObservation(selected=False, present=None),
        ),
    )
    system = await db_session.scalar(
        select(MaterialSystem).where(MaterialSystem.physical_printer_id == device.id)
    )
    assert system is not None
    bypass = await db_session.scalar(
        select(MaterialSlot).where(
            MaterialSlot.material_system_id == system.id,
            MaterialSlot.provider_index == HAPPY_HARE_BYPASS_PROVIDER_INDEX,
        )
    )
    assert bypass is not None

    await handle_hh_snapshot(
        db_session,
        user,
        HHSnapshotRequest(
            physical_printer_id=device.id,
            gate_count=4,
            snapshot_ts=first_ts + timedelta(seconds=1),
            gates=[],
        ),
    )
    await db_session.refresh(bypass)
    assert bypass.active is True

    await handle_hh_snapshot(
        db_session,
        user,
        HHSnapshotRequest(
            physical_printer_id=device.id,
            gate_count=4,
            snapshot_ts=first_ts + timedelta(seconds=2),
            gates=[],
            has_bypass=False,
        ),
    )
    await db_session.refresh(bypass)
    assert bypass.active is False
