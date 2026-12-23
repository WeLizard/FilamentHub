"""Tests for spool_compat endpoints."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.spool_compat import (
    _filament_payload,
    _filament_temps,
    _to_spool_payload,
)
from app.core.config import settings
from app.core.security import device_api_key_verifier
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.notification import Notification, NotificationType
from app.models.preset import Preset, PresetModerationStatus
from app.models.preset_gate_state import PresetGateState, PresetGateStateSource
from app.models.preset_usage_event import PresetUsageEvent
from app.models.stock_alert_rule import StockAlertRule
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool, UserSpoolState
from tests.material_reference_helpers import catalog_says


async def _seed_spool_context(db: AsyncSession) -> tuple[User, UserSpool, UserPrinterDevice]:
    user = User(
        email="spool-compat-test@example.com",
        username="spool_compat_test_user",
        password_hash="not-used-in-this-test",
        active=True,
    )
    brand = Brand(name="Spool Compat Test Brand", slug="spool-compat-test-brand", verified=True, active=True)
    filament = Filament(
        brand=brand,
        name="Spool Compat Test PLA Black",
        slug="spool-compat-test-pla-black",
        material_type="PLA",
        color_name="Black",
        color_hex="#111111",
        diameter=1.75,
        density=1.24,
        spool_weight=1000.0,
        active=True,
    )
    spool = UserSpool(
        user=user,
        filament=filament,
        initial_weight_g=1000.0,
        used_weight_g=100.0,
        state=UserSpoolState.active,
        source="manual",
        lot_nr="LOT-1",
        comment="seed spool",
    )
    # spool_compat authenticates by per-device API key, not by User.api_key.
    device = UserPrinterDevice(
        user=user,
        name="Spool Compat Test Printer",
        device_fingerprint="spool-compat-test-fp",
        api_key="spool_compat_test_api_key",
        supports_hh=True,
    )
    db.add_all([user, brand, filament, spool, device])
    await db.commit()
    await db.refresh(user)
    await db.refresh(spool)
    await db.refresh(device)
    # This fixture represents inventory present before the wire-ID migration.
    # New catalog/import resources use the allocator instead of their catalog PK.
    from app.models.spool_compat_resource import SpoolCompatResource, SpoolCompatWireCounter

    for kind, item, target in (
        ("vendor", brand, "brand_id"), ("filament", filament, "filament_id")
    ):
        ref = SpoolCompatResource(
            kind=kind, wire_id=item.id, source_kind="catalog", **{target: item.id}
        )
        db.add(ref)
        db.add(SpoolCompatWireCounter(kind=kind, next_wire_id=item.id + 1))
        await db.flush()
        if kind == "filament":
            spool.compat_filament_ref_id = ref.id
            spool.compat_filament_ref = ref
    await db.commit()
    return user, spool, device


async def _set_material_system_provider(
    db: AsyncSession,
    user: User,
    device: UserPrinterDevice,
    provider: str,
) -> None:
    db.add(
        MaterialSystem(
            user_id=user.id,
            physical_printer_id=device.id,
            name=f"{provider} test system",
            kind="mmu",
            provider=provider,
            capabilities=[],
        )
    )
    await db.commit()


@pytest.mark.asyncio
async def test_adapter_touch_persists_after_request(client: AsyncClient, db_session: AsyncSession):
    """An authenticated Spoolman-compat request records the adapter-link touch.

    last_seen_at means "the adapter talked to us", not printer state; the same
    resolve+commit pair backs the WebSocket connect path."""
    _, _, device = await _seed_spool_context(db_session)
    assert device.last_seen_at is None

    response = await client.get(f"/api/v1/spool_compat/{device.api_key}/v1/spool")
    assert response.status_code == 200

    result = await db_session.execute(
        select(UserPrinterDevice).where(UserPrinterDevice.id == device.id)
    )
    refreshed = result.scalars().one()
    await db_session.refresh(refreshed)
    assert refreshed.last_seen_at is not None
    assert refreshed.reports_feed is True
    assert refreshed.last_seen_at.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc)


@pytest.mark.asyncio
async def test_one_assigned_gate_does_not_claim_the_complete_hh_topology(
    client: AsyncClient, db_session: AsyncSession
):
    user, spool, device = await _seed_spool_context(db_session)
    db_session.add(
        PresetGateState(
            user_id=user.id,
            device_id=device.id,
            gate_index=0,
            spool_id=spool.id,
            source=PresetGateStateSource.provider_report,
            source_ts=datetime.now(timezone.utc),
            is_active=True,
        )
    )
    await db_session.commit()

    response = await client.get(f"/api/v1/spool_compat/{device.api_key}/v1/spool")

    assert response.status_code == 200
    await db_session.refresh(device)
    assert device.gate_count is None


@pytest.mark.asyncio
async def test_spool_compat_sync_legacy_deprecated(client: AsyncClient):
    """Legacy /sync endpoint should remain available but marked deprecated."""
    response = await client.get("/api/v1/spool_compat/sync")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "deprecated"
    assert "v1" in data["message"].lower()


@pytest.mark.asyncio
async def test_spool_compat_v1_health_info(client: AsyncClient):
    """Health/info endpoints should be available for compatibility checks."""
    health = await client.get("/api/v1/spool_compat/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"

    info = await client.get("/api/v1/spool_compat/v1/info")
    assert info.status_code == 200
    assert "version" in info.json()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/spool_compat/browser-secret",
        "/spool_compat/browser-secret",
    ],
)
async def test_spool_compat_bare_url_opens_filament_inventory(client: AsyncClient, path: str):
    response = await client.get(path, follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "https://filamenthub.ru/profile?tab=spools"
    assert "browser-secret" not in response.headers["location"]


@pytest.mark.asyncio
async def test_spool_compat_bare_url_uses_lan_frontend_in_debug(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "DEBUG", True)

    response = await client.get(
        "/api/v1/spool_compat/browser-secret",
        headers={"host": "192.168.0.51:8001"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "http://192.168.0.51:3000/profile?tab=spools"


@pytest.mark.asyncio
async def test_spool_compat_bare_url_rejects_untrusted_debug_host(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "DEBUG", True)

    response = await client.get(
        "/api/v1/spool_compat/browser-secret",
        headers={"host": "attacker.example:8001"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == "https://filamenthub.ru/profile?tab=spools"


@pytest.mark.asyncio
async def test_spool_compat_v1_requires_api_key(client: AsyncClient):
    """Scoped spool endpoints should reject requests without a valid key."""
    response = await client.get("/api/v1/spool_compat/invalid/v1/spool")
    assert response.status_code == 401
    assert "message" in response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mount",
    [
        "/api/v1/spool_compat",
        "/spool_compat",
    ],
)
async def test_spool_compat_accepts_tagged_device_key_without_exposing_a_bearer_verifier(
    client: AsyncClient,
    db_session: AsyncSession,
    mount: str,
) -> None:
    """A DB-only verifier keeps installed URLs working but is not a usable key."""
    _user, _spool, device = await _seed_spool_context(db_session)
    raw_key = device.api_key
    assert raw_key is not None
    stored_verifier = device_api_key_verifier(raw_key)
    device.api_key = stored_verifier
    await db_session.commit()

    accepted = await client.get(f"{mount}/{raw_key}/v1/spool")
    refused = await client.get(f"{mount}/{stored_verifier}/v1/spool")

    assert accepted.status_code == 200
    assert refused.status_code == 401


@pytest.mark.asyncio
async def test_device_key_is_returned_once_but_stored_as_a_verifier(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await auth_client.post(
        "/api/v1/devices/create-with-key",
        json={"name": "Verifier writer"},
    )
    assert created.status_code == 200
    raw_key = created.json()["api_key"]
    device_id = created.json()["device"]["id"]

    device = await db_session.get(UserPrinterDevice, device_id)
    assert device is not None
    assert device.api_key == device_api_key_verifier(raw_key)
    assert device.api_key != raw_key

    accepted = await auth_client.get(f"/api/v1/spool_compat/{raw_key}/v1/spool")
    refused = await auth_client.get(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool"
    )
    assert accepted.status_code == 200
    assert refused.status_code == 401


@pytest.mark.asyncio
async def test_replacement_key_overlaps_the_old_one_until_its_first_use(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await auth_client.post(
        "/api/v1/devices/create-with-key",
        json={"name": "Verifier rotation"},
    )
    assert created.status_code == 200
    device_id = created.json()["device"]["id"]
    old_raw_key = created.json()["api_key"]

    regenerated = await auth_client.post(
        f"/api/v1/devices/{device_id}/regenerate-key"
    )
    assert regenerated.status_code == 200
    new_raw_key = regenerated.json()["api_key"]
    assert new_raw_key != old_raw_key

    device = await db_session.get(UserPrinterDevice, device_id)
    assert device is not None
    await db_session.refresh(device)
    assert device.api_key == device_api_key_verifier(old_raw_key)
    assert device.pending_api_key == device_api_key_verifier(new_raw_key)

    # Until the new key is pasted and used, the printer keeps its link.
    still_old = await auth_client.get(f"/api/v1/spool_compat/{old_raw_key}/v1/spool")
    assert still_old.status_code == 200
    new_key_response = await auth_client.get(f"/api/v1/spool_compat/{new_raw_key}/v1/spool")
    assert new_key_response.status_code == 200

    # The first request with the new key retires the old one - once.
    old_key_response = await auth_client.get(f"/api/v1/spool_compat/{old_raw_key}/v1/spool")
    assert old_key_response.status_code == 401
    await db_session.refresh(device)
    assert device.api_key == device_api_key_verifier(new_raw_key)
    assert device.pending_api_key is None
    again = await auth_client.get(f"/api/v1/spool_compat/{new_raw_key}/v1/spool")
    assert again.status_code == 200


@pytest.mark.asyncio
async def test_reported_usage_does_not_turn_the_printer_into_happy_hare(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """A host that only writes off filament still counts as the printer speaking."""
    _user, spool, device = await _seed_spool_context(db_session)
    device.supports_hh = False
    device.reports_feed = False
    await db_session.commit()

    response = await client.put(
        f"/api/v1/spool_compat/{device.api_key}/api/v1/spool/{spool.id}/use",
        json={"use_weight": 25},
    )
    assert response.status_code == 200

    await db_session.refresh(device)
    assert device.reports_feed is True
    assert device.supports_hh is False


@pytest.mark.asyncio
async def test_spool_compat_v1_list_get_use_spool(client: AsyncClient, db_session: AsyncSession):
    """Compatibility spool flow: list -> get -> use."""
    _user, spool, device = await _seed_spool_context(db_session)
    api_key = device.api_key

    list_response = await client.get(f"/api/v1/spool_compat/{api_key}/v1/spool")
    assert list_response.status_code == 200
    assert list_response.headers.get("x-total-count") == "1"
    list_data = list_response.json()
    assert len(list_data) == 1
    assert list_data[0]["id"] == spool.id
    assert list_data[0]["filament"]["material"] == "PLA"

    get_response = await client.get(f"/api/v1/spool_compat/{api_key}/v1/spool/{spool.id}")
    assert get_response.status_code == 200
    assert get_response.json()["used_weight"] == 100.0

    use_response = await client.put(
        f"/api/v1/spool_compat/{api_key}/v1/spool/{spool.id}/use",
        json={"use_weight": 50},
    )
    assert use_response.status_code == 200
    used_weight = use_response.json()["used_weight"]
    assert used_weight == pytest.approx(150.0, rel=1e-6)


@pytest.mark.asyncio
async def test_spool_usage_keeps_exact_assigned_preset_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user, spool, device = await _seed_spool_context(db_session)
    preset = Preset(
        user_id=user.id,
        filament_id=spool.filament_id,
        name="Assigned printer profile",
        extruder_temp=210,
        bed_temp=60,
        active=True,
        is_official=False,
        is_weighted=False,
        moderation_status=PresetModerationStatus.APPROVED,
    )
    material_system = MaterialSystem(
        user_id=user.id,
        physical_printer_id=device.id,
        name="Exact assignment system",
        kind="direct_feed",
        provider="spoolman",
        capabilities=[],
    )
    db_session.add_all([preset, material_system])
    await db_session.flush()
    slot = MaterialSlot(
        user_id=user.id,
        material_system_id=material_system.id,
        provider_index=0,
        active=True,
    )
    db_session.add(slot)
    await db_session.flush()
    db_session.add(
        MaterialSlotAssignment(
            user_id=user.id,
            material_slot_id=slot.id,
            preset_id=preset.id,
            spool_id=spool.id,
            source="web_manual",
            source_ts=datetime.now(timezone.utc),
            active=True,
        )
    )
    await db_session.commit()

    response = await client.put(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use",
        json={"use_weight": 25},
    )

    assert response.status_code == 200
    event = await db_session.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
    )
    assert event is not None
    assert event.preset_id == preset.id


@pytest.mark.asyncio
async def test_spool_compat_hides_empty_spools_from_printer_inventory(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """A consumed spool is history, not material Happy Hare can load."""
    user, available_spool, device = await _seed_spool_context(db_session)
    empty_spool = UserSpool(
        user_id=user.id,
        filament_id=available_spool.filament_id,
        initial_weight_g=1000,
        used_weight_g=1000,
        state=UserSpoolState.empty,
        source="manual",
    )
    archived_spool = UserSpool(
        user_id=user.id,
        filament_id=available_spool.filament_id,
        initial_weight_g=1000,
        used_weight_g=250,
        state=UserSpoolState.archived,
        source="manual",
    )
    db_session.add_all([empty_spool, archived_spool])
    await db_session.commit()
    await db_session.refresh(empty_spool)
    await db_session.refresh(archived_spool)
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool"

    available = await client.get(endpoint)
    history = await client.get(endpoint, params={"allow_archived": True})

    assert available.status_code == 200
    assert available.headers["x-total-count"] == "1"
    assert [item["id"] for item in available.json()] == [available_spool.id]

    assert history.status_code == 200
    by_id = {item["id"]: item for item in history.json()}
    assert by_id[available_spool.id]["archived"] is False
    assert by_id[empty_spool.id]["archived"] is True
    assert by_id[archived_spool.id]["archived"] is True


@pytest.mark.asyncio
async def test_octoprint_spoolman_uses_header_key_without_secret_in_url(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """The official OctoPrint plugin supports a dedicated API-key header."""
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "octoprint")
    base_url = "/api/v1/spool_compat/api/v1"

    listed = await client.get(
        f"{base_url}/spool",
        headers={"X-API-Key": device.api_key},
    )
    missing = await client.put(f"{base_url}/spool/{spool.id}/use", json={"use_weight": 25})
    used = await client.put(
        f"{base_url}/spool/{spool.id}/use",
        json={"use_weight": 25},
        headers={"X-API-Key": device.api_key},
    )

    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [spool.id]
    assert missing.status_code == 401
    assert used.status_code == 200
    assert used.json()["used_weight"] == pytest.approx(125.0, rel=1e-6)


@pytest.mark.asyncio
@pytest.mark.parametrize("header_key_auth", [False, True])
async def test_spoolman_client_printer_name_bootstraps_gate_map(
    client: AsyncClient,
    db_session: AsyncSession,
    header_key_auth: bool,
):
    user, spool, device = await _seed_spool_context(db_session)
    db_session.add(
        PresetGateState(
            user_id=user.id,
            device_id=device.id,
            gate_index=2,
            spool_id=spool.id,
            source=PresetGateStateSource.web_manual,
            source_ts=datetime.now(timezone.utc),
            is_active=True,
        )
    )
    await db_session.commit()

    if header_key_auth:
        endpoint = "/api/v1/spool_compat/api/v1/spool"
        headers = {
            "X-API-Key": device.api_key,
            "X-Printer-Name": "  voron  ",
        }
    else:
        endpoint = f"/api/v1/spool_compat/{device.api_key}/api/v1/spool"
        headers = {"X-Printer-Name": "  voron  "}

    response = await client.get(endpoint, headers=headers)

    assert response.status_code == 200
    assert response.json()[0]["extra"]["printer_name"] == '"voron"'
    assert response.json()[0]["extra"]["mmu_gate_map"] == "2"
    await db_session.refresh(device)
    assert device.printer_hostname == "voron"


@pytest.mark.asyncio
async def test_octoprint_usage_retry_does_not_consume_twice(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """The official plugin retries the same PUT after response loss."""
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "octoprint")
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    first = await client.put(endpoint, json={"use_length": 1_000})
    replay = await client.put(endpoint, json={"use_length": 1_000})

    assert first.status_code == 200
    assert replay.status_code == 200
    assert replay.headers["x-filamenthub-deduplicated"] == "true"
    assert replay.json()["used_weight"] == pytest.approx(first.json()["used_weight"])

    events = (
        await db_session.execute(
            select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
        )
    ).scalars().all()
    assert len(events) == 1
    assert events[0].meta["reported_weight_g"] > 0
    assert events[0].meta["suppressed_replay_count"] == 1
    assert events[0].meta["replay_protection"] == "octoprint_retry_window"


@pytest.mark.asyncio
async def test_a_printer_cannot_report_away_more_than_the_spool_holds(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """The printer reports what it extruded; the spool cannot go below empty.

    A miscalibrated or confused printer reporting a kilometre of filament must
    not leave a negative remainder behind — that number would then be handed
    back to the printer as available material and priced into the next job.
    """
    _user, spool, device = await _seed_spool_context(db_session)
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    overreported = await client.put(endpoint, json={"use_weight": 5_000})
    assert overreported.status_code == 200
    assert overreported.json()["remaining_weight"] == pytest.approx(0)

    await db_session.refresh(spool)
    assert spool.used_weight_g == pytest.approx(spool.initial_weight_g)

    # What the printer claimed is kept as its claim; what we applied is the
    # 900 g that were actually left. Mixing the two corrupts the history.
    event = await db_session.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
    )
    assert event.delta_weight_g == pytest.approx(900)
    assert event.meta["reported_weight_g"] == pytest.approx(5_000)


@pytest.mark.asyncio
async def test_moonraker_fractional_extrusion_keeps_exact_weight_and_source(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "moonraker")
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    response = await client.put(endpoint, json={"use_length": 100})
    assert response.status_code == 200, response.text
    event = await db_session.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
    )

    assert event.delta_weight_g == event.meta["reported_weight_g"]
    assert 0 < event.delta_weight_g < 1
    assert event.meta["consumption_source"] == "extruder_counter"
    assert event.meta["used_length_mm"] == 100
    assert event.meta["adapter"] == "moonraker"


@pytest.mark.asyncio
async def test_octoprint_idempotency_key_is_durable_and_rejects_conflicts(
    client: AsyncClient,
    db_session: AsyncSession,
):
    _user, spool, device = await _seed_spool_context(db_session)
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"
    headers = {"Idempotency-Key": "print-job-42-tool-0"}

    first = await client.put(endpoint, json={"use_weight": 30}, headers=headers)
    event = await db_session.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
    )
    assert event is not None
    event.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db_session.commit()

    replay = await client.put(endpoint, json={"use_weight": 30}, headers=headers)
    conflict = await client.put(endpoint, json={"use_weight": 31}, headers=headers)

    assert first.status_code == 200
    assert replay.status_code == 200
    assert replay.headers["x-filamenthub-deduplicated"] == "true"
    assert replay.json()["used_weight"] == pytest.approx(first.json()["used_weight"])
    assert conflict.status_code == 409

    events = (
        await db_session.execute(
            select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
        )
    ).scalars().all()
    assert len(events) == 1
    assert events[0].meta["replay_protection"] == "idempotency_key"


@pytest.mark.asyncio
async def test_new_idempotency_key_is_not_suppressed_by_legacy_retry_window(
    client: AsyncClient,
    db_session: AsyncSession,
):
    _user, spool, device = await _seed_spool_context(db_session)
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    legacy = await client.put(endpoint, json={"use_weight": 20})
    keyed = await client.put(
        endpoint,
        json={"use_weight": 20},
        headers={"Idempotency-Key": "new-bridge-event"},
    )
    keyed_replay = await client.put(
        endpoint,
        json={"use_weight": 20},
        headers={"Idempotency-Key": "new-bridge-event"},
    )

    assert legacy.status_code == 200
    assert keyed.status_code == 200
    assert "x-filamenthub-deduplicated" not in keyed.headers
    assert keyed.json()["used_weight"] == pytest.approx(legacy.json()["used_weight"] + 20)
    assert keyed_replay.headers["x-filamenthub-deduplicated"] == "true"
    assert keyed_replay.json()["used_weight"] == pytest.approx(keyed.json()["used_weight"])


@pytest.mark.asyncio
async def test_same_usage_after_retry_window_is_a_new_report(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "octoprint")
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    first = await client.put(endpoint, json={"use_weight": 25})
    event = await db_session.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
    )
    assert event is not None
    event.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db_session.commit()

    second = await client.put(endpoint, json={"use_weight": 25})

    assert first.status_code == 200
    assert second.status_code == 200
    assert "x-filamenthub-deduplicated" not in second.headers
    assert second.json()["used_weight"] == pytest.approx(first.json()["used_weight"] + 25)


@pytest.mark.asyncio
async def test_a_spool_running_low_in_small_portions_still_alerts_once(
    client: AsyncClient, db_session: AsyncSession
):
    """Klipper reports every few seconds, and those portions share one entry."""
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "moonraker")
    db_session.add(StockAlertRule(user_id=user.id, scope="all", threshold_g=100))
    await db_session.commit()
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    for weight, alerts in [(790, 0), (15, 1), (5, 1)]:
        assert (await client.put(endpoint, json={"use_weight": weight})).status_code == 200
        sent = await db_session.scalars(
            select(Notification).where(Notification.type == NotificationType.LOW_STOCK_SPOOL)
        )
        assert len(sent.all()) == alerts


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["happy_hare", "moonraker"])
async def test_spoolman_usage_storm_is_summed_into_a_bounded_checkpoint(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
):
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, provider)
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"
    broadcasts: list[tuple[int, str, dict]] = []

    async def capture_broadcast(_db, user_id: int, event_type: str, payload: dict) -> None:
        broadcasts.append((user_id, event_type, payload))

    monkeypatch.setattr(
        "app.api.v1.endpoints.spool_compat._broadcast_spool_event",
        capture_broadcast,
    )

    reports = [2, 5, 4] * 4
    responses = [
        await client.put(endpoint, json={"use_weight": weight})
        for weight in reports
    ]

    assert all(response.status_code == 200 for response in responses)
    assert "x-filamenthub-coalesced" not in responses[0].headers
    assert all(
        response.headers["x-filamenthub-coalesced"] == "true"
        for response in responses[1:]
    )
    assert all(
        "x-filamenthub-deduplicated" not in response.headers
        for response in responses
    )
    assert responses[-1].json()["used_weight"] == pytest.approx(
        100 + sum(reports)
    )
    events = list(
        (
            await db_session.execute(
                select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
            )
        ).scalars()
    )
    assert len(events) == 1
    assert events[0].delta_weight_g == pytest.approx(sum(reports))
    assert events[0].meta["reported_weight_g"] == pytest.approx(sum(reports))
    assert events[0].meta["report_count"] == len(reports)
    assert events[0].meta["aggregation"] == "spoolman_delta_window"
    assert len(broadcasts) == 1

    events[0].created_at = datetime.now(timezone.utc) - timedelta(minutes=6)
    await db_session.commit()
    next_window = await client.put(endpoint, json={"use_weight": 3})

    assert next_window.status_code == 200
    assert "x-filamenthub-coalesced" not in next_window.headers
    event_count = await db_session.scalar(
        select(func.count(PresetUsageEvent.id)).where(
            PresetUsageEvent.spool_id == spool.id
        )
    )
    assert event_count == 2
    assert len(broadcasts) == 2


async def _age_moonraker_checkpoint(db: AsyncSession, spool: UserSpool, seconds: float):
    """Pretend the checkpoint's last delta arrived `seconds` ago."""
    event = await db.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
    )
    event.meta = {
        **event.meta,
        "checkpoint_last_reported_at": (
            datetime.now(timezone.utc) - timedelta(seconds=seconds)
        ).isoformat(),
    }
    await db.commit()
    return event


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gap_s", "second_g"),
    [
        (20, 10),  # failed 7 g request re-sent summed with newer usage
        (25, 7),  # identical resend well after the first attempt timed out
        (60, 7),
    ],
)
async def test_moonraker_retry_after_a_failed_request_is_flagged_but_still_applied(
    client: AsyncClient,
    db_session: AsyncSession,
    gap_s: int,
    second_g: int,
):
    """Native Moonraker has no request id and re-sends a failed delta later, summed."""
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "moonraker")
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    first = await client.put(endpoint, json={"use_weight": 7})
    event = await _age_moonraker_checkpoint(db_session, spool, gap_s)
    await db_session.refresh(event)
    assert "possible_repeat" not in event.meta
    retry = await client.put(endpoint, json={"use_weight": second_g})

    assert first.status_code == retry.status_code == 200
    assert retry.json()["used_weight"] == pytest.approx(first.json()["used_weight"] + second_g)
    await db_session.refresh(event)
    assert event.meta["possible_repeat"] is True
    assert event.delta_weight_g == pytest.approx(7 + second_g)


