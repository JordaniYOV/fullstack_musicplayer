import json
import os
from datetime import date, datetime, timedelta, timezone
from unittest import TestCase, main
from unittest.mock import MagicMock, patch
from uuid import uuid4

from celery.exceptions import Retry
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select
from sqlmodel import Session, create_engine

from app.core.services.aggregation import AggregationService
from app.core.redis import redis as redis_module
from app.models.albums import Album
from app.models.tracks import DailyTop, MonthlyTop, PlayEvent, Track, WeeklyTop
from app.tasks import update_popular_tracks as tasks


class FrozenDatetime(datetime):
    instant = datetime(2026, 10, 2, 23, 30, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        # Moscow's calendar date is already October 3; UTC is still October 2.
        instant = cls.instant
        return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)


class AggregationTimezoneTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        PlayEvent.__table__.create(self.engine)
        DailyTop.__table__.create(self.engine)
        self.session = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session.close)
        self.service = AggregationService(self.session)

    def test_daily_window_includes_start_and_excludes_next_day(self):
        target = date(2026, 10, 1)
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        track_id, listener_id = uuid4(), uuid4()
        self.session.add(DailyTop(
            chart_date=target - timedelta(days=1), track_id=track_id,
            rank_position=1,
        ))
        for played_at in (
            start - timedelta(seconds=1), start,
            start + timedelta(days=1, seconds=-1), start + timedelta(days=1),
        ):
            self.session.add(PlayEvent(
                track_id=track_id, user_id=listener_id,
                played_at=played_at, duration_listened=30,
            ))
        self.session.commit()

        self.assertEqual(self.service.aggregate_daily(target), 1)
        chart = self.session.execute(
            select(DailyTop).where(DailyTop.chart_date == target)
        ).scalar_one()
        self.assertEqual(chart.play_count, 2)
        self.assertEqual(chart.unique_listeners, 1)

    @patch("app.core.services.aggregation.datetime", FrozenDatetime)
    def test_default_daily_date_is_today_in_utc(self):
        track_id = uuid4()
        self.session.add(DailyTop(
            chart_date=date(2026, 10, 1), track_id=track_id, rank_position=1,
        ))
        self.session.add(PlayEvent(
            track_id=track_id, user_id=uuid4(),
            played_at=datetime(2026, 10, 2, 12, tzinfo=timezone.utc),
        ))
        self.session.commit()

        self.assertEqual(self.service.aggregate_daily(), 1)
        chart = self.session.execute(
            select(DailyTop).where(DailyTop.chart_date == date(2026, 10, 2))
        ).scalar_one()
        self.assertEqual(chart.play_count, 1)

    @patch("app.core.services.aggregation.datetime", FrozenDatetime)
    def test_cleanup_keeps_events_at_and_after_utc_cutoff(self):
        cutoff = FrozenDatetime.now(timezone.utc) - timedelta(days=30)
        for played_at in (cutoff - timedelta(seconds=1), cutoff, cutoff + timedelta(seconds=1)):
            self.session.add(PlayEvent(
                track_id=uuid4(), user_id=uuid4(), played_at=played_at,
            ))
        self.session.commit()

        self.assertEqual(self.service.cleanup_old_events(30), 1)
        remaining = self.session.execute(select(PlayEvent)).scalars().all()
        self.assertEqual(len(remaining), 2)

    def test_daily_task_aggregates_new_track_and_serializes_cache(self):
        Track.__table__.create(self.engine)
        Album.__table__.create(self.engine)
        album = Album(
            album_name="Test album", creator_name="Test artist",
            total_tracks=1, year_release=2026, creator_id=uuid4(), cover_id=uuid4(),
        )
        self.session.add(album)
        track = Track(
            title="Test track", duration_sec=60, creator="Test artist",
            genre="Rock", creator_id=uuid4(), album_id=album.id,
            created_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        )
        self.session.add(track)
        self.session.add(PlayEvent(
            track_id=track.id, user_id=uuid4(), duration_listened=30,
            played_at=datetime(2026, 10, 2, 12, tzinfo=timezone.utc),
        ))
        self.session.commit()
        track_id = str(track.id)
        redis = MagicMock()
        with (
            patch.object(tasks, "Session") as session_factory,
            patch.object(tasks, "get_sync_redis", return_value=redis),
            patch.object(tasks, "datetime", FrozenDatetime),
            patch("app.core.services.aggregation.datetime", FrozenDatetime),
        ):
            session_factory.return_value.__enter__.return_value = self.session
            result = tasks.aggregate_daily_task.run()

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["tracks_processed"], 1)
        redis.setex.assert_called_once()
        key, ttl, payload = redis.setex.call_args.args
        self.assertEqual(key, "charts:daily:2026-10-02")
        cached = json.loads(payload)
        self.assertEqual(cached["total_plays"], 1)
        self.assertEqual(cached["entries"][0]["track_id"], track_id)
        self.assertEqual(cached["entries"][0]["creator"], "Test artist")
        self.assertEqual(cached["entries"][0]["album"], "Test album")
        self.assertEqual(cached["entries"][0]["trend"], 0)


