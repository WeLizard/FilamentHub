"""PostgreSQL proof that two regional representatives cannot both fill one logo."""

import asyncio
import os
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.endpoints import brands as endpoint
from app.models.brand import Brand
from app.models.brand_territorial_grant import BrandTerritorialGrant, GrantSource, GrantStatus
from app.models.organization import Organization, OrganizationMembership
from app.models.user import User
from app.services import file_service

POSTGRES_URL = os.getenv('FH_TEST_POSTGRES_URL')
pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(not POSTGRES_URL, reason='requires PostgreSQL')]


async def test_two_regional_grantees_observe_one_logo_winner(monkeypatch, tmp_path):
    engine = create_async_engine(POSTGRES_URL)
    assert engine.dialect.name == 'postgresql'
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    nonce = uuid4().hex[:10]
    try:
        async with sessions() as session:
            brand = Brand(name=f'Logo race {nonce}', slug=f'logo-race-{nonce}')
            orgs = [Organization(name=f'Logo group {i} {nonce}', slug=f'logo-org-{i}-{nonce}') for i in range(2)]
            session.add_all([brand, *orgs])
            await session.flush()
            users = [User(
                email=f'logo-{i}-{nonce}@example.com', username=f'logo_{i}_{nonce}',
                active=True, password_hash='unused', active_organization_id=org.id,
            ) for i, org in enumerate(orgs)]
            session.add_all(users)
            await session.flush()
            for user, org, country in zip(users, orgs, ('DE', 'FR'), strict=True):
                session.add(OrganizationMembership(organization_id=org.id, user_id=user.id, all_brands=True))
                session.add(BrandTerritorialGrant(
                    brand_id=brand.id, organization_id=org.id, country=country,
                    status=GrantStatus.active, source=GrantSource.invitation,
                ))
            await session.commit()
            brand_id = brand.id
            user_ids = [user.id for user in users]

        both_authorized = asyncio.Barrier(2)
        prepare = endpoint.prepare_brand_logo_upload

        async def align_initial_reads(file):
            await asyncio.wait_for(both_authorized.wait(), timeout=10)
            return await prepare(file)

        monkeypatch.setattr(file_service, 'get_upload_root_dir', lambda: tmp_path)
        monkeypatch.setattr(endpoint, 'prepare_brand_logo_upload', align_initial_reads)

        async def upload(user_id: int, color: str):
            async with sessions() as db:
                user = await db.get(User, user_id)
                content = BytesIO()
                Image.new('RGB', (12, 8), color).save(content, 'PNG')
                content.seek(0)
                try:
                    return await endpoint.upload_brand_logo(
                        brand_id, UploadFile(content, filename='logo.png'), user, db,
                    )
                except HTTPException as error:
                    return error

        first, second = await asyncio.wait_for(
            asyncio.gather(upload(user_ids[0], 'black'), upload(user_ids[1], 'orange')), timeout=25,
        )
        winners = [result for result in (first, second) if not isinstance(result, HTTPException)]
        errors = [result for result in (first, second) if isinstance(result, HTTPException)]
        assert len(winners) == len(errors) == 1
        assert errors[0].status_code == 403
        assert winners[0].logo_display_url.startswith('/uploads/brand_logos/presentation-')
        async with sessions() as session:
            assert (await session.get(Brand, brand_id)).logo_url == winners[0].logo_url
    finally:
        await engine.dispose()
