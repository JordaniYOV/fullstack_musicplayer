"""Shared lifecycle and full-source track aggregation regressions."""

from datetime import date, datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import delete, event, select
from sqlmodel import Session, create_engine

from app.core.services.aggregation import AggregationBase, AggregationService, AlbumAggregationService
from app.core.services.aggregation.base import AggregationExecutionError, AggregationValidationError
from app.core.services.aggregation.charts import PLAY_EVENT_RETENTION_DAYS
from app.models.activity_charts import ActivityChartSnapshot
from app.models.tracks import DailyTop, MonthlyTop, PlayEvent, WeeklyTop, Track
from app.tasks import update_popular_tracks as tasks
from app.tasks import update_popular_entities as entity_tasks


UTC = timezone.utc


class TrackAggregationTests(TestCase):
    def make_engine(self):
        return create_engine("sqlite://")

    def setUp(self):
        self.engine = self.make_engine()
        for model in (Track, PlayEvent, DailyTop, WeeklyTop, MonthlyTop, ActivityChartSnapshot):
            model.__table__.create(self.engine, checkfirst=True)
        self.session = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session.close)
        self.service = AggregationService(self.session)
        self.now = datetime(2026, 10, 7, 13, tzinfo=UTC)
        self.track = uuid4()

    def play(self, track=None, *, at=None, user=None):
        track_id = track or self.track
        if self.session.get(Track, track_id) is None:
            self.session.add(Track(id=track_id, title="Track", creator="Artist", genre="Rock",
                                   duration_sec=60, creator_id=uuid4(), created_at=self.now))
        self.session.add(PlayEvent(track_id=track_id, user_id=user or uuid4(),
                                   played_at=at or self.now - timedelta(minutes=1)))

    def test_deleted_tracks_are_filtered_before_limit_in_all_periods(self):
        removed = []
        for _ in range(100):
            identifier = uuid4()
            removed.append(identifier)
            for _ in range(5):
                self.play(identifier)
        self.play()
        self.session.commit()
        self.session.execute(delete(Track).where(Track.id.in_(removed)))
        self.session.commit()
        for method, model in ((self.service.aggregate_daily, DailyTop),
                              (self.service.aggregate_weekly, WeeklyTop),
                              (self.service.aggregate_monthly, MonthlyTop)):
            with self.subTest(model=model):
                self.assertEqual(method(as_of=self.now), 1)
                row = self.session.execute(select(model)).scalar_one()
                self.assertEqual((row.track_id, row.play_count), (self.track, 1))

    def test_period_top_includes_track_outside_every_daily_top(self):
        # 100 different competitors each day outrank the candidate that day.
        # Across the period the candidate has six plays; each competitor has four.
        for day in (5, 6):
            instant = datetime(2026, 10, day, 12, tzinfo=UTC)
            for _ in range(3):
                self.play(at=instant)
            for _ in range(100):
                competitor = uuid4()
                for _ in range(4):
                    self.play(competitor, at=instant)
        self.session.commit()
        for day in (5, 6):
            self.service.aggregate_daily(date(2026, 10, day), as_of=self.now)
        self.assertNotIn(self.track, self.session.execute(select(DailyTop.track_id)).scalars().all())
        self.service.aggregate_weekly(as_of=self.now)
        self.service.aggregate_monthly(as_of=self.now)
        for model in (WeeklyTop, MonthlyTop):
            first = self.session.execute(select(model).where(model.rank_position == 1)).scalar_one()
            self.assertEqual((first.track_id, first.play_count), (self.track, 6))

    def test_listener_is_distinct_across_whole_period_and_cutoff_is_exclusive(self):
        listener = uuid4()
        for instant in (self.now - timedelta(days=1), self.now - timedelta(minutes=1), self.now):
            self.play(at=instant, user=listener)
        self.session.commit()
        self.service.aggregate_weekly(as_of=self.now)
        self.service.aggregate_monthly(as_of=self.now)
        for model in (WeeklyTop, MonthlyTop):
            row = self.session.execute(select(model)).scalar_one()
            self.assertEqual((row.play_count, row.unique_listeners), (2, 1))

    def test_empty_newer_track_snapshot_blocks_stale_writer(self):
        self.play()
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        self.session.execute(delete(PlayEvent))
        self.session.commit()
        later = self.now + timedelta(hours=1)
        self.service.aggregate_daily(as_of=later)
        self.play()
        self.session.commit()
        self.assertEqual(self.service.aggregate_daily(as_of=self.now), 0)
        self.assertTrue(self.service.last_skipped)
        self.assertEqual(self.session.execute(select(DailyTop)).scalars().all(), [])
        snapshot = self.session.get(ActivityChartSnapshot, ("tracks", "daily", self.now.date()))
        self.assertEqual(snapshot.calculated_at.replace(tzinfo=UTC), later)
        # Equal cutoff permits late commits and resets the skipped flag.
        self.assertEqual(self.service.aggregate_daily(as_of=later), 1)
        self.assertFalse(self.service.last_skipped)

    def test_insert_failure_rolls_back_chart_and_snapshot_and_keeps_cause(self):
        self.play()
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        self.play()
        self.session.commit()
        failure = RuntimeError("chart insert failed")

        def fail_flush(session, *_):
            if any(isinstance(row, DailyTop) for row in session.new):
                raise failure

        event.listen(self.session, "before_flush", fail_flush)
        try:
            with self.assertRaises(AggregationExecutionError) as caught:
                self.service.aggregate_daily(as_of=self.now + timedelta(hours=1))
            self.assertIs(caught.exception.__cause__, failure)
        finally:
            event.remove(self.session, "before_flush", fail_flush)
        row = self.session.execute(select(DailyTop)).scalar_one()
        self.assertEqual(row.play_count, 1)
        snapshot = self.session.get(ActivityChartSnapshot, ("tracks", "daily", self.now.date()))
        self.assertEqual(snapshot.calculated_at.replace(tzinfo=UTC), self.now)

    def test_ties_use_uuid_order(self):
        for identifier in (UUID(int=3), UUID(int=1), UUID(int=2)):
            self.play(identifier)
        self.session.commit()
        self.service.aggregate_daily(as_of=self.now)
        ids = self.session.execute(select(DailyTop.track_id).order_by(DailyTop.rank_position)).scalars().all()
        self.assertEqual(ids, [UUID(int=i) for i in (1, 2, 3)])

    def test_default_cleanup_retains_previous_and_current_calendar_month(self):
        # At the end of a 31-day month the previous month's first day is 61 days old.
        now = datetime(2026, 8, 31, 23, tzinfo=UTC)
        cutoff = now - timedelta(days=64)
        for instant in (cutoff - timedelta(seconds=1), cutoff, datetime(2026, 7, 1, tzinfo=UTC)):
            self.play(at=instant)
        self.session.commit()
        with patch.object(AggregationBase, "utc_now", return_value=now):
            self.assertEqual(self.service.cleanup_old_events(), 1)
        self.assertEqual(len(self.session.execute(select(PlayEvent)).scalars().all()), 2)
        self.assertEqual(PLAY_EVENT_RETENTION_DAYS, 64)
        with patch.object(tasks, "Session") as factory, patch.object(tasks, "AggregationService") as service:
            service.return_value.cleanup_old_events.return_value = 0
            self.assertEqual(tasks.clean_up_task.run()["days"], 64)
            service.return_value.cleanup_old_events.assert_called_once_with(64)

    def test_future_and_naive_cutoffs_and_invalid_period_keys_are_permanent(self):
        for method, target, instant in (
            (self.service.aggregate_daily, self.now.date() + timedelta(days=1), self.now),
            (self.service.aggregate_weekly, "2026-W53", self.now),
            (self.service.aggregate_monthly, "2026-13", self.now),
            (self.service.aggregate_monthly, "2026-1", self.now),
            (self.service.aggregate_weekly, None, self.now.replace(tzinfo=None)),
            (self.service.aggregate_monthly, None, self.now.replace(tzinfo=None)),
        ):
            with self.subTest(target=target, instant=instant), self.assertRaises(AggregationValidationError):
                method(target, as_of=instant)
        self.assertEqual(self.session.execute(select(ActivityChartSnapshot)).scalars().all(), [])


class AggregationContractTests(TestCase):
    def test_base_is_abstract_and_logger_identifies_child_service(self):
        with self.assertRaises(TypeError):
            AggregationBase(None)
        with patch("app.core.services.aggregation.base.get_logger") as logger:
            AlbumAggregationService(None)
            logger.assert_called_once_with("app.core.services.aggregation.albums",
                                           service="AlbumAggregationService", chart_kind="albums")

    def test_validation_failures_do_not_retry_tasks(self):
        for module, names in ((tasks, ("refresh_current_charts_task", "finalize_completed_charts_task")),
                              (entity_tasks, ("refresh_current_activity_charts_task",
                                              "finalize_completed_activity_charts_task"))):
            for name in names:
                task = getattr(module, name)
                with self.subTest(task=name), patch.object(module, "_refresh_charts", side_effect=AggregationValidationError("future")), \
                     patch.object(task, "retry") as retry:
                    with self.assertRaises(AggregationValidationError):
                        task.run()
                    retry.assert_not_called()
