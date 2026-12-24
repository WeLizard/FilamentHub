"""End-to-end API tests for the CRM-lite quote-to-order lifecycle."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.field_encryption import decrypt_field
from app.models.crm import CrmQuote, CrmQuoteStatus, CrmQuoteVersion
from app.models.shared_quote import SharedQuote
from app.models.user_spool import UserSpool, UserSpoolState
from app.services import subscription_service


@pytest.fixture(autouse=True)
def restore_subscription_settings_cache():
    original = dict(subscription_service._settings_cache)
    yield
    subscription_service._settings_cache.clear()
    subscription_service._settings_cache.update(original)


def quote_payload() -> dict:
    return {
        "title": "Корпус датчика",
        "currency": "RUB",
        "valid_until": "2026-07-26",
        "new_customer": {
            "name": "ООО Тестовая мастерская",
            "email": "buyer@example.com",
            "phone": "+7 999 000-00-00",
        },
        "seller_snapshot": {"name": "Студия печати"},
        "customer_snapshot": {},
        "calculation_snapshot": {"source": "gcode", "cost_total": 2500},
        "payment_terms": "50% предоплата",
        "disclaimer_mode": "not_offer",
        "tax_total": 0,
        "html_content": "<html><body><h1>{{CRM_QUOTE_NUMBER}}</h1></body></html>",
        "lines": [
            {
                "title": "Корпус",
                "details": ["PETG", "Вес: 120 г"],
                "quantity": 2,
                "unit": "pcs",
                "unit_price": 1250,
                "source_data": {"job_key": "job-1"},
            }
        ],
    }


@pytest.mark.asyncio
async def test_draft_quote_edit_creates_immutable_version_and_guards_stale_or_non_draft_writes(
    auth_client,
    db_session: AsyncSession,
) -> None:
    await subscription_service.set_paywall_enforced(db_session, False)
    created = await auth_client.post("/api/v1/crm/quotes", json=quote_payload())
    assert created.status_code == 201, created.text
    original = created.json()
    quote_id = original["id"]
    first_version = original["current_version"]

    edit_payload = {
        "expected_version_number": 1,
        "title": "Corrected quote title",
        "valid_until": "2026-08-15",
        "source_history_id": first_version["source_history_id"],
        "seller_snapshot": first_version["seller_snapshot"],
        "customer_snapshot": first_version["customer_snapshot"],
        "calculation_snapshot": first_version["calculation_snapshot"],
        "payment_terms": first_version["payment_terms"],
        "disclaimer_mode": "not_offer",
        "tax_total": 200,
        "html_content": "<html><body>Edited document</body></html>",
        "lines": [
            {
                "title": "Corrected line",
                "details": first_version["lines"][0]["details"],
                "quantity": 1.5,
                "unit": first_version["lines"][0]["unit"],
                "unit_price": 1000.11,
                "source_data": first_version["lines"][0]["source_data"],
            },
            {
                "title": "Second line",
                "details": [],
                "quantity": 2,
                "unit": "pcs",
                "unit_price": 10.005,
                "source_data": None,
            },
        ],
    }
    saved_response = await auth_client.put(f"/api/v1/crm/quotes/{quote_id}/draft", json=edit_payload)
    assert saved_response.status_code == 201, saved_response.text
    saved = saved_response.json()
    assert saved["status"] == "draft"
    assert saved["title"] == "Corrected quote title"
    assert saved["valid_until"] == "2026-08-15"
    assert saved["current_version"]["version_number"] == 2
    assert saved["current_version"]["subtotal"] == 1520.19
    assert saved["current_version"]["tax_total"] == 200
    assert saved["current_version"]["grand_total"] == 1720.19
    assert saved["current_version"]["lines"][0]["quantity"] == 1.5
    assert [line["total_price"] for line in saved["current_version"]["lines"]] == [1500.17, 20.02]
    assert saved["versions"][0]["html_content"] == first_version["html_content"]
    assert saved["versions"][0]["lines"][0]["details"] == first_version["lines"][0]["details"]

    stale_payload = {**edit_payload, "expected_version_number": 1}
    stale_response = await auth_client.put(f"/api/v1/crm/quotes/{quote_id}/draft", json=stale_payload)
    assert stale_response.status_code == 409
    assert stale_response.json()["detail"]["code"] == "ERR_CRM_QUOTE_DRAFT_CHANGED"

    sent_response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote_id}/status", json={"status": "sent"}
    )
    assert sent_response.status_code == 200, sent_response.text
    non_draft_response = await auth_client.put(
        f"/api/v1/crm/quotes/{quote_id}/draft",
        json={**edit_payload, "expected_version_number": 2},
    )
    assert non_draft_response.status_code == 409
    assert non_draft_response.json()["detail"]["code"] == "ERR_CRM_QUOTE_DRAFT_CHANGED"
    unchanged = (await auth_client.get(f"/api/v1/crm/quotes/{quote_id}")).json()
    assert unchanged["current_version"]["version_number"] == 2
    assert len(unchanged["versions"]) == 2


@pytest.mark.asyncio
async def test_order_reservation_reduces_preflight_stock_until_production_starts(
    auth_client,
    auth_user,
    db_session: AsyncSession,
) -> None:
    """A planning hold protects stock without becoming irreversible consumption."""
    await subscription_service.set_paywall_enforced(db_session, False)
    spool = UserSpool(
        user_id=auth_user.id,
        initial_weight_g=100,
        used_weight_g=0,
        state=UserSpoolState.active,
        source="manual",
    )
    db_session.add(spool)
    await db_session.commit()
    await db_session.refresh(spool)

    payload = quote_payload()
    payload["calculation_snapshot"] = {
        "operational_preflight": {
            "request": {
                "safety_buffer_percent": 0,
                "lines": [
                    {
                        "line_id": "tool-0",
                        "label": "PLA black",
                        "weight_g": 80,
                        "spool_ids": [spool.id],
                    }
                ],
            },
            "result": {
                "lines": [
                    {
                        "line_id": "tool-0",
                        "required_base_g": 80,
                        "required_planned_g": 80,
                        "allocations": [
                            {"spool_id": spool.id, "planned_coverage_g": 80}
                        ],
                    }
                ]
            },
        }
    }
    quote_response = await auth_client.post("/api/v1/crm/quotes", json=payload)
    assert quote_response.status_code == 201, quote_response.text
    accepted_response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote_response.json()['id']}/status",
        json={"status": "accepted"},
    )
    assert accepted_response.status_code == 200, accepted_response.text
    order = accepted_response.json()["order"]
    assert order["material_requirements"] == [
        {
            "line_id": "tool-0",
            "label": "PLA black",
            "filament_id": None,
            "required_base_g": 80.0,
            "required_planned_g": 80.0,
            "suggested_spool_ids": [spool.id],
            "suggested_allocations": [{"spool_id": spool.id, "weight_g": 80.0}],
        }
    ]

    unknown_line_response = await auth_client.put(
        f"/api/v1/crm/orders/{order['id']}/reservations",
        json={
            "items": [
                {
                    "material_line_key": "invented-line",
                    "spool_id": spool.id,
                    "weight_g": 10,
                }
            ]
        },
    )
    assert unknown_line_response.status_code == 409
    assert (
        unknown_line_response.json()["detail"]["code"]
        == "ERR_CRM_SPOOL_RESERVATION_MATERIAL_MISMATCH"
    )

    reserve_response = await auth_client.put(
        f"/api/v1/crm/orders/{order['id']}/reservations",
        json={
            "items": [
                {
                    "material_line_key": "tool-0",
                    "material_label": "PLA black",
                    "spool_id": spool.id,
                    "weight_g": 80,
                }
            ]
        },
    )
    assert reserve_response.status_code == 200, reserve_response.text
    assert reserve_response.json()["spool_reservations"][0]["weight_g"] == 80

    preflight_response = await auth_client.post(
        "/api/v1/calculator/preflight",
        json={
            "safety_buffer_percent": 0,
            "lines": [{"line_id": "next-job", "weight_g": 50, "spool_ids": [spool.id]}],
        },
    )
    assert preflight_response.status_code == 200, preflight_response.text
    preflight_line = preflight_response.json()["lines"][0]
    assert preflight_line["selected_remaining_g"] == 20
    assert preflight_line["shortfall_base_g"] == 30
    assert preflight_line["allocations"][0]["reserved_elsewhere_g"] == 80

    overbook_response = await auth_client.put(
        f"/api/v1/crm/orders/{order['id']}/reservations",
        json={
            "items": [
                {
                    "material_line_key": "tool-0",
                    "spool_id": spool.id,
                    "weight_g": 101,
                }
            ]
        },
    )
    assert overbook_response.status_code == 409
    assert (
        overbook_response.json()["detail"]["code"]
        == "ERR_CRM_SPOOL_RESERVATION_EXCEEDS_AVAILABLE"
    )

    production_response = await auth_client.patch(
        f"/api/v1/crm/orders/{order['id']}",
        json={"status": "in_production"},
    )
    assert production_response.status_code == 200, production_response.text
    assert production_response.json()["spool_reservations"] == []

    released_preflight = await auth_client.post(
        "/api/v1/calculator/preflight",
        json={
            "safety_buffer_percent": 0,
            "lines": [{"line_id": "after-release", "weight_g": 50, "spool_ids": [spool.id]}],
        },
    )
    assert released_preflight.status_code == 200, released_preflight.text
    assert released_preflight.json()["lines"][0]["selected_remaining_g"] == 100
    await db_session.refresh(spool)
    assert spool.used_weight_g == 0


@pytest.mark.asyncio
async def test_another_workspace_cannot_reach_this_one(
    auth_client,
    db_session: AsyncSession,
) -> None:
    """A quote and its customer belong to one workspace only.

    The CRM holds prices and encrypted customer details, and every endpoint
    filters by owner in its own loader. One shared helper losing that filter
    would open the whole workspace, so the boundary is checked from outside.
    """
    from app.core.security import create_access_token
    from app.models.user import User
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_TERMS_VERSION,
    )

    await subscription_service.set_paywall_enforced(db_session, False)

    quote = (await auth_client.post("/api/v1/crm/quotes", json=quote_payload())).json()
    customer_id = quote["customer"]["id"]
    booked = await auth_client.post(
        "/api/v1/crm/orders",
        json={"title": "Партия", "currency": "RUB", "total": 100, "customer_id": customer_id},
    )
    assert booked.status_code == 201, booked.text
    order_url = f"/api/v1/crm/orders/{booked.json()['id']}"

    stranger = User(
        email="crm-stranger@example.com",
        username="crm_stranger",
        password_hash="not-used-in-this-test",
        active=True,
        email_verified=True,
        # Without the accepted documents the legal gate answers 403 first, and
        # the ownership check below would never be reached.
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    )
    db_session.add(stranger)
    await db_session.commit()

    # auth_client is the shared client object: swapping the header is what makes
    # the next call come from somebody else. Restored below on purpose.
    owner_auth = auth_client.headers["Authorization"]
    auth_client.headers["Authorization"] = (
        f"Bearer {create_access_token({'sub': stranger.email})}"
    )

    assert (await auth_client.get(f"/api/v1/crm/quotes/{quote['id']}")).status_code == 404
    assert (
        await auth_client.patch(
            f"/api/v1/crm/quotes/{quote['id']}", json={"payment_terms": "предоплата 100%"}
        )
    ).status_code == 404
    assert (
        await auth_client.patch(
            f"/api/v1/crm/customers/{customer_id}", json={"name": "Чужое имя"}
        )
    ).status_code == 404
    assert (await auth_client.patch(order_url, json={"status": "cancelled"})).status_code == 404
    assert (await auth_client.put(f"{order_url}/reservations", json={"items": []})).status_code == 404
    assert (await auth_client.get("/api/v1/crm/quotes")).json()["items"] == []
    assert (await auth_client.get("/api/v1/crm/orders")).json()["items"] == []
    assert (await auth_client.get("/api/v1/crm/customers")).json()["items"] == []

    # The owner still sees it: otherwise the 404s above would prove nothing but
    # a broken token.
    auth_client.headers["Authorization"] = owner_auth
    assert (await auth_client.get(f"/api/v1/crm/quotes/{quote['id']}")).status_code == 200
    owned = await auth_client.patch(order_url, json={"status": "planned"})
    assert owned.status_code == 200, owned.text


@pytest.mark.asyncio
async def test_quote_acceptance_creates_order_and_preserves_version(
    auth_client,
    db_session: AsyncSession,
) -> None:
    await subscription_service.set_paywall_enforced(db_session, False)

    create_response = await auth_client.post("/api/v1/crm/quotes", json=quote_payload())
    assert create_response.status_code == 201, create_response.text
    quote = create_response.json()
    quote_id = quote["id"]
    assert quote["status"] == "draft"
    assert quote["customer"]["name"] == "ООО Тестовая мастерская"
    assert quote["current_version"]["version_number"] == 1
    assert quote["current_version"]["grand_total"] == 2500.0
    assert quote["current_version"]["lines"][0]["details"] == ["PETG", "Вес: 120 г"]

    sent_response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote_id}/status", json={"status": "sent"}
    )
    assert sent_response.status_code == 200, sent_response.text
    assert sent_response.json()["status"] == "sent"

    pending_summary = (await auth_client.get("/api/v1/crm/summary")).json()
    assert pending_summary["amount_awaiting_decision"] == {"RUB": 2500.0}

    share_response = await auth_client.post(f"/api/v1/crm/quotes/{quote_id}/share")
    assert share_response.status_code == 200, share_response.text
    shared = await db_session.scalar(
        select(SharedQuote).where(SharedQuote.uuid == share_response.json()["uuid"])
    )
    assert shared is not None
    published = decrypt_field(shared.html_content)
    assert quote["number"] in published
    assert "{{CRM_QUOTE_NUMBER}}" not in published

    accepted_response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote_id}/status", json={"status": "accepted"}
    )
    assert accepted_response.status_code == 200, accepted_response.text
    accepted = accepted_response.json()
    assert accepted["status"] == "accepted"
    assert accepted["order"]["status"] == "new"
    assert accepted["order"]["total"] == 2500.0
    assert accepted["order"]["number"].startswith("ЗК-")

    orders_response = await auth_client.get("/api/v1/crm/orders")
    assert orders_response.status_code == 200
    assert orders_response.json()["total"] == 1

    summary_response = await auth_client.get("/api/v1/crm/summary")
    assert summary_response.status_code == 200
    summary = summary_response.json()
    assert summary["customers_total"] == 1
    assert summary["quotes_accepted"] == 1
    assert summary["orders_active"] == 1
    assert summary["accepted_amount"] == {}  # a new order is not yet planned work


@pytest.mark.asyncio
async def test_new_version_reopens_sent_quote_but_accepted_quote_is_locked(
    auth_client,
    db_session: AsyncSession,
) -> None:
    await subscription_service.set_paywall_enforced(db_session, False)
    quote = (await auth_client.post("/api/v1/crm/quotes", json=quote_payload())).json()
    quote_id = quote["id"]
    await auth_client.post(f"/api/v1/crm/quotes/{quote_id}/status", json={"status": "sent"})

    version_payload = {
        key: value
        for key, value in quote_payload().items()
        if key
        in {
            "seller_snapshot",
            "customer_snapshot",
            "calculation_snapshot",
            "payment_terms",
            "disclaimer_mode",
            "tax_total",
            "html_content",
            "lines",
        }
    }
    version_payload["lines"][0]["unit_price"] = 1400
    version_response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote_id}/versions", json=version_payload
    )
    assert version_response.status_code == 201, version_response.text
    revised = version_response.json()
    assert revised["status"] == "draft"
    assert revised["current_version"]["version_number"] == 2
    assert revised["current_version"]["grand_total"] == 2800.0
    assert len(revised["versions"]) == 2

    await auth_client.post(f"/api/v1/crm/quotes/{quote_id}/status", json={"status": "accepted"})
    locked_response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote_id}/versions", json=version_payload
    )
    assert locked_response.status_code == 409
    assert locked_response.json()["detail"]["code"] == "ERR_CRM_QUOTE_LOCKED"


@pytest.mark.asyncio
async def test_invalid_quote_transition_is_rejected(
    auth_client,
    db_session: AsyncSession,
) -> None:
    await subscription_service.set_paywall_enforced(db_session, False)
    quote = (await auth_client.post("/api/v1/crm/quotes", json=quote_payload())).json()

    response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote['id']}/status", json={"status": "expired"}
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "ERR_CRM_INVALID_STATUS_TRANSITION"


@pytest.mark.asyncio
async def test_an_unreadable_quote_cannot_change_before_recovery(
    auth_client,
    db_session: AsyncSession,
) -> None:
    await subscription_service.set_paywall_enforced(db_session, False)
    quote = (await auth_client.post("/api/v1/crm/quotes", json=quote_payload())).json()
    version = await db_session.scalar(
        select(CrmQuoteVersion).where(CrmQuoteVersion.quote_id == quote["id"])
    )
    assert version is not None
    version.html_content = "fh1:not-a-real-token"
    await db_session.commit()

    response = await auth_client.post(
        f"/api/v1/crm/quotes/{quote['id']}/status",
        json={"status": "sent"},
    )

    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "ERR_PROTECTED_DATA_UNREADABLE"
    db_session.expire_all()
    stored = await db_session.get(CrmQuote, quote["id"])
    assert stored is not None
    assert stored.status == CrmQuoteStatus.DRAFT


@pytest.mark.asyncio
async def test_customer_details_are_unreadable_in_the_database(
    auth_client, db_session: AsyncSession
):
    """A leaked dump must not hand over the contacts a person keeps here."""
    from app.models.crm import CrmCustomer

    await subscription_service.set_paywall_enforced(db_session, False)

    created = await auth_client.post(
        "/api/v1/crm/customers",
        json={
            "name": "ООО «Ромашка»",
            "contact_name": "Иван Петров",
            "email": "ivan@romashka.example",
            "phone": "+7 900 000-00-00",
            "inn": "7701234567",
            "address": "Москва, ул. Ленина, 1",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "ООО «Ромашка»"
    assert body["phone"] == "+7 900 000-00-00"

    stored = (await db_session.execute(select(CrmCustomer))).scalars().one()
    for column in ("name", "contact_name", "email", "phone", "inn", "address"):
        raw = getattr(stored, column)
        assert raw.startswith("fh1:"), column
    assert "Ромашка" not in stored.name
    assert "7701234567" not in stored.inn


@pytest.mark.asyncio
async def test_a_customer_typed_into_a_quote_is_as_protected_as_any_other(
    auth_client, db_session: AsyncSession
):
    """The quote form stores a customer too, and it used to store them as plain text."""
    from datetime import datetime, timezone

    from app.models.crm import CrmCustomer
    from app.models.user import User
    from app.services.crm_customer_search_service import seal_open_customers

    await subscription_service.set_paywall_enforced(db_session, False)
    created = await auth_client.post("/api/v1/crm/quotes", json=quote_payload())
    assert created.status_code == 201, created.text
    stored = (await db_session.execute(select(CrmCustomer))).scalars().one()
    for column in ("name", "email", "phone"):
        assert getattr(stored, column).startswith("fh1:"), column

    # A row left behind by the old code is repaired at startup, and the list order stays.
    edited_at = datetime(2026, 7, 1, tzinfo=timezone.utc)
    user_id = await db_session.scalar(select(User.id).where(User.id == stored.user_id))
    left_open = CrmCustomer(
        user_id=user_id, name="ООО Старая запись", phone="+7 900 555-44-33", updated_at=edited_at
    )
    db_session.add(left_open)
    await db_session.commit()
    open_id = left_open.id

    assert await seal_open_customers(db_session) == 1
    assert await seal_open_customers(db_session) == 0
    repaired = await db_session.get(CrmCustomer, open_id, populate_existing=True)
    assert repaired.name.startswith("fh1:") and repaired.phone.startswith("fh1:")
    assert repaired.email is None
    assert repaired.updated_at.replace(tzinfo=timezone.utc) == edited_at

    for typed, name in (("тестовая", "ООО Тестовая мастерская"), ("555-44", "ООО Старая запись")):
        found = await auth_client.get("/api/v1/crm/customers", params={"search": typed})
        assert [item["name"] for item in found.json()["items"]] == [name]


def test_encrypted_customer_fields_have_unbounded_storage() -> None:
    """Plaintext validation limits must not constrain encrypted storage."""
    from sqlalchemy import Text

    from app.models.crm import CrmCustomer

    for column_name in (
        "name",
        "contact_name",
        "email",
        "phone",
        "inn",
        "address",
        "note",
    ):
        assert isinstance(CrmCustomer.__table__.c[column_name].type, Text), column_name


@pytest.mark.asyncio
async def test_customer_search_still_finds_what_the_database_cannot_read(
    auth_client, db_session: AsyncSession
):
    await subscription_service.set_paywall_enforced(db_session, False)

    await auth_client.post(
        "/api/v1/crm/customers",
        json={"name": "ООО «Ромашка»", "phone": "+7 900 111-22-33"},
    )
    await auth_client.post("/api/v1/crm/customers", json={"name": "ЗАО «Василёк»"})

    by_name = await auth_client.get("/api/v1/crm/customers", params={"search": "ромашка"})
    by_phone = await auth_client.get("/api/v1/crm/customers", params={"search": "111-22"})
    missing = await auth_client.get("/api/v1/crm/customers", params={"search": "берёза"})

    assert [item["name"] for item in by_name.json()["items"]] == ["ООО «Ромашка»"]
    assert [item["name"] for item in by_phone.json()["items"]] == ["ООО «Ромашка»"]
    assert missing.json()["items"] == []
    assert missing.json()["total"] == 0


@pytest.mark.asyncio
async def test_every_copy_of_the_document_is_sealed_at_rest(
    auth_client, db_session: AsyncSession
):
    """The customer book was only one copy: versions and shared pages hold more."""
    from app.models.crm import CrmQuoteVersion
    from app.models.shared_quote import SharedQuote

    await subscription_service.set_paywall_enforced(db_session, False)

    created = await auth_client.post("/api/v1/crm/quotes", json=quote_payload())
    assert created.status_code == 201
    quote_id = created.json()["id"]

    shared = await auth_client.post(f"/api/v1/crm/quotes/{quote_id}/share")
    assert shared.status_code in (200, 201)

    version = (
        await db_session.execute(select(CrmQuoteVersion))
    ).scalars().first()
    assert isinstance(version.customer_snapshot, str)
    assert version.customer_snapshot.startswith("fh1:")
    assert isinstance(version.seller_snapshot, str)
    assert version.seller_snapshot.startswith("fh1:")
    assert version.html_content.startswith("fh1:")
    assert "Тестовая мастерская" not in version.html_content

    page = (await db_session.execute(select(SharedQuote))).scalars().first()
    if page is not None:
        assert page.html_content.startswith("fh1:")

    readable = await auth_client.get(f"/api/v1/crm/quotes/{quote_id}")
    assert readable.status_code == 200


@pytest.mark.asyncio
async def test_one_unreadable_customer_does_not_hide_the_rest(
    admin_client,
    db_session: AsyncSession,
):
    """A record written under another key must cost its own row, not the whole base.

    The protected fields are deliberately unreadable rather than merely empty, so the
    row is listed and marked; blanking it silently would invite someone to overwrite a
    customer whose details are only unreadable.
    """
    readable = await admin_client.post(
        "/api/v1/crm/customers",
        json={"name": "Мастерская на Волге", "phone": "+7 999 111-22-33"},
    )
    assert readable.status_code == 201

    damaged = await admin_client.post("/api/v1/crm/customers", json={"name": "Повреждённая"})
    assert damaged.status_code == 201
    damaged_id = damaged.json()["id"]

    from app.models.crm import CrmCustomer

    row = await db_session.get(CrmCustomer, damaged_id)
    # Ciphertext this key cannot verify: exactly what another SECRET_KEY leaves behind.
    row.name = "fh1:gAAAAABmZm9vYmFyYmF6cXV1eA=="
    await db_session.commit()

    listed = await admin_client.get("/api/v1/crm/customers?size=100")
    assert listed.status_code == 200
    items = {item["id"]: item for item in listed.json()["items"]}
    assert items[damaged_id]["protected_data_unreadable"] is True
    assert items[damaged_id]["name"] == ""
    assert any(
        item["name"] == "Мастерская на Волге" and not item["protected_data_unreadable"]
        for item in items.values()
    )

    # And the row can be repaired: loading it for a write must not decrypt it first.
    repaired = await admin_client.patch(
        f"/api/v1/crm/customers/{damaged_id}",
        json={"name": "Восстановленная"},
    )
    assert repaired.status_code == 200
    assert repaired.json()["name"] == "Восстановленная"


@pytest.mark.asyncio
async def test_customers_are_found_without_reading_the_whole_base(admin_client):
    """Search must survive growth, and must not answer with a stale name.

    Matching used to decrypt every customer on every keystroke: the cost grew with the
    base, one unreadable row broke it, and paging over a list filtered in Python only
    looked like paging. The index has to follow a rename, or the old name keeps
    answering long after nobody uses it.
    """
    created = await admin_client.post(
        "/api/v1/crm/customers",
        json={
            "name": "Кофейня «Север»",
            "email": "hello@sever.example",
            "phone": "+7 999 123-45-67",
        },
    )
    assert created.status_code == 201
    customer_id = created.json()["id"]

    async def search(term: str) -> list[str]:
        response = await admin_client.get(f"/api/v1/crm/customers?size=100&search={term}")
        assert response.status_code == 200
        return [item["name"] for item in response.json()["items"]]

    assert await search("кофе") == ["Кофейня «Север»"]
    assert await search("Север") == ["Кофейня «Север»"]
    # The tail of a phone number is how people look one up.
    assert await search("4567") == ["Кофейня «Север»"]
    assert await search("sever") == ["Кофейня «Север»"]

    renamed = await admin_client.patch(
        f"/api/v1/crm/customers/{customer_id}",
        json={"name": "Пекарня «Юг»"},
    )
    assert renamed.status_code == 200

    assert await search("Пекар") == ["Пекарня «Юг»"]
    assert await search("кофе") == []


@pytest.mark.asyncio
async def test_an_order_can_be_booked_without_issuing_a_proposal(admin_client):
    """A repeat job from a known customer should not require a document nobody wants.

    Both doors go through one function, so the directly booked order must come out with
    the same shape a quote-born one has: its own number, a status and a material demand
    taken from the calculation it was based on.
    """
    customer = await admin_client.post(
        "/api/v1/crm/customers",
        json={"name": "Постоянный заказчик"},
    )
    assert customer.status_code == 201

    booked = await admin_client.post(
        "/api/v1/crm/orders",
        json={
            "title": "Повторная партия кронштейнов",
            "currency": "RUB",
            "total": 12500,
            "customer_id": customer.json()["id"],
            "calculation_snapshot": {
                "operational_preflight": {
                    "request": {
                        "lines": [
                            {"line_id": "tool-0", "label": "PETG", "weight_g": 420}
                        ]
                    },
                    "result": None,
                }
            },
        },
    )
    assert booked.status_code == 201, booked.text
    order = booked.json()

    assert order["quote_id"] is None
    assert order["number"].startswith("ЗК-")
    assert order["status"] == "new"
    assert [line["required_base_g"] for line in order["material_requirements"]] == [420]

    listed = await admin_client.get("/api/v1/crm/orders?size=50")
    assert listed.status_code == 200
    assert order["id"] in [item["id"] for item in listed.json()["items"]]


@pytest.mark.asyncio
async def test_calculator_and_crm_stay_open_with_the_paywall_switch_on(
    auth_client,
    db_session: AsyncSession,
) -> None:
    """The calculator and CRM are free for every account; the old switch locks nothing."""
    await subscription_service.set_paywall_enforced(db_session, True)

    me = await auth_client.get("/api/v1/auth/me")
    history = await auth_client.get("/api/v1/calculator/history")
    summary = await auth_client.get("/api/v1/crm/summary")

    assert me.status_code == 200
    assert me.json()["has_calculator_access"] is True
    assert me.json()["subscription"] is None
    assert history.status_code == 200, history.text
    assert summary.status_code == 200, summary.text


@pytest.mark.asyncio
async def test_summary_counts_accepted_money_and_monthly_revenue(
    auth_client,
    auth_user,
    db_session: AsyncSession,
) -> None:
    """Unaccepted and cancelled orders are not money earned or promised."""
    from datetime import datetime, timedelta, timezone

    from app.models.crm import CrmOrder, CrmOrderStatus

    now = datetime.now(timezone.utc)
    this_month = now.replace(day=1, hour=12)
    earlier = this_month - timedelta(days=5)
    rows = [
        ("new", CrmOrderStatus.NEW, "RUB", 100, None),
        ("cancelled", CrmOrderStatus.CANCELLED, "RUB", 200, None),
        ("planned", CrmOrderStatus.PLANNED, "RUB", 400, None),
        ("done-now", CrmOrderStatus.COMPLETED, "RUB", 1000, this_month),
        ("done-usd", CrmOrderStatus.COMPLETED, "USD", 30, this_month),
        ("done-before", CrmOrderStatus.COMPLETED, "RUB", 700, earlier),
    ]
    for number, status, currency, total, completed_at in rows:
        db_session.add(
            CrmOrder(
                user_id=auth_user.id, number=number, title=number, status=status,
                currency=currency, total=total, completed_at=completed_at,
            )
        )
    await db_session.commit()

    summary = (await auth_client.get("/api/v1/crm/summary")).json()
    assert summary["accepted_amount"] == {"RUB": 2100.0, "USD": 30.0}
    assert summary["revenue_month"] == {"RUB": 1000.0, "USD": 30.0}
    months = summary["revenue_by_month"]
    assert len(months) == 12
    assert months[-1]["month"] == this_month.strftime("%Y-%m")
    assert months[-1]["amounts"] == {"RUB": 1000.0, "USD": 30.0}
    assert months[-2]["amounts"] == {"RUB": 700.0}
