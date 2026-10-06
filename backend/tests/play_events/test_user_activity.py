"""Journal constraints and atomic library mutations against an isolated database."""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import event, insert, select, func, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel

from app.core.errors import NotLiked, NotSaved, NotFollowing
from app.core.services.like import LikeService
from app.core.services.play_event import PlayEventService
from app.models.activity import UserActivityEvent, UserActivityType as Type
from app.models.albums import Album, AlbumsCover, AlbumUserLike
from app.models.creator import CreatorProfile, CreatorUserLike
from app.models.tracks import Track, UserLikedTrack
from app.models.users import User
from app.schemas.play import PlayBatchRequest, PlayEventInput


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def configure(connection, _):
        connection.create_function("greatest", 2, max)
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: SQLModel.metadata.create_all(conn, tables=[
            User.__table__, CreatorProfile.__table__, AlbumsCover.__table__, Album.__table__,
            Track.__table__, UserLikedTrack.__table__, AlbumUserLike.__table__,
            CreatorUserLike.__table__, UserActivityEvent.__table__,
        ]))
    async with AsyncSession(engine, expire_on_commit=False) as session:
        ids = SimpleNamespace(user=uuid4(), creator=uuid4(), track=uuid4(), album=uuid4(), cover=uuid4())
        now = datetime.now(timezone.utc)
        # Core inserts avoid unrelated ORM defaults and relationship loading.
        await session.execute(insert(User.__table__).values(
            id=ids.user, email="journal@example.com", hashed_password="hash", created_at=now,
            is_active=True, has_subscription=False, role="user",
        ))
        await session.execute(insert(CreatorProfile.__table__).values(
            id=ids.creator, user_id=ids.user, name="Artist", hashed_password="hash",
            type="ARTIST", verified=False, followers=0, monthly_listeners=0, total_plays=0,
        ))
        await session.execute(insert(AlbumsCover.__table__).values(
            id=ids.cover, album_cover=b"cover", cover_type="image/png",
        ))
        await session.execute(insert(Album.__table__).values(
            id=ids.album, creator_id=ids.creator, cover_id=ids.cover, album_name="Album",
            creator_name="Artist", total_tracks=1, year_release=2026, play_count=0, added_count=0,
        ))
        await session.execute(insert(Track.__table__).values(
            id=ids.track, creator_id=ids.creator, title="Track", duration_sec=100,
            creator="Artist", genre="test", created_at=now, likes=0,
            daily_plays=0, weekly_plays=0, monthly_plays=0, all_time_plays=0,
        ))
        await session.commit()
        yield session, ids
    await engine.dispose()


CASES = [
    ("like_track", "unlike_track", "track", UserLikedTrack, Track.likes,
     Type.TRACK_LIKED, Type.TRACK_UNLIKED, NotLiked),
    ("like_album", "unlike_album", "album", AlbumUserLike, Album.added_count,
     Type.ALBUM_SAVED, Type.ALBUM_UNSAVED, NotSaved),
    ("follow_creator", "unfollow_creator", "creator", CreatorUserLike, CreatorProfile.followers,
     Type.CREATOR_FOLLOWED, Type.CREATOR_UNFOLLOWED, NotFollowing),
]


@pytest.mark.parametrize("add,remove,key,link,counter,positive,negative,error", CASES)
async def test_library_history_survives_removal_and_noops_add_nothing(
    db, add, remove, key, link, counter, positive, negative, error,
):
    session, ids = db
    service, target = LikeService(session), getattr(ids, key)
    assert await getattr(service, add)(ids.user, target) is True
    with pytest.raises(ValueError):
        await getattr(service, add)(ids.user, target)
    assert await getattr(service, remove)(ids.user, target) is True
    with pytest.raises(error):
        await getattr(service, remove)(ids.user, target)
    await session.rollback()
    assert (await session.execute(select(func.count()).select_from(link))).scalar_one() == 0
    assert (await session.execute(select(counter))).scalar_one() == 0
    rows = list((await session.execute(select(UserActivityEvent).order_by(UserActivityEvent.occurred_at))).scalars())
    assert [row.event_type for row in rows] == [positive, negative]
    assert all(row.entity_id == target and row.user_id == ids.user and row.records_count is None for row in rows)
    assert await getattr(service, add)(ids.user, uuid4()) is False
    assert await getattr(service, remove)(ids.user, uuid4()) is False
    assert (await session.execute(select(func.count()).select_from(UserActivityEvent))).scalar_one() == 2


