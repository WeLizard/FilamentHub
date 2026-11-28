"""PostgreSQL proof that concurrent adapters cannot steal one tag UID."""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.spool_tag import SpoolTag
from app.models.user import User
from app.models.user_spool import UserSpool
from app.schemas.spool import SpoolFromTagCreateRequest
from app.services import spool_batch_service
from app.services.spool_tag_service import SpoolTagConflict, link_spool_tag

POSTGRES_URL = os.getenv("FH_TEST_POSTGRES_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not POSTGRES_URL,
        reason="set FH_TEST_POSTGRES_URL to run PostgreSQL concurrency tests",
    ),
]


async def test_concurrent_adapters_cannot_reassign_one_uid() -> None:
    assert POSTGRES_URL is not None
    engine = create_async_engine(POSTGRES_URL, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    suffix = uuid4().hex[:12]
    async with sessions() as setup:
        user = User(
            email=f"tag-pg-{suffix}@example.com",
            username=f"tag_pg_{suffix}",
            password_hash="unused",
            active=True,
        )
        setup.add(user)
        await setup.flush()
        spools = [
            UserSpool(user_id=user.id, initial_weight_g=1000, source="manual")
            for _ in range(2)
        ]
        setup.add_all(spools)
        await setup.commit()
        user_id = user.id
        spool_ids = [spool.id for spool in spools]

    ready = asyncio.Event()
    waiting = 0
    waiting_lock = asyncio.Lock()

    async def link(spool_id: int) -> tuple[str, int]:
        nonlocal waiting
        async with sessions() as db:
            async with waiting_lock:
                waiting += 1
                if waiting == 2:
                    ready.set()
            await ready.wait()
            try:
                tag = await link_spool_tag(
                    db,
                    user_id=user_id,
                    spool_id=spool_id,
                    uid="A1B2C3D4E5F60708",
                    technology="nfc",
                    source="postgres_test",
                )
                assert tag is not None
                await db.commit()
                return "linked", spool_id
            except SpoolTagConflict as exc:
                await db.rollback()
                return "conflict", exc.spool_id

    results = await asyncio.gather(*(link(spool_id) for spool_id in spool_ids))
    assert sorted(status for status, _spool_id in results) == ["conflict", "linked"]
    winner = next(spool_id for status, spool_id in results if status == "linked")
    assert next(spool_id for status, spool_id in results if status == "conflict") == winner

    async with sessions() as verify:
        rows = list(
            (
                await verify.scalars(
                    select(SpoolTag).where(
                        SpoolTag.user_id == user_id,
                        SpoolTag.uid == "A1B2C3D4E5F60708",
                    )
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].spool_id == winner
        assert await verify.scalar(
            select(func.count())
            .select_from(SpoolTag)
            .where(SpoolTag.user_id == user_id)
        ) == 1
    await engine.dispose()



@pytest.mark.parametrize("manual_link_wins", [False, True])
async def test_concurrent_ams_saves_converge_on_the_owned_tag(
    manual_link_wins: bool, monkeypatch,
) -> None:
    assert POSTGRES_URL is not None
    engine = create_async_engine(POSTGRES_URL, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    suffix = uuid4().hex[:12]
    uid = "A1B2C3D4E5F60708"

    try:
        async with sessions() as setup:
            owners = [
                User(
                    email=f"ams-{suffix}-{index}@example.com",
                    username=f"ams_{suffix}_{index}",
                    password_hash="unused",
                    active=True,
                )
                for index in range(2)
            ]
            setup.add_all(owners)
            await setup.flush()
            user_id, other_id = (user.id for user in owners)
            if manual_link_wins:
                manual_spool = UserSpool(user_id=user_id, initial_weight_g=900, source="manual")
                setup.add(manual_spool)
                await setup.flush()
                manual_id = manual_spool.id
            await setup.commit()

        async def save(user_id: int, comment: str) -> int:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                spool = await spool_batch_service.create_spool_from_tag(
                    db, user, SpoolFromTagCreateRequest(
                        initial_weight_g=1000, comment=comment, tag={"uid": uid},
                    ),
                )
                return spool.id

        if manual_link_wins:
            staged = asyncio.Event()
            tagged = asyncio.Event()
            real_link = spool_batch_service.link_spool_tag

            async def wait_for_manual_link(db, **kwargs):
                staged.set()
                await tagged.wait()
                return await real_link(db, **kwargs)

            monkeypatch.setattr(spool_batch_service, "link_spool_tag", wait_for_manual_link)

            async def assign_existing():
                await staged.wait()
                async with sessions() as db:
                    assert await link_spool_tag(
                        db, user_id=user_id, spool_id=manual_id, uid=uid, source="manual",
                    ) is not None
                    await db.commit()
                tagged.set()

            ids = await asyncio.wait_for(
                asyncio.gather(save(user_id, "AMS first"), save(user_id, "AMS retry"), assign_existing()),
                timeout=10,
            )
            assert ids[:2] == [manual_id, manual_id]
        else:
            ids = await asyncio.wait_for(
                asyncio.gather(save(user_id, "initial form"), save(user_id, "reopened form")),
                timeout=10,
            )
            assert ids[0] == ids[1]

        owned = ids[0]
        other = await asyncio.wait_for(save(other_id, "another account"), timeout=10)
        assert owned != other
        async with sessions() as verify:
            spools = await verify.scalars(
                select(UserSpool.id).where(UserSpool.user_id.in_((user_id, other_id)))
            )
            assert set(spools) == {owned, other}
            links = await verify.execute(
                select(SpoolTag.user_id, SpoolTag.spool_id)
                .where(SpoolTag.user_id.in_((user_id, other_id)), SpoolTag.uid == uid)
            )
            assert set(links) == {(user_id, owned), (other_id, other)}
    finally:
        await engine.dispose()
