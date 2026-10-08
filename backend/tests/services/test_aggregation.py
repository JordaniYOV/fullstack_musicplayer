import json
import os
from datetime import date, datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase, TestCase, main
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from celery.exceptions import Retry
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, select
from sqlmodel import Session, create_engine

from app.core.services.aggregation import AggregationService
from app.core.services.charts import ChartServiceAsync
from app.core.redis.cache_chart import ChartCacheServiceSync
from app.core.redis import redis as redis_module
from app.models.activity_charts import ActivityChartSnapshot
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
        ActivityChartSnapshot.__table__.create(self.engine)
        Track.__table__.create(self.engine)
        self.session = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session.close)
        self.service = AggregationService(self.session)

        @event.listens_for(self.session, "before_flush")
        def ensure_event_tracks(session, *_):
            identifiers = set(session.execute(select(Track.id)).scalars().all())
            identifiers.update(row.id for row in session.new if isinstance(row, Track))
            for row in list(session.new):
                if isinstance(row, PlayEvent) and row.track_id not in identifiers:
                    session.add(Track(id=row.track_id, title="Track", creator="Artist", genre="Rock",
                                      duration_sec=60, creator_id=uuid4(), created_at=row.played_at))
                    identifiers.add(row.track_id)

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

    @patch("app.core.services.aggregation.base.datetime", FrozenDatetime)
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

    @patch("app.core.services.aggregation.base.datetime", FrozenDatetime)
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
            patch("app.core.services.aggregation.base.datetime", FrozenDatetime),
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

    def test_current_day_cutoff_and_repeat_include_late_arrival_once(self):
        as_of = datetime(2026, 10, 2, 13, 10, tzinfo=timezone.utc)
        track_id = uuid4()
        for played_at in (as_of - timedelta(minutes=1), as_of, as_of + timedelta(minutes=1)):
            self.session.add(PlayEvent(track_id=track_id, user_id=uuid4(), played_at=played_at))
        self.session.commit()
        self.service.aggregate_daily(as_of=as_of)
        self.assertEqual(self.session.execute(select(DailyTop)).scalar_one().play_count, 1)
        self.session.add(PlayEvent(
            track_id=track_id, user_id=uuid4(), played_at=as_of - timedelta(minutes=2),
        ))
        self.session.commit()
        self.service.aggregate_daily(as_of=as_of)
        self.service.aggregate_daily(as_of=as_of)
        chart = self.session.execute(select(DailyTop)).scalar_one()
        self.assertEqual(chart.chart_date, as_of.date())
        self.assertEqual(chart.play_count, 2)

    def test_as_of_requires_timezone_and_uses_utc_calendar_date(self):
        with self.assertRaisesRegex(ValueError, "timezone"):
            self.service.aggregate_daily(as_of=datetime(2026, 10, 3))
        instant = datetime(2026, 10, 3, 1, tzinfo=timezone(timedelta(hours=3)))
        self.session.add(PlayEvent(
            track_id=uuid4(), user_id=uuid4(),
            played_at=datetime(2026, 10, 2, 21, tzinfo=timezone.utc),
        ))
        self.session.commit()
        self.service.aggregate_daily(as_of=instant)
        chart = self.session.execute(select(DailyTop)).scalar_one()
        self.assertEqual(chart.chart_date, date(2026, 10, 2))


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
        for model in (DailyTop, WeeklyTop, MonthlyTop, Track, Album, PlayEvent, ActivityChartSnapshot):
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
        instant = (datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
                   if start > FrozenDatetime.instant.date() else FrozenDatetime.instant)
        sample_end = min(end, instant.date())
        for chart_date, plays in (
            (start - timedelta(days=1), 100), (start, 2),
            (sample_end, 3), (end + timedelta(days=1), 100),
        ):
            for _ in range(plays):
                self.session.add(PlayEvent(
                    track_id=self.track.id, user_id=uuid4(),
                    played_at=datetime.combine(chart_date, datetime.min.time(), tzinfo=timezone.utc),
                ))
        self.session.commit()
        redis = MagicMock()
        with (
            patch.object(tasks, "Session") as session_factory,
            patch.object(tasks, "get_sync_redis", return_value=redis),
            patch.object(FrozenDatetime, "instant", instant),
            patch("app.core.services.aggregation.base.datetime", FrozenDatetime),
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
        # SQLite strips offsets in some SQLModel versions; stored dates are UTC.
        if start_dt.utcoffset() is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        if end_dt.utcoffset() is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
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
                patch("app.core.services.aggregation.base.datetime", FrozenDatetime),
            ):
                session_factory.return_value.__enter__.return_value = self.session
                result = getattr(tasks, f"aggregate_{kind}_task").run()
                self.assertEqual(result["status"], "success")
                cached = json.loads(redis_factory.return_value.setex.call_args.args[2])
                self.assertEqual(cached["period"], period)
                self.assertEqual(cached["entries"], [])

    @patch("app.core.services.aggregation.base.datetime", FrozenDatetime)
    def test_services_use_current_period_when_called_without_arguments(self):
        self.session.add(PlayEvent(
            track_id=self.track.id, user_id=uuid4(),
            played_at=datetime(2026, 10, 2, 12, tzinfo=timezone.utc),
        ))
        self.session.commit()
        service = AggregationService(self.session)
        self.assertEqual(service.aggregate_weekly(), 1)
        self.assertEqual(service.aggregate_monthly(), 1)
        self.assertEqual(self.session.execute(select(WeeklyTop)).scalar_one().year_week, "2026-W39")
        self.assertEqual(self.session.execute(select(MonthlyTop)).scalar_one().year_month, "2026-10")

    def test_hourly_refresh_updates_today_before_week_and_month_without_duplicates(self):
        for _ in range(7):
            self.session.add(PlayEvent(track_id=self.track.id, user_id=uuid4(),
                                      played_at=datetime(2026, 10, 1, 12, tzinfo=timezone.utc)))
        for played_at in (
            datetime(2026, 10, 2, 12, tzinfo=timezone.utc),
            datetime(2026, 10, 2, 13, tzinfo=timezone.utc),
            FrozenDatetime.instant + timedelta(minutes=1),
        ):
            self.session.add(PlayEvent(track_id=self.track.id, user_id=uuid4(), played_at=played_at))
        self.session.commit()
        redis = MagicMock()
        with (
            patch.object(tasks, "Session") as session_factory,
            patch.object(tasks, "get_sync_redis", return_value=redis),
            patch.object(tasks, "datetime", FrozenDatetime),
        ):
            session_factory.return_value.__enter__.return_value = self.session
            for _ in range(2):
                result = tasks.refresh_current_charts_task.run()
                self.assertEqual(result["status"], "success")
        daily = self.session.execute(select(DailyTop).where(DailyTop.chart_date == date(2026, 10, 2))).scalar_one()
        self.assertEqual(daily.play_count, 2)
        self.assertEqual(self.session.execute(select(WeeklyTop)).scalar_one().play_count, 9)
        self.assertEqual(self.session.execute(select(MonthlyTop)).scalar_one().play_count, 9)
        cached = [json.loads(call.args[2]) for call in redis.setex.call_args_list]
        self.assertEqual([chart["type"] for chart in cached], ["daily", "weekly", "monthly"] * 2)
        self.assertEqual([chart["total_plays"] for chart in cached], [2, 9, 9] * 2)

    def test_nightly_finalization_updates_completed_day_before_week_and_month(self):
        instant = datetime(2026, 6, 1, 0, 5, tzinfo=timezone.utc)
        for day, plays in ((date(2026, 5, 1), 5), (date(2026, 5, 25), 3)):
            for _ in range(plays):
                self.session.add(PlayEvent(
                    track_id=self.track.id, user_id=uuid4(),
                    played_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
                ))
        for played_at in (
            datetime(2026, 5, 31, 12, tzinfo=timezone.utc),
            datetime(2026, 5, 31, 23, 59, tzinfo=timezone.utc),
            datetime(2026, 6, 1, tzinfo=timezone.utc),
        ):
            self.session.add(PlayEvent(track_id=self.track.id, user_id=uuid4(), played_at=played_at))
        self.session.commit()
        with (
            patch.object(tasks, "Session") as session_factory,
            patch.object(tasks, "get_sync_redis", return_value=MagicMock()),
            patch.object(tasks, "datetime", FrozenDatetime),
            patch.object(FrozenDatetime, "instant", instant),
        ):
            session_factory.return_value.__enter__.return_value = self.session
            result = tasks.finalize_completed_charts_task.run()
        self.assertEqual(result["charts"]["daily"]["period"], "2026-05-31")
        self.assertEqual(result["charts"]["weekly"]["period"], "2026-W21")
        self.assertEqual(result["charts"]["monthly"]["period"], "2026-05")
        self.assertEqual(self.session.execute(select(WeeklyTop)).scalar_one().play_count, 5)
        self.assertEqual(self.session.execute(select(MonthlyTop)).scalar_one().play_count, 10)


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
    @patch("app.core.services.aggregation.base.datetime", FrozenDatetime)
    def test_previous_periods_on_sunday_and_at_year_boundary(self):
        for instant, week, month in (
            (datetime(2026, 10, 4, 12, tzinfo=timezone.utc), "2026-W38", "2026-09"),
            (datetime(2027, 1, 1, 0, tzinfo=timezone.utc), "2026-W51", "2026-12"),
            (datetime(2027, 1, 4, 0, tzinfo=timezone.utc), "2026-W52", "2026-12"),
        ):
            with self.subTest(instant=instant), patch.object(FrozenDatetime, "instant", instant):
                self.assertEqual(AggregationService.resolve_week(completed=True), week)
                self.assertEqual(AggregationService.resolve_month(completed=True), month)

    def test_current_week_key_stays_stable_across_new_year(self):
        for today in (date(2026, 12, 28), date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 3)):
            with self.subTest(today=today):
                self.assertEqual(AggregationService.resolve_week(today=today), "2026-W52")
        self.assertEqual(AggregationService.resolve_week(today=date(2027, 1, 4)), "2027-W01")


