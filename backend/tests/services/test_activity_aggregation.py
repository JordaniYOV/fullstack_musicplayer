"""Isolated SQLite regression tests; no application DB or Redis fixtures."""

import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from celery.exceptions import Retry
from sqlalchemy import event, insert, inspect, select, text
from sqlmodel import Session, SQLModel, create_engine

from app.core.services.aggregation import AlbumAggregationService, CreatorAggregationService
from app.models.activity import UserActivityEvent, UserActivityType as Type
from app.models.activity_charts import AlbumChart, CreatorChart, ActivityChartSnapshot, ChartPeriod
from app.models.albums import Album, AlbumsCover
from app.models.creator import CreatorProfile
from app.models.users import User
from app.models.tracks import PlayEvent
from app.tasks import update_popular_entities as tasks


UTC = timezone.utc


class ActivityAggregationTests:
    def make_engine(self):
        return create_engine("sqlite://")

    def setUp(self):
        self.engine = self.make_engine()

        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def enable_fk(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")

        SQLModel.metadata.create_all(self.engine, tables=[
            User.__table__, CreatorProfile.__table__, AlbumsCover.__table__, Album.__table__,
            UserActivityEvent.__table__, AlbumChart.__table__, CreatorChart.__table__,
            ActivityChartSnapshot.__table__,
        ])
        self.session = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session.close)
        self.log_patch = patch("app.core.services.aggregation.base.get_logger")
        self.log_patch.start()
        self.addCleanup(self.log_patch.stop)
        self.user_id, self.creator_id, self.cover_id = uuid4(), uuid4(), uuid4()
        self.now = datetime(2026, 10, 7, 12, tzinfo=UTC)
        self.add_user(self.user_id)
        self.session.execute(insert(CreatorProfile.__table__).values(
            id=self.creator_id, user_id=self.user_id, name="Artist", hashed_password="hash",
            type="ARTIST", verified=False, followers=0, monthly_listeners=0, total_plays=0,
        ))
        self.session.execute(insert(AlbumsCover.__table__).values(
            id=self.cover_id, album_cover=b"cover", cover_type="image/png",
        ))
        self.target = self.create_entity(uuid4())
        self.session.commit()
        self.service = self.service_type(self.session)

    def add_user(self, user_id):
        self.session.execute(insert(User.__table__).values(
            id=user_id, email=f"{user_id.hex}@example.com", hashed_password="hash",
            created_at=self.now, role="user", is_active=True, has_subscription=False,
        ))

    def create_entity(self, entity_id):
        if self.model is AlbumChart:
            self.session.execute(insert(Album.__table__).values(
                id=entity_id, creator_id=self.creator_id, cover_id=self.cover_id,
                album_name="Album", creator_name="Artist", total_tracks=1,
                year_release=2026, play_count=0, added_count=0,
            ))
        else:
            owner = uuid4()
            self.add_user(owner)
            self.session.execute(insert(CreatorProfile.__table__).values(
                id=entity_id, user_id=owner, name="Artist", hashed_password="hash",
                type="ARTIST", verified=False, followers=0, monthly_listeners=0, total_plays=0,
            ))
        return entity_id

    def action(self, action_type=None, *, entity_id=None, at=None):
        self.session.add(UserActivityEvent(
            user_id=self.user_id, event_type=action_type or self.positive,
            entity_id=entity_id or self.target, occurred_at=at or self.now - timedelta(hours=1),
        ))

    def rows(self, period="daily", start=date(2026, 10, 7)):
        return self.session.execute(select(self.model).where(
            self.model.period_type == period, self.model.period_start == start,
        ).order_by(self.model.rank_position)).scalars().all()

    def test_count_real_toggles_net_growth_and_ignore_unrelated_actions(self):
        for action in (self.positive, self.negative, self.positive, self.negative, self.positive):
            self.action(action)
        neutral, declining = self.create_entity(uuid4()), self.create_entity(uuid4())
        self.action(entity_id=neutral)
        self.action(self.negative, entity_id=neutral)
        self.action(self.negative, entity_id=declining)
        self.action(Type.TRACK_LIKED)
        self.session.add(UserActivityEvent(user_id=self.user_id,
            event_type=Type.PLAY_BATCH_SUBMITTED, records_count=100, occurred_at=self.now))
        self.session.commit()
        self.assertEqual(self.service.aggregate_daily(as_of=self.now), 1)
        row = self.rows()[0]
        self.assertEqual((row.positive_count, row.negative_count, row.net_growth), (3, 2, 1))

    def test_daily_half_open_window_and_offset_normalization(self):
        start = self.now.replace(hour=0)
        for at in (start-timedelta(seconds=1), start, start+timedelta(hours=1),
                   self.now, self.now+timedelta(seconds=1), start+timedelta(days=1)):
            self.action(at=at)
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now.astimezone(timezone(timedelta(hours=3))))
        self.assertEqual(self.rows()[0].net_growth, 2)
        self.assertEqual(self.rows()[0].calculated_at.replace(tzinfo=UTC), self.now)

    def test_weekly_reads_whole_journal_across_year_boundary(self):
        start = datetime(2026, 12, 28, tzinfo=UTC)
        for offset in range(-1, 8):
            self.action(at=start+timedelta(days=offset))
        self.session.commit()
        self.service.aggregate_weekly(date(2027, 1, 1), as_of=datetime(2027, 1, 5, tzinfo=UTC))
        row = self.rows("weekly", date(2026, 12, 28))[0]
        self.assertEqual(row.net_growth, 7)

    def test_monthly_leap_year_and_current_cutoff(self):
        for at in (datetime(2028, 1, 31, tzinfo=UTC), datetime(2028, 2, 1, tzinfo=UTC),
                   datetime(2028, 2, 29, tzinfo=UTC), datetime(2028, 3, 1, tzinfo=UTC)):
            self.action(at=at)
        self.session.commit()
        self.service.aggregate_monthly(date(2028, 2, 5), as_of=datetime(2028, 2, 10, tzinfo=UTC))
        self.assertEqual(self.rows("monthly", date(2028, 2, 1))[0].net_growth, 1)
        self.service.aggregate_monthly(date(2028, 2, 5), as_of=datetime(2028, 3, 5, tzinfo=UTC))
        self.assertEqual(self.rows("monthly", date(2028, 2, 1))[0].net_growth, 2)

    def test_top100_uses_stable_uuid_tiebreak(self):
        for number in reversed(range(1, 102)):
            self.action(entity_id=self.create_entity(UUID(int=number)))
        self.session.commit()
        self.assertEqual(self.service.aggregate_daily(as_of=self.now), 100)
        self.assertEqual([getattr(row, self.entity_field) for row in self.rows()],
                         [UUID(int=number) for number in range(1, 101)])
        self.assertEqual([row.rank_position for row in self.rows()], list(range(1, 101)))

    def test_repeat_is_idempotent_and_equal_cutoff_sees_late_commits(self):
        self.action()
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        self.service.aggregate_daily(as_of=self.now)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0].net_growth, 1)
        self.action(at=self.now - timedelta(minutes=1))
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        self.assertEqual(self.rows()[0].net_growth, 2)

    def test_newer_empty_snapshot_blocks_older_nonempty_calculation(self):
        self.action()
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        self.action(self.negative, at=self.now + timedelta(minutes=1))
        self.session.commit()
        later = self.now + timedelta(hours=1)
        self.assertEqual(self.service.aggregate_daily(as_of=later), 0)
        self.assertEqual(self.rows(), [])
        self.service.aggregate_daily(as_of=self.now)
        self.assertTrue(self.service.last_skipped)
        self.assertEqual(self.rows(), [])
        snapshot = self.session.get(ActivityChartSnapshot, (self.service.chart_kind, "daily", self.now.date()))
        self.assertEqual(snapshot.calculated_at.replace(tzinfo=UTC), later)

    def test_failure_after_delete_preserves_previous_chart_and_cutoff(self):
        self.action()
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        self.action()
        self.session.commit()

        def fail_journal(session, *_):
            if any(isinstance(row, self.model) for row in session.new):
                raise RuntimeError("chart insert failed")

        event.listen(self.session, "before_flush", fail_journal)
        try:
            with self.assertRaisesRegex(RuntimeError, "chart insert failed"):
                self.service.aggregate_daily(as_of=self.now + timedelta(hours=1))
        finally:
            event.remove(self.session, "before_flush", fail_journal)
        self.assertEqual(self.rows()[0].net_growth, 1)
        snapshot = self.session.get(ActivityChartSnapshot, (self.service.chart_kind, "daily", self.now.date()))
        self.assertEqual(snapshot.calculated_at.replace(tzinfo=UTC), self.now)

    def test_deleted_entities_are_filtered_before_ranking(self):
        self.action()
        remaining = self.create_entity(uuid4())
        self.action(entity_id=remaining)
        self.session.commit()
        entity = Album if self.model is AlbumChart else CreatorProfile
        self.session.execute(entity.__table__.delete().where(entity.id == self.target))
        self.session.commit()
        self.assertEqual(self.service.aggregate_daily(as_of=self.now), 1)
        self.assertEqual(getattr(self.rows()[0], self.entity_field), remaining)
        self.assertEqual(len(self.session.execute(select(UserActivityEvent)).scalars().all()), 2)

    def test_reused_session_refreshes_snapshot_from_database(self):
        self.action()
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        key = (self.service.chart_kind, "daily", self.now.date())
        cached = self.session.get(ActivityChartSnapshot, key)
        self.session.commit()
        with Session(self.engine) as other:
            snapshot = other.get(ActivityChartSnapshot, key)
            snapshot.calculated_at = self.now + timedelta(hours=2)
            other.commit()
        self.assertEqual(cached.calculated_at.replace(tzinfo=UTC), self.now)
        self.service.aggregate_daily(as_of=self.now+timedelta(hours=1))
        self.assertTrue(self.service.last_skipped)

    def test_invalid_cutoffs_and_future_periods_leave_snapshot_unchanged(self):
        with self.assertRaises(ValueError):
            self.service.aggregate_daily(as_of=self.now.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            self.service.aggregate_daily(self.now.date()+timedelta(days=1), as_of=self.now)
        with self.assertRaises(ValueError):
            self.service.aggregate("invalid", as_of=self.now)
        self.assertEqual(self.rows(), [])

    def test_task_refreshes_both_kinds_and_retry_repairs_partial_run(self):
        album_id = self.target if self.model is AlbumChart else uuid4()
        creator_id = self.target if self.model is CreatorChart else self.creator_id
        if self.model is CreatorChart:
            self.session.execute(insert(Album.__table__).values(
                id=album_id, creator_id=creator_id, cover_id=self.cover_id,
                album_name="Album", creator_name="Artist", total_tracks=1,
                year_release=2026, play_count=0, added_count=0,
            ))
        self.action(Type.ALBUM_SAVED, entity_id=album_id)
        self.action(Type.CREATOR_FOLLOWED, entity_id=creator_id)
        self.session.commit()
        periods = [(p, self.now.date()) for p in ChartPeriod]
        original = CreatorAggregationService.aggregate

        def fail_weekly(service, period, *args, **kwargs):
            if period == ChartPeriod.WEEKLY:
                raise RuntimeError("temporary weekly failure")
            return original(service, period, *args, **kwargs)

        with patch.object(tasks, "Session", side_effect=lambda _: Session(self.engine)):
            with patch.object(CreatorAggregationService, "aggregate", fail_weekly):
                with self.assertRaisesRegex(RuntimeError, "temporary weekly failure"):
                    tasks._refresh_charts(periods, self.now)
            result = tasks._refresh_charts(periods, self.now)
        self.assertEqual(result["status"], "success")
        for kind in ("albums", "creators"):
            for period in ChartPeriod:
                self.assertEqual(result["charts"][kind][period.value]["entities_processed"], 1)
                self.assertEqual(result["charts"][kind][period.value]["status"], "refreshed")
        for model in (AlbumChart, CreatorChart):
            rows = self.session.execute(select(model)).scalars().all()
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(row.net_growth == 1 for row in rows))