class DailyTaskDateTests(TestCase):
    def check_task(self, target_date_str, expected_date, should_cleanup):
        session = MagicMock()
        with (
            patch.object(tasks, "datetime", FrozenDatetime),
            patch.object(tasks, "Session") as session_factory,
            patch.object(tasks, "AggregationService") as aggregation_factory,
            patch.object(tasks, "ChartServiceSync") as chart_factory,
            patch.object(tasks, "ChartCacheServiceSync") as cache_factory,
            patch.object(tasks, "get_sync_redis", return_value=MagicMock()),
        ):
            session_factory.return_value.__enter__.return_value = session
            aggregation_factory.return_value.aggregate_daily.return_value = 2
            entries = [{"rank": 1}]
            chart_factory.return_value.get_daily.return_value = {
                "entries": entries, "total_plays": 10,
            }
            cache_factory.return_value.save_daily_chart.return_value = True

            result = tasks.aggregate_daily_task.run(target_date_str)

            aggregation_factory.return_value.aggregate_daily.assert_called_once_with(expected_date)
            chart_factory.return_value.get_daily.assert_called_once_with(expected_date)
            cache_factory.return_value.save_daily_chart.assert_called_once_with(expected_date, entries, 10)
            if should_cleanup:
                aggregation_factory.return_value.cleanup_old_events.assert_called_once_with(days=30)
            else:
                aggregation_factory.return_value.cleanup_old_events.assert_not_called()
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["date"], expected_date.isoformat())

    def test_default_date_is_used_for_current_aggregation_and_cache(self):
        self.check_task(None, date(2026, 10, 2), False)

    def test_explicit_date_is_preserved_without_cleanup(self):
        self.check_task("2026-09-20", date(2026, 9, 20), False)

    def test_explicit_yesterday_preserves_archive_without_cleanup(self):
        self.check_task("2026-10-01", date(2026, 10, 1), False)


class PeriodAggregationTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        for model in (DailyTop, WeeklyTop, MonthlyTop, Track, Album):
            model.__table__.create(self.engine)
        self.session = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session.close)
        self.track = Track(
            title="Period track", duration_sec=60, creator="Test artist",
            genre="Rock", creator_id=uuid4(),
            created_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        )
        self.session.add(self.track)
        self.session.commit()

    def check_period_task(self, kind, period, start, end, task_argument):
        sample_end = min(end, FrozenDatetime.instant.date()) if start <= FrozenDatetime.instant.date() else end
        for chart_date, plays in (
            (start - timedelta(days=1), 100), (start, 2),
            (sample_end, 3), (end + timedelta(days=1), 100),
        ):
            self.session.add(DailyTop(
                chart_date=chart_date, track_id=self.track.id,
                play_count=plays, unique_listeners=plays, rank_position=1,
            ))
        self.session.commit()
        redis = MagicMock()
        with (
            patch.object(tasks, "Session") as session_factory,
            patch.object(tasks, "get_sync_redis", return_value=redis),
            patch("app.core.services.aggregation.datetime", FrozenDatetime),
        ):
            session_factory.return_value.__enter__.return_value = self.session
            result = getattr(tasks, f"aggregate_{kind}_task").run(task_argument)

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["week" if kind == "weekly" else "month"], period)
        redis.setex.assert_called_once()
        key, ttl, payload = redis.setex.call_args.args
        self.assertEqual(key, f"charts:{kind}:{period}")
        cached = json.loads(payload)
        self.assertEqual(cached["period"], period)
        self.assertEqual(cached["total_plays"], 5)
        self.assertEqual(cached["entries"][0]["play_count"], 5)
        self.assertEqual(cached["entries"][0]["track_id"], str(self.track.id))
        self.assertNotIn("avg_listen_duration", cached["entries"][0])

        model = WeeklyTop if kind == "weekly" else MonthlyTop
        chart = self.session.execute(select(model)).scalar_one()
        start_dt = chart.week_start if kind == "weekly" else chart.month_start
        end_dt = chart.week_end if kind == "weekly" else chart.month_end
        self.assertEqual(start_dt, datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc))
        self.assertEqual(end_dt, datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc))

    def test_weekly_task_across_calendar_year(self):
        self.check_period_task("weekly", "2026-W52", date(2026, 12, 28), date(2027, 1, 3), "2026-W52")

    def test_weekly_task_uses_current_week_for_db_result_and_cache(self):
        self.check_period_task("weekly", "2026-W39", date(2026, 9, 28), date(2026, 10, 4), None)

    def test_monthly_task_december_excludes_following_year(self):
        self.check_period_task("monthly", "2026-12", date(2026, 12, 1), date(2026, 12, 31), "2026-12")

    def test_monthly_task_includes_leap_day(self):
        self.check_period_task("monthly", "2024-02", date(2024, 2, 1), date(2024, 2, 29), "2024-02")

    def test_monthly_task_uses_current_month_for_db_result_and_cache(self):
        self.check_period_task("monthly", "2026-10", date(2026, 10, 1), date(2026, 10, 31), None)

    def test_empty_weekly_and_monthly_tasks_still_cache_resolved_period(self):
        for kind, period in (("weekly", "2026-W39"), ("monthly", "2026-10")):
            with (
                self.subTest(kind=kind),
                patch.object(tasks, "Session") as session_factory,
                patch.object(tasks, "get_sync_redis", return_value=MagicMock()) as redis_factory,
                patch("app.core.services.aggregation.datetime", FrozenDatetime),
            ):
                session_factory.return_value.__enter__.return_value = self.session
                result = getattr(tasks, f"aggregate_{kind}_task").run()
                self.assertEqual(result["status"], "success")
                cached = json.loads(redis_factory.return_value.setex.call_args.args[2])
                self.assertEqual(cached["period"], period)
                self.assertEqual(cached["entries"], [])

    @patch("app.core.services.aggregation.datetime", FrozenDatetime)
    def test_services_use_current_period_when_called_without_arguments(self):
        self.session.add(DailyTop(
            chart_date=date(2026, 10, 2), track_id=self.track.id,
            play_count=2, unique_listeners=1, rank_position=1,
        ))
        self.session.commit()
        service = AggregationService(self.session)
        self.assertEqual(service.aggregate_weekly(), 1)
        self.assertEqual(service.aggregate_monthly(), 1)
        self.assertEqual(self.session.execute(select(WeeklyTop)).scalar_one().year_week, "2026-W39")
        self.assertEqual(self.session.execute(select(MonthlyTop)).scalar_one().year_month, "2026-10")


