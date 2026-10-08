"""Album chart reads and HTTP contract against an isolated SQLite database."""

from datetime import date, datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel

from app.api.deps import get_album_service
from app.api.routes.auth.album import router
from app.core.services.album import AlbumService
from app.core.services.aggregation.base import AggregationValidationError
from app.models.activity_charts import AlbumChart, ChartPeriod
from app.models.albums import Album, AlbumsCover
from app.models.creator import CreatorProfile
from app.models.users import User


UTC = timezone.utc


class FrozenDatetime(datetime):
    instant = datetime(2026, 10, 8, 12, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)


class PopularAlbumTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(lambda conn: SQLModel.metadata.create_all(conn, tables=[
                User.__table__, CreatorProfile.__table__, AlbumsCover.__table__, Album.__table__, AlbumChart.__table__,
            ]))
        self.session = AsyncSession(self.engine, expire_on_commit=False)
        self.addAsyncCleanup(self.session.close)
        self.now = FrozenDatetime.instant
        self.creator, self.cover, user = uuid4(), uuid4(), uuid4()
        await self.session.execute(insert(User.__table__).values(
            id=user, email="charts@example.com", hashed_password="hash", created_at=self.now,
            role="user", is_active=True, has_subscription=False,
        ))
        await self.session.execute(insert(CreatorProfile.__table__).values(
            id=self.creator, user_id=user, name="Artist", hashed_password="hash", type="ARTIST",
            verified=False, followers=0, monthly_listeners=0, total_plays=0,
        ))
        await self.session.execute(insert(AlbumsCover.__table__).values(
            id=self.cover, album_cover=b"cover", cover_type="image/png",
        ))
        await self.session.commit()
        self.service = AlbumService(self.session)
        self.app = FastAPI()
        self.app.include_router(router, prefix="/auth")
        self.app.dependency_overrides[get_album_service] = lambda: self.service
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.clock = patch("app.core.services.aggregation.base.datetime", FrozenDatetime)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    async def album(self, *, plays=0):
        identifier = uuid4()
        await self.session.execute(insert(Album.__table__).values(
            id=identifier, creator_id=self.creator, cover_id=self.cover,
            album_name=f"Album {identifier}", creator_name="Artist", year_release=2026,
            total_tracks=5, play_count=plays, added_count=0,
        ))
        return identifier

    async def chart(self, identifier, *, rank=1, score=1, period="daily", start=date(2026, 10, 8)):
        self.session.add(AlbumChart(
            album_id=identifier, period_type=period, period_start=start,
            positive_count=score, negative_count=0, net_growth=score,
            rank_position=rank, calculated_at=self.now,
        ))

    async def test_daily_ranking_and_limit_use_chart_not_all_time_plays(self):
        second, first, uncharted = await self.album(plays=900), await self.album(plays=5), await self.album(plays=10000)
        await self.chart(second, rank=2)
        await self.chart(first, rank=1, score=2)
        await self.chart(uncharted, score=100, start=date(2026, 10, 7))
        await self.chart(uncharted, score=100, period="weekly", start=date(2026, 10, 5))
        await self.session.commit()
        self.assertEqual([a.id for a in await self.service.get_popular_albums()], [first, second])
        albums = await self.service.get_popular_albums(limit=1)
        self.assertEqual([(a.id, a.play_count) for a in albums], [(first, 5)])

    async def test_weekly_and_monthly_normalize_dates_and_keep_periods_separate(self):
        week, month = await self.album(), await self.album()
        await self.chart(week, period="weekly", start=date(2026, 10, 5))
        await self.chart(month, period="monthly", start=date(2026, 10, 1))
        await self.session.commit()
        for period, identifier in ((ChartPeriod.WEEKLY, week), (ChartPeriod.MONTHLY, month)):
            with self.subTest(period=period):
                rows = await self.service.get_popular_albums(period=period, chart_date=date(2026, 10, 7))
                self.assertEqual([a.id for a in rows], [identifier])

    async def test_week_across_new_year_and_historical_month(self):
        identifier = await self.album()
        await self.chart(identifier, period="weekly", start=date(2025, 12, 29))
        await self.chart(identifier, period="monthly", start=date(2024, 2, 1))
        await self.session.commit()
        for period, target in ((ChartPeriod.WEEKLY, date(2026, 1, 1)), (ChartPeriod.MONTHLY, date(2024, 2, 29))):
            with self.subTest(period=period):
                rows = await self.service.get_popular_albums(period=period, chart_date=target)
                self.assertEqual([a.id for a in rows], [identifier])

    async def test_default_date_uses_utc_even_when_local_date_is_next_day(self):
        identifier = await self.album()
        await self.chart(identifier, start=date(2026, 10, 7))
        await self.session.commit()
        instant = datetime(2026, 10, 8, 1, tzinfo=timezone(timedelta(hours=3)))
        with patch.object(FrozenDatetime, "instant", instant):
            self.assertEqual([a.id for a in await self.service.get_popular_albums()], [identifier])

    async def test_empty_chart_has_no_fallback_to_other_periods_or_album_counters(self):
        identifier = await self.album(plays=10000)
        await self.chart(identifier, period="weekly", start=date(2026, 10, 5))
        await self.session.commit()
        self.assertEqual(await self.service.get_popular_albums(), [])

    async def test_service_rejects_future_periods_and_invalid_limits(self):
        for params in ({"limit": 0}, {"limit": 101}, {"period": "invalid"},
                       {"chart_date": date(2026, 10, 9)}, {"period": ChartPeriod.MONTHLY, "chart_date": date(2026, 11, 1)}):
            with self.subTest(params=params), self.assertRaises(AggregationValidationError):
                await self.service.get_popular_albums(**params)

    async def test_route_preserves_response_fields_and_rank_order(self):
        second, first = await self.album(plays=900), await self.album(plays=5)
        await self.chart(second, rank=2)
        await self.chart(first, score=2)
        await self.session.commit()
        response = await self.client.get("/auth/albums/popular", params={"limit": 1})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([a["id"] for a in payload], [str(first)])
        self.assertEqual(payload[0]["play_count"], 5)
        self.assertEqual(set(payload[0]), {"id", "album_name", "creator_name", "year_release", "total_tracks", "play_count"})

    async def test_route_forwards_period_and_date(self):
        identifier = await self.album()
        await self.chart(identifier, period="monthly", start=date(2026, 9, 1))
        await self.session.commit()
        response = await self.client.get("/auth/albums/popular", params={"period": "monthly", "chart_date": "2026-09-20"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([a["id"] for a in response.json()], [str(identifier)])

    async def test_route_returns_empty_list_for_empty_chart(self):
        response = await self.client.get("/auth/albums/popular")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    async def test_route_rejects_invalid_query_parameters(self):
        for params in ({"period": "yearly"}, {"chart_date": "invalid"}, {"chart_date": "2026-10-09"},
                       {"limit": 0}, {"limit": 101}):
            with self.subTest(params=params):
                response = await self.client.get("/auth/albums/popular", params=params)
                self.assertEqual(response.status_code, 422)