class ChartScheduleTests(TestCase):
    def test_beat_schedules_hourly_refresh_and_nightly_finalization(self):
        schedule = tasks.celery_app.conf.beat_schedule
        hourly = schedule["refresh_current_charts"]
        self.assertEqual(hourly["task"], tasks.refresh_current_charts_task.name)
        self.assertEqual(hourly["schedule"].minute, {10})
        self.assertEqual(hourly["schedule"].hour, set(range(24)))
        nightly = schedule["finalize_completed_charts"]
        self.assertEqual(nightly["task"], tasks.finalize_completed_charts_task.name)
        self.assertEqual(nightly["schedule"].minute, {5})
        self.assertEqual(nightly["schedule"].hour, {0})
        self.assertEqual(schedule["cleanup_old_play_events"]["task"], tasks.clean_up_task.name)

    def test_nightly_refresh_only_finalizes_periods_that_just_ended(self):
        for instant, expected_kinds in (
            (datetime(2026, 10, 2, 0, 5, tzinfo=timezone.utc), ["daily"]),
            (datetime(2026, 10, 5, 0, 5, tzinfo=timezone.utc), ["daily", "weekly"]),
            (datetime(2026, 10, 1, 0, 5, tzinfo=timezone.utc), ["daily", "monthly"]),
        ):
            with (
                self.subTest(instant=instant),
                patch.object(FrozenDatetime, "instant", instant),
                patch.object(tasks, "datetime", FrozenDatetime),
                patch.object(tasks, "_refresh_charts", return_value={"status": "success"}) as refresh,
            ):
                self.assertEqual(tasks.finalize_completed_charts_task.run()["status"], "success")
                periods, cutoff = refresh.call_args.args
                self.assertEqual([kind for kind, period in periods], expected_kinds)
                self.assertEqual(periods[0][1], instant.date() - timedelta(days=1))
                self.assertEqual(cutoff, instant)


