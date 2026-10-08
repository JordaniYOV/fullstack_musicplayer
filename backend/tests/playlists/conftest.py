"""Run with --confcutdir=tests/playlists; no shared DB tables or Redis are cleared.

Default: disposable SQLite. Set PLAYLIST_TEST_DATABASE_URL to a PostgreSQL URL
to exercise locking and migrations. Each test owns a separate random schema.
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api.deps import get_db
from app.api.routes.auth.playlists import router
from app.core.security import create_access_token
from app.models.creator import CreatorProfile
from app.models.tracks import Track
from app.models.users import User


# Override the root suite's shared-Redis autouse fixture if collected normally.
@pytest.fixture(autouse=True)
def clean_redis():
    yield


@pytest_asyncio.fixture
async def async_engine():
    url = os.environ.get("PLAYLIST_TEST_DATABASE_URL")
    if url:
        schema = "playlist_test_" + uuid4().hex
        admin = create_async_engine(url)
        async with admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    else:
        schema, admin = None, None
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")

        @event.listens_for(engine.sync_engine, "connect")
        def enable_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    try:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        yield engine
    finally:
        await engine.dispose()
        if admin:
            # schema is generated here, never supplied by a caller.
            async with admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            await admin.dispose()


@pytest_asyncio.fixture
async def async_session(async_engine):
    async with AsyncSession(async_engine, expire_on_commit=False) as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def sample_users(async_session):
    users = [User(email=f"{uuid4()}@example.com", hashed_password="test-only-hash",
                  is_active=True, created_at=datetime.now(timezone.utc)) for _ in range(2)]
    async_session.add_all(users)
    await async_session.commit()
    return users


@pytest_asyncio.fixture
async def sample_tracks(async_session, sample_users):
    creator = CreatorProfile(user_id=sample_users[1].id, name="Creator", hashed_password="test-only")
    async_session.add(creator)
    await async_session.flush()
    tracks = [Track(title=f"Track {i}", creator="Creator", creator_id=creator.id,
                    genre="Rock", duration_sec=120, created_at=datetime.now(timezone.utc)) for i in range(4)]
    async_session.add_all(tracks)
    await async_session.commit()
    return tracks


@pytest.fixture
def token_factory(async_session):
    async def make_token():
        user = User(email=f"{uuid4()}@example.com", hashed_password="test-only-hash",
                    is_active=True, created_at=datetime.now(timezone.utc))
        async_session.add(user)
        await async_session.commit()
        return create_access_token(str(user.id), [], "user", timedelta(minutes=10))
    return make_token


@pytest_asyncio.fixture
async def async_client(async_engine):
    app = FastAPI()
    app.include_router(router, prefix="/auth")

    async def session_override():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            try:
                yield session
            finally:
                await session.rollback()

    app.dependency_overrides[get_db] = session_override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