@pytest.mark.parametrize("add,remove,key,link,counter,positive,negative,error", CASES)
@pytest.mark.parametrize("removing", [False, True])
async def test_journal_failure_rolls_back_relation_and_counter(
    db, add, remove, key, link, counter, positive, negative, error, removing,
):
    session, ids = db
    service = LikeService(session)
    if removing:
        await getattr(service, add)(ids.user, getattr(ids, key))

    @event.listens_for(session.sync_session, "before_flush")
    def fail_journal(session, *_):
        if any(isinstance(row, UserActivityEvent) for row in session.new):
            raise RuntimeError("journal write failed")

    with pytest.raises(RuntimeError, match="journal write failed"):
        await getattr(service, remove if removing else add)(ids.user, getattr(ids, key))
    expected = 1 if removing else 0
    assert (await session.execute(select(func.count()).select_from(link))).scalar_one() == expected
    assert (await session.execute(select(counter))).scalar_one() == expected
    assert (await session.execute(select(func.count()).select_from(UserActivityEvent))).scalar_one() == expected


async def test_batch_submission_survives_catalog_and_failed_fallback_rollbacks(db, monkeypatch):
    session, ids = db
    service = PlayEventService(session)

    async def failed_fallback(*_):
        await session.rollback()
        raise RuntimeError("play storage failed")

    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once", failed_fallback)
    payload = PlayBatchRequest(events=[PlayEventInput(
        event_id=uuid4(), track_id=ids.track, duration_listened=10,
        completed=False, played_at=datetime.now(timezone.utc),
    )])
    response = await service.record_batch(ids.user, payload)
    assert response.results[0].status == "failed"
    row = (await session.execute(select(UserActivityEvent))).scalar_one()
    assert row.event_type == Type.PLAY_BATCH_SUBMITTED and row.records_count == 1


@pytest.mark.parametrize("values", [
    {"event_type": Type.PLAY_BATCH_SUBMITTED, "records_count": 0},
    {"event_type": Type.PLAY_BATCH_SUBMITTED, "records_count": 1, "entity_id": uuid4()},
    {"event_type": Type.TRACK_LIKED},
    {"event_type": Type.TRACK_LIKED, "entity_id": uuid4(), "records_count": 1},
    {"event_type": "unknown", "entity_id": uuid4()},
])
async def test_database_rejects_invalid_activity_payload(db, values):
    session, ids = db
    with pytest.raises(IntegrityError):
        await session.execute(insert(UserActivityEvent.__table__).values(
            id=uuid4(), user_id=ids.user, occurred_at=datetime.now(timezone.utc), **values,
        ))
    await session.rollback()


async def test_migration_upgrade_matches_model_and_downgrade_removes_table(db):
    session, _ = db
    await session.run_sync(lambda s: UserActivityEvent.__table__.drop(s.connection()))
    path = Path(__file__).resolve().parents[2] / "alembic/versions/b91c62a45e80_add_user_activity_journal.py"
    spec = importlib.util.spec_from_file_location("activity_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    def run(sync_session):
        connection = sync_session.connection()
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = inspect(connection)
            columns = inspector.get_columns("useractivityevent")
            assert {c["name"] for c in columns} == set(UserActivityEvent.__table__.columns.keys())
            assert {idx["name"] for idx in inspector.get_indexes("useractivityevent")} == {
                idx.name for idx in UserActivityEvent.__table__.indexes
            }
            assert {c["name"] for c in inspector.get_check_constraints("useractivityevent")} == {
                "ck_user_activity_payload", "user_activity_type",
            }
            migration.downgrade()
            assert not inspect(connection).has_table("useractivityevent")

    await session.run_sync(run)