class CurrentChartReadTests(IsolatedAsyncioTestCase):
    async def test_worker_cache_is_read_by_api_for_all_current_periods(self):
        stored = {}
        sync_redis = MagicMock()
        sync_redis.setex.side_effect = lambda key, ttl, payload: stored.__setitem__(key, payload)
        writer = ChartCacheServiceSync(sync_redis)
        session = AsyncMock()
        async_redis = AsyncMock()
        async_redis.get.side_effect = stored.get
        reader = ChartServiceAsync(session, async_redis)
        entries = [{
            "rank": rank, "track_id": str(uuid4()), "title": "Test track",
            "creator": "Test artist", "play_count": plays, "unique_listeners": 1,
        } for rank, plays in ((1, 5), (2, 3))]
        with (
            patch("app.core.services.charts.datetime", FrozenDatetime),
            patch("app.core.services.aggregation.base.datetime", FrozenDatetime),
        ):
            for kind, period in (("daily", date(2026, 10, 2)), ("weekly", "2026-W39"), ("monthly", "2026-10")):
                with self.subTest(kind=kind):
                    self.assertTrue(getattr(writer, f"save_{kind}_chart")(period, entries, 8))
                    result = await getattr(reader, f"get_{kind}_chart")(limit=1)
                    self.assertEqual(result.chart_type, kind)
                    self.assertEqual(result.period, str(period))
                    self.assertEqual(len(result.entries), 1)
                    self.assertEqual(result.total_plays, 8)
                    self.assertIsNotNone(result.generated_at.utcoffset())
        session.execute.assert_not_awaited()

    async def test_period_cache_miss_reads_correct_previous_rank_table(self):
        track = Track(id=uuid4(), title="Test track", creator="Test artist")
        for kind, period, top, previous_period in (
            ("weekly", "2026-W39", WeeklyTop(rank_position=1, play_count=5, unique_listeners=1), "2026-W38"),
            ("monthly", "2026-10", MonthlyTop(rank_position=1, play_count=5, unique_listeners=1), "2026-09"),
        ):
            with self.subTest(kind=kind):
                session = AsyncMock()
                rows = MagicMock()
                rows.all.return_value = [(top, track)]
                previous = MagicMock()
                previous.scalar_one_or_none.return_value = 2
                session.execute.side_effect = [rows, previous]
                redis = AsyncMock()
                redis.get.return_value = None
                reader = ChartServiceAsync(session, redis)
                response = await getattr(reader, f"get_{kind}_chart")(period)
                self.assertEqual(response.entries[0].previous_rank, 2)
                query = session.execute.call_args.args[0]
                self.assertIn(previous_period, query.compile().params.values())
                self.assertIn(kind + "top", str(query))


if __name__ == "__main__":
    main()
