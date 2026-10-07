"""Opt-in PostgreSQL transaction and concurrency tests in disposable schemas."""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest import skipUnless, TestCase
from uuid import uuid4

from sqlalchemy import event, text, insert
from sqlmodel import Session, SQLModel, create_engine

# Reuse the exact behavioral checks against PostgreSQL as well as SQLite.
import test_activity_aggregation as fixtures
import test_aggregation_base as track_fixtures
from app.core.services.aggregation import AlbumAggregationService, CreatorAggregationService
from app.models.activity import UserActivityType as Type
from app.models.activity_charts import AlbumChart, CreatorChart, ActivityChartSnapshot
from app.models.tracks import Track


DATABASE_URL = os.getenv("MUSE_ACTIVITY_TEST_DATABASE_URL")


class PostgresActivityTests(fixtures.ActivityAggregationTests):
    def make_engine(self):
        schema = "activity_charts_" + uuid4().hex
        admin = create_engine(DATABASE_URL)
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))

        def cleanup():
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin.dispose()

        self.addCleanup(cleanup)
        return create_engine(DATABASE_URL, connect_args={"options": f"-csearch_path={schema}"})

    def test_concurrent_writers_lock_before_query_and_keep_newer_empty_snapshot(self):
        self.action()
        self.session.commit()
        old_query_started, allow_old_write = threading.Event(), threading.Event()
        new_lock_attempted = threading.Event()
        later = self.now + timedelta(hours=1)

        def block_old_query(connection, cursor, statement, parameters, context, executemany):
            thread = threading.current_thread().name
            if thread.startswith("old_chart") and "FROM useractivityevent" in statement:
                old_query_started.set()
                if not allow_old_write.wait(5):
                    raise RuntimeError("timed out waiting to finish old snapshot")
            elif thread.startswith("new_chart") and "pg_advisory_xact_lock" in statement:
                new_lock_attempted.set()

        event.listen(self.engine, "before_cursor_execute", block_old_query)

        def run(cutoff):
            with Session(self.engine) as session:
                return self.service_type(session).aggregate_daily(as_of=cutoff)

        try:
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="old_chart") as old_pool, \
                 ThreadPoolExecutor(max_workers=1, thread_name_prefix="new_chart") as new_pool:
                older = old_pool.submit(run, self.now)
                try:
                    self.assertTrue(old_query_started.wait(5))
                    # The action is committed while the earlier refresh holds its chart lock.
                    self.action(self.negative, at=self.now + timedelta(minutes=1))
                    self.session.commit()
                    newer = new_pool.submit(run, later)
                    self.assertTrue(new_lock_attempted.wait(5))
                    locked = False
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline:
                        with self.engine.connect() as connection:
                            locked = bool(connection.execute(text(
                                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                "AND wait_event_type = 'Lock' AND wait_event = 'advisory' "
                                "AND query LIKE '%pg_advisory_xact_lock%'"
                            )).scalar_one())
                        if locked:
                            break
                        time.sleep(0.01)
                    self.assertTrue(locked, "second refresh must wait before reading journal statistics")
                    self.assertFalse(newer.done())
                finally:
                    allow_old_write.set()
                self.assertEqual(older.result(timeout=5), 1)
                self.assertEqual(newer.result(timeout=5), 0)
        finally:
            allow_old_write.set()
            event.remove(self.engine, "before_cursor_execute", block_old_query)

        self.session.expire_all()
        self.assertEqual(self.rows(), [])
        self.service.aggregate_daily(as_of=self.now)
        self.assertTrue(self.service.last_skipped)
        self.assertEqual(self.rows(), [])
        snapshot = self.session.get(ActivityChartSnapshot, (self.service.chart_kind, "daily", self.now.date()))
        self.assertEqual(snapshot.calculated_at, later)
        self.assertEqual(snapshot.calculated_at.utcoffset(), timedelta(0))


@skipUnless(DATABASE_URL, "requires disposable MUSE_ACTIVITY_TEST_DATABASE_URL")
class PostgresAlbumAggregationTests(PostgresActivityTests, TestCase):
    service_type = AlbumAggregationService
    model = AlbumChart
    entity_field = "album_id"
    positive = Type.ALBUM_SAVED
    negative = Type.ALBUM_UNSAVED


@skipUnless(DATABASE_URL, "requires disposable MUSE_ACTIVITY_TEST_DATABASE_URL")
class PostgresCreatorAggregationTests(PostgresActivityTests, TestCase):
    service_type = CreatorAggregationService
    model = CreatorChart
    entity_field = "creator_id"
    positive = Type.CREATOR_FOLLOWED
    negative = Type.CREATOR_UNFOLLOWED


@skipUnless(DATABASE_URL, "requires disposable MUSE_ACTIVITY_TEST_DATABASE_URL")
class PostgresChartMigrationTests(fixtures.ActivityChartMigrationTests):
    make_engine = PostgresActivityTests.make_engine


@skipUnless(DATABASE_URL, "requires disposable MUSE_ACTIVITY_TEST_DATABASE_URL")
class PostgresTrackAggregationTests(track_fixtures.TrackAggregationTests):
    def make_engine(self):
        engine = PostgresActivityTests.make_engine(self)
        SQLModel.metadata.create_all(engine, tables=[
            fixtures.User.__table__, fixtures.CreatorProfile.__table__, fixtures.AlbumsCover.__table__,
            fixtures.Album.__table__, Track.__table__,
        ])
        self.creator_id = uuid4()
        user = uuid4()
        self.created_tracks = set()
        with engine.begin() as connection:
            connection.execute(insert(fixtures.User.__table__).values(
                id=user, email=f"{user.hex}@example.com", hashed_password="hash",
                created_at=datetime(2026, 1, 1, tzinfo=timezone.utc), role="user",
                is_active=True, has_subscription=False,
            ))
            connection.execute(insert(fixtures.CreatorProfile.__table__).values(
                id=self.creator_id, user_id=user, name="Artist", hashed_password="hash", type="ARTIST",
                verified=False, followers=0, monthly_listeners=0, total_plays=0,
            ))
        return engine

    def play(self, track=None, *, at=None, user=None):
        track_id = track or self.track
        if track_id not in self.created_tracks:
            self.session.execute(insert(Track.__table__).values(
                id=track_id, creator_id=self.creator_id, title="Track", creator="Artist", genre="Rock",
                duration_sec=60, created_at=self.now,
            ))
            self.created_tracks.add(track_id)
        super().play(track_id, at=at, user=user)

    def test_concurrent_track_refreshes_replace_instead_of_accumulate(self):
        self.play()
        self.session.commit()

        def run(_):
            with Session(self.engine) as session:
                return track_fixtures.AggregationService(session).aggregate_daily(as_of=self.now)

        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(list(pool.map(run, range(6))), [1] * 6)
        self.session.expire_all()
        row = self.session.execute(track_fixtures.select(track_fixtures.DailyTop)).scalar_one()
        self.assertEqual(row.play_count, 1)