@pytest.mark.asyncio
async def test_identical_moonraker_delta_back_to_back_is_flagged(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "moonraker")
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    await client.put(endpoint, json={"use_weight": 3})
    await client.put(endpoint, json={"use_weight": 3})

    event = await db_session.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.spool_id == spool.id)
    )
    await db_session.refresh(event)
    assert event.meta["possible_repeat"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gap_s", "second_g"),
    [
        (5, 9),  # regular sync cadence, usage grows
        (5, 3),
        (60, 2),  # long pause, less than before: not a re-sent accumulation
    ],
)
async def test_regular_moonraker_cadence_is_not_flagged(
    client: AsyncClient,
    db_session: AsyncSession,
    gap_s: int,
    second_g: int,
):
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "moonraker")
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    await client.put(endpoint, json={"use_weight": 7})
    event = await _age_moonraker_checkpoint(db_session, spool, gap_s)
    await client.put(endpoint, json={"use_weight": second_g})

    await db_session.refresh(event)
    assert "possible_repeat" not in event.meta


@pytest.mark.asyncio
async def test_compat_patch_initial_weight_alone_is_not_a_balance_check_and_clamps_used(
    client: AsyncClient,
    db_session: AsyncSession,
):
    _user, spool, device = await _seed_spool_context(db_session)
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}"
    await db_session.refresh(spool)
    used_before = spool.used_weight_g

    resized = await client.patch(endpoint, json={"initial_weight": used_before + 400})
    assert resized.status_code == 200
    event = await db_session.scalar(
        select(PresetUsageEvent)
        .where(PresetUsageEvent.spool_id == spool.id)
        .order_by(PresetUsageEvent.id.desc())
    )
    assert "balance_observed_at" not in (event.meta or {})

    weighed = await client.patch(endpoint, json={"used_weight": 10})
    assert weighed.status_code == 200
    event = await db_session.scalar(
        select(PresetUsageEvent)
        .where(PresetUsageEvent.spool_id == spool.id)
        .order_by(PresetUsageEvent.id.desc())
    )
    assert "balance_observed_at" in event.meta

    shrunk = await client.patch(endpoint, json={"initial_weight": 4})
    assert shrunk.status_code == 200
    await db_session.refresh(spool)
    assert spool.used_weight_g <= spool.initial_weight_g == 4


