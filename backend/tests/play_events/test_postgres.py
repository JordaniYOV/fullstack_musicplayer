"""Opt-in PostgreSQL checks for the durable idempotency boundary.

Set ``MUSE_PLAY_TEST_DATABASE_URL`` to a disposable database.  Each test gets
its own schema and creates only the two tables used by ``PlayEventStore``.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.kafka.schemas import PlayEventMessage
from app.core.services.play_event_store import PermanentPlayEventError, PlayEventStore


DATABASE_URL = os.getenv("MUSE_PLAY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="requires disposable MUSE_PLAY_TEST_DATABASE_URL")


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
    schema = f"play_events_{uuid4().hex}"
    async with engine.connect() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.execute(text(f'SET search_path TO "{schema}"'))
        await connection.execute(text("""
            CREATE TABLE track (
                id UUID PRIMARY KEY,
                daily_plays BIGINT NOT NULL DEFAULT 0,
                weekly_plays BIGINT NOT NULL DEFAULT 0,
                monthly_plays BIGINT NOT NULL DEFAULT 0,
                all_time_plays BIGINT NOT NULL DEFAULT 0
            )
        """))
        await connection.execute(text("""
            CREATE TABLE playevent (
                id UUID PRIMARY KEY,
                track_id UUID NOT NULL,
                user_id UUID NOT NULL,
                duration_listened INTEGER NOT NULL,
                completed BOOLEAN NOT NULL,
                played_at TIMESTAMP NOT NULL
            )
        """))
        await connection.commit()
        async with AsyncSession(bind=connection, expire_on_commit=False) as db_session:
            yield db_session
        await connection.execute(text("RESET search_path"))
        await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await connection.commit()
    await engine.dispose()


async def add_track(session, track_id):
    await session.execute(text("INSERT INTO track (id) VALUES (:id)"), {"id": track_id})
    await session.commit()


def message(track_id, **overrides):
    values = dict(
        event_id=uuid4(), track_id=track_id, user_id=uuid4(), duration_listened=7,
        completed=False, played_at=datetime.now(timezone.utc),
    )
    values.update(overrides)
    return PlayEventMessage(**values)


async def test_distinct_events_count_once_each_and_replay_counts_nothing(session):
    track_id = uuid4()
    await add_track(session, track_id)
    store = PlayEventStore(session)
    first, second = message(track_id), message(track_id)

    assert await store.persist_once(first) is True
    assert await store.persist_once(second) is True
    assert await store.persist_once(first) is False  # fallback then consumer replay

    counts = (await session.execute(text("SELECT all_time_plays, daily_plays FROM track"))).one()
    assert tuple(counts) == (2, 2)
    assert (await session.execute(text("SELECT count(*) FROM playevent"))).scalar_one() == 2


async def test_counter_and_event_roll_back_together_when_track_is_missing(session):
    event = message(uuid4())
    with pytest.raises(PermanentPlayEventError, match="not found"):
        await PlayEventStore(session).persist_once(event)

    assert (await session.execute(text("SELECT count(*) FROM playevent"))).scalar_one() == 0


async def test_offline_event_only_updates_current_period_counters(session):
    track_id = uuid4()
    await add_track(session, track_id)
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)

    assert await PlayEventStore(session).persist_once(message(track_id, played_at=yesterday)) is True
    counts = (await session.execute(text("SELECT daily_plays, all_time_plays FROM track"))).one()
    assert tuple(counts) == (0, 1)
