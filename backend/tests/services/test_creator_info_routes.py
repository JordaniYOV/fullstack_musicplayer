"""Creator info HTTP contract. Isolated DB/mocks, no live accounts or services."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel

from app.api.deps import get_current_user, get_db, get_like_service
from app.api.routes.auth.creator import router as creator_router
from app.api.routes.auth.library import router as library_router
from app.models.albums import Album, AlbumsCover
from app.models.creator import CreatorProfile
from app.models.tracks import Track
from app.models.users import User


class CreatorInfoRoutesTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(lambda conn: SQLModel.metadata.create_all(conn, tables=[
                User.__table__, CreatorProfile.__table__, Album.__table__, AlbumsCover.__table__, Track.__table__,
            ]))
        self.session = AsyncSession(self.engine, expire_on_commit=False)
        self.addAsyncCleanup(self.session.close)
        self.user = SimpleNamespace(id=uuid4())
        self.service = AsyncMock()
        app = FastAPI()
        app.include_router(creator_router, prefix="/auth")
        app.include_router(library_router, prefix="/auth")
        app.dependency_overrides[get_db] = lambda: self.session
        app.dependency_overrides[get_current_user] = lambda: self.user
        app.dependency_overrides[get_like_service] = lambda: self.service
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def creator(self, name="Same name"):
        user_id, creator_id = uuid4(), uuid4()
        await self.session.execute(insert(User.__table__).values(id=user_id, email=f"{user_id}@example.test", hashed_password="private", role="user", created_at=datetime.now(timezone.utc)))
        await self.session.execute(insert(CreatorProfile.__table__).values(id=creator_id, user_id=user_id, name=name, bio="Biography from DB", hashed_password="private", type="ARTIST", verified=False, monthly_listeners=37, followers=12))
        await self.session.commit()
        return creator_id

    async def test_profile_returns_backend_values_and_no_private_account_data(self):
        identifier = await self.creator()
        response = await self.client.get(f"/auth/creators/{identifier}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": str(identifier), "name": "Same name", "bio": "Biography from DB", "verified": False, "monthly_listeners": 37, "followers": 12, "album_count": 0})

    async def test_popular_and_tracks_use_creator_id_not_ambiguous_display_name(self):
        first, second = await self.creator(), await self.creator()
        own_track = uuid4()
        for creator, track_id in [(first, own_track), (second, uuid4())]:
            await self.session.execute(insert(Track.__table__).values(id=track_id, creator_id=creator, creator="Same name", title="Track", genre="Indie", duration_sec=120, created_at=datetime.now(timezone.utc)))
        await self.session.commit()
        for suffix in ["popular", "tracks"]:
            response = await self.client.get(f"/auth/creators/{first}/{suffix}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual([row["id"] for row in response.json()], [str(own_track)])

    async def test_followed_creators_returns_actual_cursor_and_passes_pagination(self):
        self.service.get_followed_creators.return_value = {"items": [], "has_more": True, "next_cursor": "actual-next-page"}
        response = await self.client.get("/auth/me/creators/followed", params={"limit": 100, "cursor": "previous-page"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": [], "has_more": True, "next_cursor": "actual-next-page"})
        self.service.get_followed_creators.assert_awaited_once_with(user_id=self.user.id, limit=100, cursor="previous-page")
        self.service.get_followed_creators.return_value = {"items": [], "has_more": False, "next_cursor": None}
        response = await self.client.get("/auth/me/creators/followed")
        self.assertIsNone(response.json()["next_cursor"])

    async def test_follow_and_unfollow_use_signed_in_account_and_creator_id(self):
        identifier = uuid4()
        self.service.follow_creator.return_value = True
        self.service.unfollow_creator.return_value = True
        for method in [self.client.post, self.client.delete]:
            response = await method(f"/auth/me/creators/{identifier}/follow")
            self.assertEqual(response.status_code, 200)
        self.service.follow_creator.assert_awaited_once_with(user_id=self.user.id, creator_id=identifier)
        self.service.unfollow_creator.assert_awaited_once_with(user_id=self.user.id, creator_id=identifier)

    async def test_missing_creator_has_http_404(self):
        response = await self.client.get(f"/auth/creators/{uuid4()}")
        self.assertEqual(response.status_code, 404)