@pytest.mark.asyncio
async def test_inactive_happy_hare_system_does_not_enable_usage_compaction(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "happy_hare")
    system = await db_session.scalar(
        select(MaterialSystem).where(
            MaterialSystem.physical_printer_id == device.id
        )
    )
    assert system is not None
    system.active = False
    await db_session.commit()
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    first = await client.put(endpoint, json={"use_weight": 2})
    second = await client.put(endpoint, json={"use_weight": 3})

    assert first.status_code == 200
    assert second.status_code == 200
    assert "x-filamenthub-coalesced" not in first.headers
    assert "x-filamenthub-coalesced" not in second.headers
    events = list(
        (
            await db_session.execute(
                select(PresetUsageEvent).where(
                    PresetUsageEvent.spool_id == spool.id
                )
            )
        ).scalars()
    )
    assert len(events) == 2
    assert all("aggregation" not in (event.meta or {}) for event in events)


@pytest.mark.asyncio
async def test_spool_used_up_by_printer_reports_keeps_its_slot_and_asks_to_be_weighed(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """A printer's figure is an estimate, so it must not unload a spool.

    Dropping the slot at a recorded zero silently stopped all later accounting
    for a spool that was still printing; the owner is told once instead.
    """
    user, spool, device = await _seed_spool_context(db_session)
    await _set_material_system_provider(db_session, user, device, "happy_hare")
    gate_state = PresetGateState(
        user_id=user.id,
        device_id=device.id,
        gate_index=0,
        spool_id=spool.id,
        source=PresetGateStateSource.web_manual,
        source_ts=datetime.now(timezone.utc),
        is_active=True,
    )
    db_session.add(gate_state)
    await db_session.commit()
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/use"

    for _report in range(2):
        response = await client.put(endpoint, json={"use_weight": 900})
        assert response.status_code == 200

    await db_session.refresh(gate_state)
    await db_session.refresh(spool)
    assert gate_state.spool_id == spool.id
    assert spool.state != UserSpoolState.empty
    notices = list(
        await db_session.scalars(
            select(Notification).where(
                Notification.user_id == user.id,
                Notification.title == "spool_out_by_estimate",
            )
        )
    )
    assert [notice.extra_data["spool_id"] for notice in notices] == [spool.id]


async def test_spool_compat_create_defaults_to_shelf_and_rejects_empty(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """Compatibility imports create stock spools, not phantom loaded/empty spools."""
    _user, seed_spool, device = await _seed_spool_context(db_session)
    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool"

    created_response = await client.post(
        endpoint,
        json={"filament_id": seed_spool.filament_id, "initial_weight": 1000},
    )
    assert created_response.status_code == 200
    created = await db_session.get(UserSpool, created_response.json()["id"])
    assert created is not None
    assert created.state == UserSpoolState.shelf

    duplicate_response = await client.post(
        endpoint,
        json={"filament_id": seed_spool.filament_id, "initial_weight": 1000},
    )
    assert duplicate_response.status_code == 200
    assert duplicate_response.json()["id"] != created.id

    empty_response = await client.post(
        endpoint,
        json={
            "filament_id": seed_spool.filament_id,
            "initial_weight": 1000,
            "remaining_weight": 0,
        },
    )
    assert empty_response.status_code == 400


@pytest.mark.asyncio
async def test_spool_compat_gate_assignment_moves_one_physical_spool(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user, first_spool, device = await _seed_spool_context(db_session)
    second_spool = UserSpool(
        user_id=user.id,
        filament_id=first_spool.filament_id,
        initial_weight_g=1000,
        used_weight_g=0,
        state=UserSpoolState.shelf,
        source="manual",
    )
    db_session.add(second_spool)
    await db_session.commit()
    await db_session.refresh(second_spool)
    location = f"{device.name}:Gate0"

    first_response = await client.patch(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{first_spool.id}",
        json={"location": location},
    )
    assert first_response.status_code == 200

    second_response = await client.patch(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{second_spool.id}",
        json={"location": location},
    )
    assert second_response.status_code == 200
    await db_session.refresh(first_spool)
    await db_session.refresh(second_spool)
    assert first_spool.state == UserSpoolState.shelf
    assert first_spool.extra["printer_name"] == '""'
    assert first_spool.extra["mmu_gate_map"] == "-1"
    assert second_spool.state == UserSpoolState.active

    gate_spool_id = await db_session.scalar(
        select(PresetGateState.spool_id).where(
            PresetGateState.device_id == device.id,
            PresetGateState.gate_index == 0,
        )
    )
    assert gate_spool_id == second_spool.id

    shelf_response = await client.patch(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{second_spool.id}",
        json={"location": None},
    )
    assert shelf_response.status_code == 200
    await db_session.refresh(second_spool)
    assert second_spool.state == UserSpoolState.shelf
    assert second_spool.extra["printer_name"] == '""'
    assert second_spool.extra["mmu_gate_map"] == "-1"


@pytest.mark.asyncio
async def test_hh_patch_bootstraps_hostname_then_exposes_existing_gate_map(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """The one-time HH assignment pairs the endpoint without user-entered hostname."""
    user, spool, device = await _seed_spool_context(db_session)
    gate_state = PresetGateState(
        user_id=user.id,
        device_id=device.id,
        gate_index=0,
        spool_id=spool.id,
        source=PresetGateStateSource.web_manual,
        source_ts=datetime.now(timezone.utc),
        is_active=True,
    )
    # Reproduce the pre-fix data shape: the friendly label was persisted as if
    # it were Happy Hare's actual hostname.
    spool.extra = {
        "printer_name": f'"{device.name}"',
        "mmu_gate_map": "0",
    }
    db_session.add(gate_state)
    await db_session.commit()

    endpoint = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}"
    before = await client.get(endpoint)
    assert before.status_code == 200
    assert before.json()["extra"]["printer_name"] == '""'
    assert before.json()["extra"]["mmu_gate_map"] == "-1"

    paired = await client.patch(
        endpoint,
        json={
            "location": "voron @ MMU Gate:0",
            "extra": {"printer_name": '"voron"', "mmu_gate_map": "0"},
        },
    )
    assert paired.status_code == 200
    await db_session.refresh(device)
    assert device.printer_hostname == "voron"

    after = await client.get(endpoint)
    assert after.status_code == 200
    assert after.json()["extra"]["printer_name"] == '"voron"'
    assert after.json()["extra"]["mmu_gate_map"] == "0"


@pytest.mark.asyncio
def _approved_preset(**overrides) -> Preset:
    base = {
        "name": "test preset",
        "extruder_temp": 240.0,
        "bed_temp": 80.0,
        "is_official": True,
        "active": True,
        "moderation_status": PresetModerationStatus.APPROVED,
    }
    base.update(overrides)
    return Preset(**base)


def test_filament_temps_uses_representative_preset():
    """Gate map temps must come from the filament's preset, not be None."""
    filament = Filament(name="PETG X", slug="petg-x", material_type="PETG")
    filament.presets = [
        _approved_preset(extruder_temp=245.0, bed_temp=85.0, rating=4.8, usage_count=10),
        _approved_preset(extruder_temp=230.0, bed_temp=70.0, rating=3.0, usage_count=2),
    ]
    assert _filament_temps(filament) == (245.0, 85.0)


def test_filament_temps_prefers_official_over_user_preset():
    filament = Filament(name="PLA Y", slug="pla-y", material_type="PLA")
    filament.presets = [
        _approved_preset(is_official=False, extruder_temp=200.0, bed_temp=55.0, rating=5.0),
        _approved_preset(is_official=True, extruder_temp=215.0, bed_temp=60.0, rating=4.0),
    ]
    assert _filament_temps(filament) == (215.0, 60.0)


def test_filament_temps_falls_back_to_typical_catalog_values(monkeypatch):
    """No preset → the catalog's typical values, so Happy Hare never receives None."""
    catalog_says(monkeypatch, PETG=(240.0, 80.0))
    filament = Filament(name="PETG Z", slug="petg-z", material_type="PETG")
    filament.presets = []
    assert _filament_temps(filament) == (240.0, 80.0)


def test_a_preset_temperature_left_to_the_orca_parent_is_not_sent_as_200(monkeypatch):
    """The 200 °C stand-in of a recovered Orca child must not heat a PETG gate."""
    catalog_says(monkeypatch, PETG=(240.0, 80.0))
    filament = Filament(name="PETG U", slug="petg-u", material_type="PETG")
    filament.presets = [
        _approved_preset(
            extruder_temp=200.0,
            bed_temp=75.0,
            orcaslicer_settings={
                "fhub_inherited_temperatures": {"extruder_temp": 200.0},
                "hot_plate_temp": ["75"],
            },
        )
    ]
    assert _filament_temps(filament) == (240.0, 75.0)


def test_filament_temps_prefer_the_filaments_own_published_range(monkeypatch):
    catalog_says(monkeypatch, PETG=(240.0, 80.0))
    filament = Filament(
        name="PETG V",
        slug="petg-v",
        material_type="PETG",
        recommended_nozzle_temp_min=225,
        recommended_nozzle_temp_max=245,
        recommended_bed_temp_min=70,
    )
    filament.presets = []
    assert _filament_temps(filament) == (235.0, 70.0)


def test_filament_temps_ignores_unapproved_and_inactive_presets(monkeypatch):
    catalog_says(monkeypatch, PLA=(215.0, 60.0))
    filament = Filament(name="PLA W", slug="pla-w", material_type="PLA")
    filament.presets = [
        _approved_preset(moderation_status=PresetModerationStatus.PENDING, extruder_temp=999.0),
        _approved_preset(active=False, extruder_temp=999.0),
    ]
    # All candidates filtered out → typical catalog values for PLA.
    assert _filament_temps(filament) == (215.0, 60.0)


def test_filament_payload_never_emits_none_temps():
    """The Spoolman payload fields HH parses with int() must be numeric."""
    filament = Filament(name="ABS Q", slug="abs-q", material_type="ABS")
    filament.presets = []
    payload = _filament_payload(filament, fallback_id=1)
    assert payload["settings_extruder_temp"] is not None
    assert payload["settings_bed_temp"] is not None


def _spool_for_payload(filament: Filament) -> UserSpool:
    return UserSpool(
        id=2,
        filament=filament,
        initial_weight_g=1000.0,
        used_weight_g=100.0,
        state=UserSpoolState.active,
    )


def test_spool_payload_uses_gate_bound_preset_temp():
    """A preset bound to the gate must drive the gate-map temperatures."""
    filament = Filament(name="PETG G", slug="petg-g", material_type="PETG")
    filament.presets = []
    spool = _spool_for_payload(filament)
    gate_preset = _approved_preset(extruder_temp=250.0, bed_temp=90.0)
    location_map = {2: "Voron @ MMU Gate:4"}
    gate_meta_map = {2: ("Voron", 4, "voron", gate_preset)}

    payload = _to_spool_payload(spool, location_map, gate_meta_map)
    assert payload["filament"]["settings_extruder_temp"] == 250.0
    assert payload["filament"]["settings_bed_temp"] == 90.0


def test_spool_payload_gate_without_preset_uses_material_default(monkeypatch):
    """Gate with a spool but no bound preset → typical material values, not the
    filament's representative preset."""
    catalog_says(monkeypatch, PETG=(240.0, 80.0))
    filament = Filament(name="PETG H", slug="petg-h", material_type="PETG")
    filament.presets = [_approved_preset(extruder_temp=999.0, bed_temp=999.0)]
    spool = _spool_for_payload(filament)
    location_map = {2: "Voron @ MMU Gate:4"}
    gate_meta_map = {2: ("Voron", 4, "voron", None)}

    payload = _to_spool_payload(spool, location_map, gate_meta_map)
    assert payload["filament"]["settings_extruder_temp"] == 240.0
    assert payload["filament"]["settings_bed_temp"] == 80.0


def test_spool_payload_never_uses_display_name_as_hh_printer_name():
    """A friendly device label cannot be used as Happy Hare's hostname."""
    filament = Filament(name="PLA Pairing", slug="pla-pairing", material_type="PLA")
    filament.presets = []
    spool = _spool_for_payload(filament)
    spool.extra = {"printer_name": '"Living Room Voron"', "mmu_gate_map": "3"}
    location_map = {2: "Living Room Voron @ MMU Gate:3"}
    gate_meta_map = {2: ("Living Room Voron", 3, "", None)}

    payload = _to_spool_payload(spool, location_map, gate_meta_map)

    assert payload["extra"]["printer_name"] == '""'
    assert payload["extra"]["mmu_gate_map"] == "-1"


def test_spool_payload_uses_authoritative_hh_hostname_after_pairing():
    filament = Filament(name="PLA Paired", slug="pla-paired", material_type="PLA")
    filament.presets = []
    spool = _spool_for_payload(filament)
    spool.extra = {"printer_name": '"Living Room Voron"', "mmu_gate_map": "3"}
    location_map = {2: "Living Room Voron @ MMU Gate:3"}
    gate_meta_map = {2: ("Living Room Voron", 3, "voron", None)}

    payload = _to_spool_payload(spool, location_map, gate_meta_map)

    assert payload["extra"]["printer_name"] == '"voron"'
    assert payload["extra"]["mmu_gate_map"] == "3"


def test_spool_payload_ungated_uses_representative_preset():
    """A spool not on any gate falls back to the filament's representative preset."""
    filament = Filament(name="PETG I", slug="petg-i", material_type="PETG")
    filament.presets = [_approved_preset(extruder_temp=248.0, bed_temp=88.0)]
    spool = _spool_for_payload(filament)

    payload = _to_spool_payload(spool, {}, {})
    assert payload["filament"]["settings_extruder_temp"] == 248.0
    assert payload["filament"]["settings_bed_temp"] == 88.0


async def _second_device(db: AsyncSession, user: User, name: str, api_key: str) -> UserPrinterDevice:
    device = UserPrinterDevice(
        user=user,
        name=name,
        device_fingerprint=f"fp-{api_key}",
        api_key=api_key,
        supports_hh=True,
    )
    db.add(device)
    await db.commit()
    await db.refresh(device)
    return device


@pytest.mark.asyncio
async def test_location_binds_to_the_key_not_to_the_reported_name(
    client: AsyncClient, db_session: AsyncSession
):
    """A stock Voron calls itself "voron"; the key decides which card it is."""
    user, spool, reporting = await _seed_spool_context(db_session)
    other = await _second_device(db_session, user, "Larec", "other_device_api_key")
    other.printer_hostname = "voron"
    await db_session.commit()

    response = await client.patch(
        f"/api/v1/spool_compat/{reporting.api_key}/v1/spool/{spool.id}",
        json={"location": "voron @ MMU Gate:4"},
    )
    assert response.status_code == 200

    await db_session.refresh(reporting)
    await db_session.refresh(other)
    assert reporting.printer_hostname == "voron"
    assert other.printer_hostname is None

    state = (
        await db_session.execute(
            select(PresetGateState).where(PresetGateState.spool_id == spool.id)
        )
    ).scalars().one()
    assert state.device_id == reporting.id


@pytest.mark.asyncio
async def test_two_printers_sharing_a_hostname_each_keep_their_own_card(
    client: AsyncClient, db_session: AsyncSession
):
    """A farm of Vorons all answer to "voron" and must not collide."""
    user, spool, first = await _seed_spool_context(db_session)
    second = await _second_device(db_session, user, "Voron 2.4 350", "second_voron_api_key")
    second_spool = UserSpool(
        user=user,
        filament_id=spool.filament_id,
        initial_weight_g=1000.0,
        used_weight_g=0.0,
        state=UserSpoolState.active,
        source="manual",
    )
    db_session.add(second_spool)
    await db_session.commit()
    await db_session.refresh(second_spool)

    first_response = await client.patch(
        f"/api/v1/spool_compat/{first.api_key}/v1/spool/{spool.id}",
        json={"location": "voron @ MMU Gate:0"},
    )
    second_response = await client.patch(
        f"/api/v1/spool_compat/{second.api_key}/v1/spool/{second_spool.id}",
        json={"location": "voron @ MMU Gate:0"},
    )
    assert first_response.status_code == 200
    assert second_response.status_code == 200

    states = (
        await db_session.execute(
            select(PresetGateState).where(PresetGateState.user_id == user.id)
        )
    ).scalars().all()
    by_spool = {state.spool_id: state.device_id for state in states}
    assert by_spool[spool.id] == first.id
    assert by_spool[second_spool.id] == second.id


@pytest.mark.asyncio
async def test_absurd_gate_number_is_refused_instead_of_breaking(
    client: AsyncClient, db_session: AsyncSession
):
    """A client sending nonsense must not cost a worker or a table."""
    from app.models.material_system import MaterialSlot

    _, spool, device = await _seed_spool_context(db_session)

    response = await client.patch(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}",
        json={"location": "voron @ MMU Gate:99999999999"},
    )
    assert response.status_code == 400

    slots = (
        await db_session.execute(select(func.count(MaterialSlot.id)))
    ).scalar_one()
    assert slots == 0


@pytest.mark.asyncio
async def test_a_reported_gate_never_grows_more_slots_than_a_feed_can_have(
    client: AsyncClient, db_session: AsyncSession
):
    from app.models.material_system import MaterialSlot
    from app.services.material_contract_service import MAX_GATE_INDEX

    _, spool, device = await _seed_spool_context(db_session)

    response = await client.patch(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}",
        json={"location": f"voron @ MMU Gate:{MAX_GATE_INDEX}"},
    )
    assert response.status_code == 200

    slots = (
        await db_session.execute(select(func.count(MaterialSlot.id)))
    ).scalar_one()
    assert slots == MAX_GATE_INDEX + 1


@pytest.mark.asyncio
async def test_printer_settings_cannot_hand_a_hostname_to_a_second_card(
    client: AsyncClient, db_session: AsyncSession
):
    """The rule has to hold from the settings screen too, not only from reports."""
    from app.core.security import create_access_token
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_TERMS_VERSION,
    )

    user, _, first = await _seed_spool_context(db_session)
    first.printer_hostname = "voron"
    user.terms_version_accepted = CURRENT_TERMS_VERSION
    user.personal_data_consent_version = CURRENT_PERSONAL_DATA_CONSENT_VERSION
    second = await _second_device(db_session, user, "Larec", "settings_screen_api_key")
    await db_session.commit()

    client.headers["Authorization"] = f"Bearer {create_access_token({'sub': user.email})}"
    response = await client.patch(
        f"/api/v1/devices/{second.id}",
        json={"printer_hostname": "voron"},
    )
    assert response.status_code == 200

    await db_session.refresh(first)
    await db_session.refresh(second)
    assert second.printer_hostname == "voron"
    assert first.printer_hostname is None


