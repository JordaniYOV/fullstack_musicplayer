"""Exercise both the historical backfill and the new upgrade on populated PG tables."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, text

from app.core.services.playlist import PlaylistService
from app.models.playlists import PlaylistCreate


def version(filename):
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / filename
    spec = importlib.util.spec_from_file_location("playlist_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(connection, migration, direction):
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


async def test_new_migration_preserves_utc_and_repairs_old_positions(async_engine, async_session, sample_users, sample_tracks):
    if async_engine.dialect.name != "postgresql":
        pytest.skip("Migration uses PostgreSQL types and window functions")
    service = PlaylistService(async_session)
    owner = sample_users[0].id
    playlist = await service.create(owner, PlaylistCreate(name="Before upgrade"))
    for track in sample_tracks[:2]:
        await service.add_track(playlist.id, owner, track.id)
    migration = version("ab31e70d9c42_fix_playlist_integrity.py")
    async with async_engine.begin() as connection:
        await connection.run_sync(lambda conn: run(conn, migration, "downgrade"))
        await connection.execute(text('UPDATE playlisttrack SET "order" = 0, added_at = TIMESTAMP \'2026-10-08 12:00:00\''))
        await connection.execute(text("SET LOCAL TIME ZONE 'Europe/Moscow'"))
        await connection.run_sync(lambda conn: run(conn, migration, "upgrade"))
        rows = (await connection.execute(text('SELECT "order", added_at FROM playlisttrack ORDER BY "order"'))).all()
        assert [row[0] for row in rows] == [0, 1]
        assert all(row[1].astimezone(timezone.utc) == datetime(2026, 10, 8, 12, tzinfo=timezone.utc) for row in rows)
        for table in ("playlist", "playlisttrack"):
            foreign_keys = await connection.run_sync(lambda conn: inspect(conn).get_foreign_keys(table))
            assert all(fk["options"]["ondelete"] == "CASCADE" for fk in foreign_keys)


async def test_historical_added_at_migration_backfills_existing_links(async_engine, async_session, sample_users, sample_tracks):
    if async_engine.dialect.name != "postgresql":
        pytest.skip("Historical migration is PostgreSQL-specific")
    service = PlaylistService(async_session)
    owner = sample_users[0].id
    playlist = await service.create(owner, PlaylistCreate(name="Old membership"))
    await service.add_track(playlist.id, owner, sample_tracks[0].id)
    migration = version("51effcea4752_add_new_table_for_liked_tracks.py")
    async with async_engine.begin() as connection:
        for ddl in (
            "DROP TABLE userlikedtrack",
            'ALTER TABLE "user" ADD COLUMN liked_songs JSON',
            "DROP INDEX idx_playlist_order",
            "ALTER TABLE playlisttrack DROP COLUMN added_at",
        ):
            await connection.execute(text(ddl))
        await connection.run_sync(lambda conn: run(conn, migration, "upgrade"))
        assert await connection.scalar(text("SELECT count(*) FROM playlisttrack WHERE added_at IS NOT NULL")) == 1
        columns = await connection.run_sync(lambda conn: inspect(conn).get_columns("playlisttrack"))
        assert next(column for column in columns if column["name"] == "added_at")["nullable"] is False