class TaskCacheFailureTests(TestCase):
    def check_cache_failure(self, kind, exhausted):
        task = getattr(tasks, f"aggregate_{kind}_task")
        period = {"daily": "2026-09-20", "weekly": "2026-W38", "monthly": "2026-09"}[kind]
        redis = MagicMock()
        redis.setex.side_effect = RedisConnectionError("Redis unavailable")
        with (
            patch.object(tasks, "Session"),
            patch.object(AggregationService, f"aggregate_{kind}", return_value=0),
            patch.object(tasks, "ChartServiceSync") as chart_factory,
            patch.object(tasks, "get_sync_redis", return_value=redis) as redis_factory,
        ):
            getattr(chart_factory.return_value, f"get_{kind}").return_value = {
                "entries": [], "total_plays": 0,
            }
            if exhausted:
                result = task.apply(args=[period], retries=task.max_retries, throw=False)
                self.assertTrue(result.failed())
                self.assertIsInstance(result.result, RuntimeError)
                self.assertIn(f"Failed to cache {kind} chart", str(result.result))
            else:
                with patch.object(task, "retry", side_effect=Retry()) as retry:
                    with self.assertRaises(Retry):
                        task.run(period)
                    retry.assert_called_once()
                    self.assertIsInstance(retry.call_args.kwargs["exc"], RuntimeError)
            redis_factory.assert_called_once()
            redis.setex.assert_called_once()

    def test_cache_failure_retries_each_task_instead_of_returning_none(self):
        for kind in ("daily", "weekly", "monthly"):
            with self.subTest(kind=kind):
                self.check_cache_failure(kind, exhausted=False)

    def test_exhausted_cache_retries_mark_each_task_failed(self):
        for kind in ("daily", "weekly", "monthly"):
            with self.subTest(kind=kind):
                self.check_cache_failure(kind, exhausted=True)


class SyncRedisInitializationTests(TestCase):
    def test_client_is_initialized_from_worker_url_and_reused(self):
        with (
            patch.object(redis_module, "sync_redis_client", None),
            patch.dict(os.environ, {"REDIS_URL": "redis://test-redis:6379/4"}),
        ):
            client = redis_module.get_sync_redis()
            self.addCleanup(client.close)
            self.assertIs(redis_module.get_sync_redis(), client)
            options = client.connection_pool.connection_kwargs
            self.assertEqual(options["host"], "test-redis")
            self.assertEqual(options["db"], 4)
            self.assertTrue(options["decode_responses"])
            # Construct the connection without opening a socket, validating kwargs.
            client.connection_pool.connection_class(**options)

    def test_client_uses_settings_url_when_worker_url_is_absent(self):
        with (
            patch.object(redis_module, "sync_redis_client", None),
            patch.object(redis_module.settings, "redis_url", "redis://fallback-redis:6380/2"),
            patch.dict(os.environ, {}, clear=True),
        ):
            client = redis_module.get_sync_redis()
            self.addCleanup(client.close)
            options = client.connection_pool.connection_kwargs
            self.assertEqual(options["host"], "fallback-redis")
            self.assertEqual(options["port"], 6380)
            self.assertEqual(options["db"], 2)


class PeriodResolutionTests(TestCase):
    @patch("app.core.services.aggregation.datetime", FrozenDatetime)
    def test_previous_periods_on_sunday_and_at_year_boundary(self):
        for instant, week, month in (
            (datetime(2026, 10, 4, 12, tzinfo=timezone.utc), "2026-W38", "2026-09"),
            (datetime(2027, 1, 1, 0, tzinfo=timezone.utc), "2026-W51", "2026-12"),
            (datetime(2027, 1, 4, 0, tzinfo=timezone.utc), "2026-W52", "2026-12"),
        ):
            with self.subTest(instant=instant), patch.object(FrozenDatetime, "instant", instant):
                self.assertEqual(AggregationService.resolve_week(completed=True), week)
                self.assertEqual(AggregationService.resolve_month(completed=True), month)


if __name__ == "__main__":
    main()