@pytest.mark.asyncio
async def test_the_database_refuses_two_cards_holding_one_hostname(
    db_session: AsyncSession,
):
    """The rule survives a path that forgets it, because the schema holds it."""
    from sqlalchemy.exc import IntegrityError

    user, _, first = await _seed_spool_context(db_session)
    first.printer_hostname = "voron"
    second = await _second_device(db_session, user, "Larec", "constraint_probe_api_key")
    await db_session.commit()

    second.printer_hostname = "voron"
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_unpaired_cards_do_not_collide_on_an_empty_hostname(
    db_session: AsyncSession,
):
    """Most cards have no hostname at all and must stay independent."""
    user, _, first = await _seed_spool_context(db_session)
    assert first.printer_hostname is None
    second = await _second_device(db_session, user, "Second", "empty_hostname_api_key")

    assert second.printer_hostname is None
    await db_session.commit()


@pytest.mark.asyncio
async def test_spoolman_tag_api_and_happy_hare_extra_share_one_binding(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    _, spool, device = await _seed_spool_context(db_session)

    linked = await client.post(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/tag",
        json={"uid": "04:a1-b2:c3", "format": "NTAG-215"},
    )
    assert linked.status_code == 201
    assert linked.json() == {"uid": "04A1B2C3", "format": "ntag-215"}

    by_tag = await client.get(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool?tag=04A1B2C3"
    )
    assert by_tag.status_code == 200
    assert len(by_tag.json()) == 1
    assert by_tag.json()[0]["id"] == spool.id
    assert by_tag.json()[0]["tags"] == [
        {"uid": "04A1B2C3", "format": "ntag-215"}
    ]
    assert json.loads(by_tag.json()[0]["extra"]["rfid_tag"]) == "04A1B2C3"

    updated_by_hh = await client.patch(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}",
        json={"extra": {"rfid_tag": json.dumps("01020304, AABBCCDD")}},
    )
    assert updated_by_hh.status_code == 200
    assert [tag["uid"] for tag in updated_by_hh.json()["tags"]] == [
        "01020304",
        "AABBCCDD",
    ]

    old_tag = await client.get(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool?tag=04A1B2C3"
    )
    assert old_tag.status_code == 200
    assert old_tag.json() == []


