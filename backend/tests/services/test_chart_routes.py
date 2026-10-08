"""Entity chart endpoints with real SQL and injected isolated services."""

import json
from datetime import date, datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from sqlalchemy import insert
from sqlalchemy.exc import OperationalError
from sqlmodel import SQLModel

import test_album_popular as fixtures
from app.api.deps import get_album_service, get_chart_service, get_creator_service, get_db, get_redis
from app.api.routes.auth.charts import router
from app.core.services.charts import ChartServiceAsync
from app.core.services.creator import CreatorService
from app.models.activity_charts import CreatorChart, ChartPeriod
from app.models.creator import CreatorProfile
from app.models.tracks import Track, DailyTop, WeeklyTop, MonthlyTop
from app.models.users import User


UTC = timezone.utc


class ChartReadTests(IsolatedAsyncioTestCase):
    album = fixtures.PopularAlbumTests.album
    chart = fixtures.PopularAlbumTests.chart

    async def asyncSetUp(self):
        await fixtures.PopularAlbumTests.asyncSetUp(self)
        async with self.engine.begin() as connection:
            await connection.run_sync(lambda conn: SQLModel.metadata.create_all(conn, tables=[
                Track.__table__, DailyTop.__table__, WeeklyTop.__table__, MonthlyTop.__table__, CreatorChart.__table__,
            ]))
        self.redis = AsyncMock()
        self.redis.get.return_value = None
        self.track_service = ChartServiceAsync(self.session, self.redis)
        self.creator_service = CreatorService(self.session)
        self.app.include_router(router, prefix="/auth")
        self.app.dependency_overrides[get_chart_service] = lambda: self.track_service
        self.app.dependency_overrides[get_creator_service] = lambda: self.creator_service

    async def track(self):
        identifier = uuid4()
        await self.session.execute(insert(Track.__table__).values(
            id=identifier, title="Track", creator="Artist", genre="Rock", duration_sec=90,
            creator_id=self.creator, created_at=self.now,
        ))
        return identifier

    async def creator_profile(self, *, followers=0):
        user, creator = uuid4(), uuid4()
        await self.session.execute(insert(User.__table__).values(
            id=user, email=f"{user.hex}@example.com", hashed_password="private hash", created_at=self.now,
            role="user", is_active=True, has_subscription=False,
        ))
        await self.session.execute(insert(CreatorProfile.__table__).values(
            id=creator, user_id=user, name="Creator", hashed_password="private hash", type="ARTIST",
            verified=False, followers=followers, monthly_listeners=0, total_plays=0,
        ))
        return creator

    def creator_chart(self, identifier, *, rank=1, score=1, period="daily", start=date(2026, 10, 8)):
        self.session.add(CreatorChart(
            creator_id=identifier, period_type=period, period_start=start,
            positive_count=score+1, negative_count=1, net_growth=score,
            rank_position=rank, calculated_at=self.now,
        ))

    async def test_album_chart_contains_growth_metrics_and_legacy_shape_is_preserved(self):
        identifier = await self.album(plays=900)
        await self.chart(identifier, score=3)
        await self.session.commit()
        response = await self.client.get("/auth/charts/albums")
        self.assertEqual(response.status_code, 200)
        entry = response.json()[0]
        self.assertEqual((entry["id"], entry["rank_position"], entry["net_growth"], entry["play_count"]),
                         (str(identifier), 1, 3, 900))
        self.assertEqual(entry["period_start"], "2026-10-08")
        self.assertEqual(datetime.fromisoformat(entry["calculated_at"]), self.now)
        legacy = await self.client.get("/auth/albums/popular")
        self.assertEqual(legacy.status_code, 200)
        self.assertNotIn("net_growth", legacy.json()[0])
        self.assertEqual(legacy.json()[0]["id"], entry["id"])

    async def test_creators_rank_by_net_follows_and_never_expose_credentials(self):
        second = await self.creator_profile(followers=10000)
        first = await self.creator_profile(followers=5)
        self.creator_chart(second, rank=2)
        self.creator_chart(first, score=4)
        await self.session.commit()
        response = await self.client.get("/auth/charts/creators", params={"limit": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([e["id"] for e in response.json()], [str(first)])
        entry = response.json()[0]
        self.assertEqual((entry["positive_count"], entry["negative_count"], entry["net_growth"]), (5, 1, 4))
        self.assertEqual(entry["followers"], 5)
        self.assertNotIn("hashed_password", entry)
        self.assertNotIn("user_id", entry)
        self.assertEqual(datetime.fromisoformat(entry["calculated_at"]), self.now)
        response = await self.client.get("/auth/charts/creators")
        self.assertEqual([e["id"] for e in response.json()], [str(first), str(second)])

    async def test_creator_week_and_month_dates_select_only_requested_period(self):
        identifier = await self.creator_profile()
        self.creator_chart(identifier, period="weekly", start=date(2026, 10, 5))
        self.creator_chart(identifier, period="monthly", start=date(2026, 10, 1))
        self.creator_chart(identifier, score=99, start=date(2026, 10, 7))
        await self.session.commit()
        for period, start in (("weekly", "2026-10-05"), ("monthly", "2026-10-01")):
            with self.subTest(period=period):
                response = await self.client.get("/auth/charts/creators", params={"period": period, "chart_date": "2026-10-07"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()[0]["period_start"], start)
                self.assertEqual(response.json()[0]["net_growth"], 1)

    async def test_creators_default_date_is_utc(self):
        identifier = await self.creator_profile()
        self.creator_chart(identifier, start=date(2026, 10, 7))
        await self.session.commit()
        with patch.object(fixtures.FrozenDatetime, "instant", datetime(2026, 10, 8, 1, tzinfo=timezone(timedelta(hours=3)))):
            response = await self.client.get("/auth/charts/creators")
        self.assertEqual([e["id"] for e in response.json()], [str(identifier)])

    async def test_track_route_selects_each_period_and_keeps_previous_rank(self):
        identifier = await self.track()
        self.session.add(DailyTop(track_id=identifier, chart_date=date(2026, 10, 7), rank_position=2))
        self.session.add(DailyTop(track_id=identifier, chart_date=date(2026, 10, 8), rank_position=1, play_count=3))
        self.session.add(WeeklyTop(track_id=identifier, year_week="2026-W40", rank_position=1, play_count=5,
                                   week_start=self.now, week_end=self.now))
        self.session.add(MonthlyTop(track_id=identifier, year_month="2026-10", rank_position=1, play_count=9,
                                    month_start=self.now, month_end=self.now))
        await self.session.commit()
        for period, key, plays in (("daily", "2026-10-08", 3), ("weekly", "2026-W40", 5), ("monthly", "2026-10", 9)):
            with self.subTest(period=period):
                response = await self.client.get("/auth/charts/tracks", params={"period": period})
                self.assertEqual(response.status_code, 200)
                chart = response.json()
                self.assertEqual((chart["chart_type"], chart["period"], chart["total_plays"]), (period, key, plays))
                self.assertEqual(chart["entries"][0]["track_id"], str(identifier))
                self.assertIsNotNone(datetime.fromisoformat(chart["generated_at"]).utcoffset())
                if period == "daily":
                    self.assertEqual(chart["entries"][0]["previous_rank"], 2)

    async def test_track_cache_keys_normalize_week_across_new_year_and_month(self):
        for period, target, key in (("weekly", "2027-01-01", "2026-W52"), ("monthly", "2024-02-29", "2024-02")):
            cached = {"generated_at": self.now.isoformat(), "entries": [], "total_plays": 0}
            self.redis.get.return_value = json.dumps(cached)
            with self.subTest(period=period):
                with patch.object(fixtures.FrozenDatetime, "instant", datetime(2027, 1, 2, tzinfo=UTC)):
                    response = await self.client.get("/auth/charts/tracks", params={"period": period, "chart_date": target})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["period"], key)
                self.redis.get.assert_awaited_with(f"charts:{period}:{key}")

    async def test_all_canonical_routes_validate_period_date_and_limit(self):
        for kind in ("tracks", "albums", "creators"):
            for params in ({"period": "yearly"}, {"chart_date": "bad"}, {"limit": 0}, {"limit": 101},
                           {"chart_date": "2026-10-09"}, {"period": "monthly", "chart_date": "2026-11-01"}):
                with self.subTest(kind=kind, params=params):
                    response = await self.client.get(f"/auth/charts/{kind}", params=params)
                    self.assertEqual(response.status_code, 422)

    async def test_empty_saved_charts_return_success_without_on_demand_aggregation(self):
        with patch.object(self.track_service, "calculate_daily_chart_on_fly", side_effect=AssertionError("must read saved chart")):
            for period in ChartPeriod:
                for kind in ("tracks", "albums", "creators"):
                    with self.subTest(kind=kind, period=period):
                        response = await self.client.get(f"/auth/charts/{kind}", params={"period": period.value})
                        self.assertEqual(response.status_code, 200)
                        payload = response.json()
                        self.assertEqual(payload["entries"] if kind == "tracks" else payload, [])

    async def test_legacy_track_routes_use_injected_service_and_remain_available(self):
        response = {"chart_type": "daily", "period": "2026-10-08", "generated_at": self.now,
                    "entries": [], "total_plays": 0}
        mock = AsyncMock()
        for period in ChartPeriod:
            getattr(mock, f"get_{period.value}_chart").return_value = {**response, "chart_type": period.value}
        self.app.dependency_overrides[get_chart_service] = lambda: mock
        for kind, params in (("daily", {"chart_date": "2026-10-08"}),
                             ("weekly", {"year_week": "2026-W40"}), ("monthly", {"year_month": "2026-10"})):
            with self.subTest(kind=kind):
                result = await self.client.get(f"/auth/charts/{kind}", params=params)
                self.assertEqual(result.status_code, 200)
                getattr(mock, f"get_{kind}_chart").assert_awaited_once()

    async def test_database_errors_propagate_instead_of_becoming_empty_charts(self):
        failure = OperationalError("SELECT", {}, RuntimeError("database unavailable"))
        with patch.object(self.session, "execute", side_effect=failure):
            for kind in ("tracks", "albums", "creators"):
                with self.subTest(kind=kind), self.assertRaises(OperationalError):
                    await self.client.get(f"/auth/charts/{kind}")

    async def test_openapi_documents_only_canonical_chart_routes(self):
        paths = self.app.openapi()["paths"]
        for kind in ("tracks", "albums", "creators"):
            self.assertIn(f"/auth/charts/{kind}", paths)
        for old in ("/auth/charts/daily", "/auth/charts/weekly", "/auth/charts/monthly", "/auth/albums/popular"):
            self.assertNotIn(old, paths)

    async def test_depends_factories_build_services_from_injected_database_and_redis(self):
        for factory in (get_album_service, get_chart_service, get_creator_service):
            self.app.dependency_overrides.pop(factory)
        self.app.dependency_overrides[get_db] = lambda: self.session
        self.app.dependency_overrides[get_redis] = lambda: self.redis
        for kind in ("tracks", "albums", "creators"):
            with self.subTest(kind=kind):
                result = await self.client.get(f"/auth/charts/{kind}")
                self.assertEqual(result.status_code, 200)

    async def test_track_cached_entries_keep_limit_and_previous_rank(self):
        identifier = uuid4()
        entry = {"track_id": str(identifier), "title": "Cached track", "creator": "Artist",
                 "play_count": 4, "unique_listeners": 2, "rank": 1, "previous_rank": 3}
        self.redis.get.return_value = json.dumps({
            "generated_at": self.now.isoformat(), "total_plays": 7,
            "entries": [entry, {**entry, "track_id": str(uuid4()), "rank": 2, "play_count": 3}],
        })
        with patch.object(self.session, "execute", side_effect=AssertionError("must use cache")):
            response = await self.client.get("/auth/charts/tracks", params={"period": "weekly", "limit": 1})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["entries"]), 1)
        self.assertEqual(payload["entries"][0]["previous_rank"], 3)
        self.redis.get.assert_awaited_with("charts:weekly:2026-W40")