class AlbumAggregationTests(ActivityAggregationTests, TestCase):
    service_type = AlbumAggregationService
    model = AlbumChart
    entity_field = "album_id"
    positive = Type.ALBUM_SAVED
    negative = Type.ALBUM_UNSAVED


class CreatorAggregationTests(ActivityAggregationTests, TestCase):
    service_type = CreatorAggregationService
    model = CreatorChart
    entity_field = "creator_id"
    positive = Type.CREATOR_FOLLOWED
    negative = Type.CREATOR_UNFOLLOWED


class FrozenDatetime(datetime):
    instant = datetime(2026, 10, 7, 12, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)


class ActivityChartTaskTests(TestCase):
    def test_hourly_refresh_sends_all_periods_with_same_cutoff(self):
        with patch.object(tasks, "datetime", FrozenDatetime), patch.object(tasks, "_refresh_charts") as refresh:
            tasks.refresh_current_activity_charts_task.run()
        periods, as_of = refresh.call_args.args
        self.assertEqual(periods, [(p, FrozenDatetime.instant.date()) for p in ChartPeriod])
        self.assertEqual(as_of, FrozenDatetime.instant)

    def test_finalization_only_selects_just_completed_periods(self):
        for instant, expected in (
            (datetime(2026, 10, 7, tzinfo=UTC), [ChartPeriod.DAILY]),
            (datetime(2026, 10, 5, tzinfo=UTC), [ChartPeriod.DAILY, ChartPeriod.WEEKLY]),
            (datetime(2026, 10, 1, tzinfo=UTC), [ChartPeriod.DAILY, ChartPeriod.MONTHLY]),
            (datetime(2026, 6, 1, tzinfo=UTC), list(ChartPeriod)),
        ):
            with self.subTest(instant=instant), patch.object(FrozenDatetime, "instant", instant), \
                 patch.object(tasks, "datetime", FrozenDatetime), patch.object(tasks, "_refresh_charts") as refresh:
                tasks.finalize_completed_activity_charts_task.run()
            periods, as_of = refresh.call_args.args
            self.assertEqual([p for p, _ in periods], expected)
            self.assertTrue(all(d == instant.date()-timedelta(days=1) for _, d in periods))
            self.assertEqual(as_of, instant)

    def test_failures_retry_instead_of_returning_none(self):
        for task in (tasks.refresh_current_activity_charts_task, tasks.finalize_completed_activity_charts_task,
                     tasks.aggregate_activity_charts_task):
            args = ("daily", "2026-10-06") if task == tasks.aggregate_activity_charts_task else ()
            with self.subTest(task=task.name), patch.object(tasks, "_refresh_charts", side_effect=RuntimeError("db failed")), \
                 patch.object(task, "retry", side_effect=Retry()) as retry:
                with self.assertRaises(Retry):
                    task.run(*args)
                retry.assert_called_once()

    def test_manual_historical_recompute_and_invalid_args(self):
        with patch.object(tasks, "_refresh_charts") as refresh:
            tasks.aggregate_activity_charts_task.run("weekly", "2026-09-30")
            self.assertEqual(refresh.call_args.args[0], [(ChartPeriod.WEEKLY, date(2026, 9, 30))])
            with self.assertRaises(ValueError):
                tasks.aggregate_activity_charts_task.run("invalid", "2026-09-30")
            with self.assertRaises(ValueError):
                tasks.aggregate_activity_charts_task.run("daily", "bad-date")
            self.assertEqual(refresh.call_count, 1)

    def test_schedule_registration_and_queue(self):
        schedule = tasks.celery_app.conf.beat_schedule
        hourly = schedule["refresh_current_activity_charts"]
        nightly = schedule["finalize_completed_activity_charts"]
        self.assertEqual(hourly["schedule"].hour, set(range(24)))
        self.assertEqual(hourly["schedule"].minute, {15})
        self.assertEqual(nightly["schedule"].hour, {0})
        self.assertEqual(nightly["schedule"].minute, {10})
        self.assertEqual(hourly["options"]["queue"], "aggregation")
        self.assertEqual(nightly["options"]["queue"], "aggregation")
        self.assertIn("app.tasks.update_popular_entities", tasks.celery_app.conf.imports)