@pytest.mark.asyncio
async def test_spoolman_tag_conflict_does_not_reassign_existing_tag(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user, first, device = await _seed_spool_context(db_session)
    second = UserSpool(
        user_id=user.id,
        initial_weight_g=1000.0,
        source="manual",
    )
    db_session.add(second)
    await db_session.commit()
    await db_session.refresh(second)
    api_key = device.api_key
    first_id = first.id
    second_id = second.id

    initial = await client.post(
        f"/api/v1/spool_compat/{api_key}/v1/spool/{first_id}/tag",
        json={"uid": "AABBCCDD"},
    )
    conflict = await client.post(
        f"/api/v1/spool_compat/{api_key}/v1/spool/{second_id}/tag",
        json={"uid": "aa-bb-cc-dd"},
    )
    resolved = await client.get(
        f"/api/v1/spool_compat/{api_key}/v1/spool?tag=AABBCCDD"
    )

    assert initial.status_code == 201
    assert conflict.status_code == 409
    assert conflict.json()["spool_id"] == first_id
    assert [item["id"] for item in resolved.json()] == [first_id]


@pytest.mark.asyncio
async def test_tag_scan_is_read_only_for_known_and_unknown_uids(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    _, spool, device = await _seed_spool_context(db_session)
    linked = await client.post(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}/tag",
        json={"uid": "01020304"},
    )
    assert linked.status_code == 201

    known = await client.post(
        f"/api/v1/spool_compat/{device.api_key}/v1/tag/scan",
        json={"uid": "01:02:03:04", "reader_id": "edge-reader-1"},
    )
    unknown = await client.post(
        f"/api/v1/spool_compat/{device.api_key}/v1/tag/scan",
        json={"uid": "DEADBEEF", "reader_id": "edge-reader-1"},
    )
    all_spools = await client.get(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool?allow_archived=true"
    )

    assert known.status_code == 200
    assert known.json()["matched_spool_id"] == spool.id
    assert known.json()["spool"]["id"] == spool.id
    assert unknown.status_code == 200
    assert unknown.json()["matched_spool_id"] is None
    assert "spool" not in unknown.json()
    assert [item["id"] for item in all_spools.json()] == [spool.id]


@pytest.mark.asyncio
async def test_tag_filter_rejects_invalid_uid_instead_of_ignoring_it(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    _, _, device = await _seed_spool_context(db_session)

    invalid = await client.get(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool?tag=not-a-uid"
    )
    unknown = await client.get(
        f"/api/v1/spool_compat/{device.api_key}/v1/spool?tag=DEADBEEF"
    )

    assert invalid.status_code == 400
    assert unknown.status_code == 200
    assert unknown.json() == []


@pytest.mark.asyncio
async def test_moonraker_checkpoint_is_not_reused_across_a_weighing(
    client: AsyncClient,
    db_session: AsyncSession,
):
    from app.services.spool_usage_service import revert_spool_usage

    user, spool, device = await _seed_spool_context(db_session)
    spool.empty_spool_weight_g = 0
    await db_session.commit()
    await _set_material_system_provider(db_session, user, device, "moonraker")
    base = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}"

    await client.put(f"{base}/use", json={"use_weight": 5})
    measured = await client.put(f"{base}/measure", json={"weight": 880})
    after = await client.put(f"{base}/use", json={"use_weight": 3})

    assert measured.status_code == after.status_code == 200
    # Same Spoolman spool shape as a plain GET, including after a split.
    plain = await client.get(base)
    assert set(after.json()) == set(plain.json())
    assert after.json()["used_weight"] == pytest.approx(123)
    reports = list(await db_session.scalars(
        select(PresetUsageEvent)
        .where(
            PresetUsageEvent.spool_id == spool.id,
            PresetUsageEvent.event_type == "printer_report",
        )
        .order_by(PresetUsageEvent.id)
    ))
    assert [r.delta_weight_g for r in reports] == [pytest.approx(5), pytest.approx(3)]
    await revert_spool_usage(
        db_session, user_id=user.id, spool_id=spool.id, event_id=reports[0].id
    )
    await db_session.refresh(spool)
    assert spool.used_weight_g == pytest.approx(118)


@pytest.mark.asyncio
async def test_compat_patch_stating_a_remainder_on_an_empty_spool_puts_it_on_the_shelf(
    client: AsyncClient,
    db_session: AsyncSession,
):
    from app.schemas.spool import SpoolUpdateRequest
    from app.services.spool_service import update_spool

    user, spool, device = await _seed_spool_context(db_session)
    spool.state = UserSpoolState.empty
    spool.used_weight_g = spool.initial_weight_g
    spool.empty_spool_weight_g = 0
    await db_session.commit()
    base = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}"

    untouched = await client.patch(base, json={"extra": {"note": "x"}})
    assert untouched.status_code == 200
    assert untouched.json()["archived"] is True

    restored = await client.patch(base, json={"remaining_weight": 400})
    assert restored.status_code == 200
    assert restored.json()["archived"] is False
    assert restored.json()["remaining_weight"] == pytest.approx(400)

    await update_spool(db_session, user, spool.id, SpoolUpdateRequest(comment="edited"))
    await db_session.refresh(spool)
    assert spool.state == UserSpoolState.shelf
    assert spool.remaining_weight_g == pytest.approx(400)


@pytest.mark.asyncio
async def test_compat_measure_on_an_empty_spool_puts_it_on_the_shelf(
    client: AsyncClient,
    db_session: AsyncSession,
):
    _user, spool, device = await _seed_spool_context(db_session)
    spool.state = UserSpoolState.empty
    spool.used_weight_g = spool.initial_weight_g
    spool.empty_spool_weight_g = 0
    await db_session.commit()
    base = f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool.id}"

    response = await client.put(f"{base}/measure", json={"weight": 300})

    assert response.status_code == 200
    assert response.json()["archived"] is False
    assert response.json()["remaining_weight"] == pytest.approx(300)
    await db_session.refresh(spool)
    assert spool.state == UserSpoolState.shelf


@pytest.mark.asyncio
async def test_compat_delete_loses_a_race_with_a_reservation_as_a_conflict(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.models.crm import CrmOrder, CrmOrderSpoolReservation

    user, spool, device = await _seed_spool_context(db_session)
    order = CrmOrder(user_id=user.id, number="ORD-1", title="Order", currency="RUB", total=0)
    db_session.add(order)
    await db_session.flush()
    db_session.add(
        CrmOrderSpoolReservation(
            order_id=order.id, user_id=user.id, spool_id=spool.id,
            material_line_key="line-1", weight_g=50.0,
        )
    )
    await db_session.commit()
    spool_id = spool.id

    async def not_yet_reserved(_db, _spool_id):
        return False

    monkeypatch.setattr(
        "app.api.v1.endpoints.spool_compat.spool_has_reservations", not_yet_reserved
    )
    # SQLite only enforces the RESTRICT foreign key on request.
    await db_session.execute(text("PRAGMA foreign_keys=ON"))
    try:
        response = await client.delete(
            f"/api/v1/spool_compat/{device.api_key}/v1/spool/{spool_id}"
        )
    finally:
        await db_session.execute(text("PRAGMA foreign_keys=OFF"))

    assert response.status_code == 409
    assert "message" in response.json()
    assert await db_session.get(UserSpool, spool_id) is not None