class ActivityChartMigrationTests(TestCase):
    def make_engine(self):
        return create_engine("sqlite://")

    def test_shared_snapshot_migration_preserves_entity_cutoffs_on_downgrade(self):
        engine = self.make_engine()
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine, tables=[
            User.__table__, CreatorProfile.__table__, AlbumsCover.__table__, Album.__table__, PlayEvent.__table__,
        ])
        migrations = []
        for filename in ("c82e43bd901a_add_album_and_creator_charts.py", "d935e4a27c61_share_chart_snapshots.py"):
            path = Path(__file__).resolve().parents[2] / "alembic/versions" / filename
            spec = importlib.util.spec_from_file_location(filename[:-3], path)
            migration = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migration)
            migrations.append(migration)
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            # The old database did not yet have this model's new index.
            connection.execute(text("DROP INDEX idx_playevent_played_at"))
            migrations[0].upgrade()
            cutoff = datetime(2026, 10, 7, 12, tzinfo=UTC)
            connection.execute(insert(ActivityChartSnapshot).values(
                chart_kind="albums", period_type="daily", period_start=cutoff.date(), calculated_at=cutoff,
            ))
            migrations[1].upgrade()
            connection.execute(insert(ActivityChartSnapshot).values(
                chart_kind="tracks", period_type="daily", period_start=cutoff.date(), calculated_at=cutoff,
            ))
            self.assertEqual({i["name"] for i in inspect(connection).get_indexes("playevent")}, {"idx_playevent_played_at"})
            migrations[1].downgrade()
            self.assertEqual(connection.execute(select(ActivityChartSnapshot.chart_kind)).scalars().all(), ["albums"])
            self.assertEqual(inspect(connection).get_indexes("playevent"), [])
            checks = inspect(connection).get_check_constraints("activitychartsnapshot")
            kind_check = next(c for c in checks if c["name"] == "ck_activity_snapshot_kind")
            self.assertNotIn("tracks", kind_check["sqltext"])
            migrations[0].downgrade()
            self.assertTrue(inspect(connection).has_table("playevent"))

    def test_upgrade_matches_models_and_downgrade_preserves_source_tables(self):
        engine = self.make_engine()
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine, tables=[
            User.__table__, CreatorProfile.__table__, AlbumsCover.__table__, Album.__table__,
        ])
        path = Path(__file__).resolve().parents[2] / "alembic/versions/c82e43bd901a_add_album_and_creator_charts.py"
        spec = importlib.util.spec_from_file_location("activity_chart_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = inspect(connection)
            for model in (AlbumChart, CreatorChart, ActivityChartSnapshot):
                name = model.__tablename__
                self.assertEqual({col["name"] for col in inspector.get_columns(name)}, set(model.__table__.columns.keys()))
                # PostgreSQL also reports unique constraints' backing indexes.
                self.assertEqual({idx["name"] for idx in inspector.get_indexes(name) if not idx.get("duplicates_constraint")},
                                 {idx.name for idx in model.__table__.indexes})
                expected_unique = {c.name for c in model.__table__.constraints if c.__class__.__name__ == "UniqueConstraint"}
                self.assertEqual({c["name"] for c in inspector.get_unique_constraints(name)}, expected_unique)
                expected = {c.name for c in model.__table__.constraints if c.__class__.__name__ == "CheckConstraint"}
                self.assertEqual({c["name"] for c in inspector.get_check_constraints(name)}, expected)
            migration.downgrade()
            self.assertTrue(inspect(connection).has_table("album"))
            self.assertTrue(inspect(connection).has_table("creatorprofile"))
            self.assertFalse(inspect(connection).has_table("albumchart"))
            self.assertFalse(inspect(connection).has_table("creatorchart"))
            self.assertFalse(inspect(connection).has_table("activitychartsnapshot"))
