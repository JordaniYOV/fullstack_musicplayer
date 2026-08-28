"""
Tests for LikeService.

Requires sample_tracks fixture from conftest and a real async DB session.
Artists and Albums are created inline since conftest doesn't have fixtures for them.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.services.like import LikeService
from app.core.errors import NotLiked
from app.models.users import User
from app.models.users import CreatorProfile
from app.models.albums import Album, AlbumsCover
from app.models.tracks import Track, UserLikedTrack

pytestmark = pytest.mark.asyncio


# Fixtures 
@pytest_asyncio.fixture
async def user(async_session) -> User:
    u = User(
        email=f"test_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password="hashed",
        username="Test User",
        is_active=True,
        liked_albums=[],
    )
    async_session.add(u)
    await async_session.commit()
    await async_session.refresh(u)
    return u

@pytest_asyncio.fixture
async def creator(async_session, sample_creators) -> CreatorProfile:
    return sample_creators[0]

@pytest_asyncio.fixture
async def album(async_session, creator) -> Album:
    cover = AlbumsCover(album_cover=b"cover", cover_type="image/jpeg")
    async_session.add(cover)
    await async_session.flush()

    a = Album(
        album_name="Test Album",
        creator_name=creator.name,
        total_tracks=1,
        year_release=2024,
        creator_id=creator.id,
        cover_id=cover.id,
        play_count=0,
    )
    async_session.add(a)
    await async_session.commit()
    await async_session.refresh(a)
    return a


@pytest_asyncio.fixture
async def svc(async_session) -> LikeService:
    return LikeService(async_session)


# like_track 

async def test_like_track_success(svc, user, sample_tracks, async_session):
    ok = await svc.like_track(user.id, sample_tracks[0].id)
    assert ok is True

    result = await async_session.execute(
        select(UserLikedTrack).where(
            UserLikedTrack.user_id == user.id,
            UserLikedTrack.track_id == sample_tracks[0].id,
        )
    )
    assert result.scalar_one_or_none() is not None


async def test_like_track_increments_likes(svc, user, sample_tracks, async_session):
    track = sample_tracks[1]
    before = track.likes

    await svc.like_track(user.id, track.id)

    result = await async_session.execute(select(Track).where(Track.id == track.id))
    refreshed = result.scalar_one()
    assert refreshed.likes == before + 1


async def test_like_track_unknown_returns_false(svc, user):
    ok = await svc.like_track(user.id, uuid.uuid4())
    assert ok is False


async def test_like_track_duplicate_raises(svc, user, sample_tracks):
    await svc.like_track(user.id, sample_tracks[0].id)
    with pytest.raises(ValueError, match="already liked"):
        await svc.like_track(user.id, sample_tracks[0].id)


async def test_like_track_persistent_user_no_missing_greenlet(svc, sample_tracks, async_session):
    """Regression test for MissingGreenlet.

    Reproduces production conditions: the user is a persistent instance
    selected from the DB with unloaded relationships (user_liked_link).
    like_track must not touch lazy relationships (no relationship kwargs,
    no collection append), otherwise async SQLAlchemy raises MissingGreenlet.
    """
    u = User(
        email=f"greenlet_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password="hashed",
        username="Greenlet User",
        is_active=True,
    )
    async_session.add(u)
    await async_session.commit()

    # Fresh select from DB: persistent instance, user_liked_link NOT loaded
    result = await async_session.execute(select(User).where(User.id == u.id))
    fresh_user = result.scalar_one()

    ok = await svc.like_track(fresh_user.id, sample_tracks[0].id)
    assert ok is True

    result = await async_session.execute(
        select(UserLikedTrack).where(
            UserLikedTrack.user_id == fresh_user.id,
            UserLikedTrack.track_id == sample_tracks[0].id,
        )
    )
    assert result.scalar_one_or_none() is not None


# unlike_track 

async def test_unlike_track_success(svc, user, sample_tracks, async_session):
    await svc.like_track(user.id, sample_tracks[0].id)
    ok = await svc.unlike_track(user.id, sample_tracks[0].id)
    assert ok is True

    result = await async_session.execute(
        select(UserLikedTrack).where(
            UserLikedTrack.user_id == user.id,
            UserLikedTrack.track_id == sample_tracks[0].id,
        )
    )
    assert result.scalar_one_or_none() is None


async def test_unlike_track_decrements_likes(svc, user, sample_tracks, async_session):
    track = sample_tracks[2]
    await svc.like_track(user.id, track.id)

    result = await async_session.execute(select(Track).where(Track.id == track.id))
    after_like = result.scalar_one().likes

    await svc.unlike_track(user.id, track.id)

    result2 = await async_session.execute(select(Track).where(Track.id == track.id))
    after_unlike = result2.scalar_one().likes
    assert after_unlike == after_like - 1


async def test_unlike_track_not_liked_raises(svc, user, sample_tracks):
    with pytest.raises(NotLiked):
        await svc.unlike_track(user.id, sample_tracks[0].id)


async def test_unlike_track_unknown_returns_false(svc, user):
    ok = await svc.unlike_track(user.id, uuid.uuid4())
    assert ok is False


# get_liked_tracks 

async def test_get_liked_tracks_returns_in_order(svc, user, sample_tracks):
    for track in sample_tracks[:3]:
        await svc.like_track(user.id, track.id)

    result = await svc.get_liked_tracks(user.id)
    items = result["items"]
    assert len(items) == 3
    assert {item["track"].id for item in items} == {t.id for t in sample_tracks[:3]}
    # Newest liked track comes first (ordered by added_at DESC)
    liked_at = [item["liked_at"] for item in items]
    assert liked_at == sorted(liked_at, reverse=True)


async def test_get_liked_tracks_empty_returns_empty(svc, user):
    result = await svc.get_liked_tracks(user.id)
    assert result["items"] == []
    assert result["has_more"] is False
    assert result["next_cursor"] is None


async def test_get_liked_tracks_pagination(svc, user, sample_tracks):
    for track in sample_tracks:
        await svc.like_track(user.id, track.id)

    page1 = await svc.get_liked_tracks(user.id, limit=3)
    assert len(page1["items"]) == 3
    assert page1["has_more"] is True
    assert page1["next_cursor"] is not None

    page2 = await svc.get_liked_tracks(user.id, limit=3, cursor=page1["next_cursor"])
    assert len(page2["items"]) == 2
    assert page2["has_more"] is False

    ids_page1 = {item["track"].id for item in page1["items"]}
    ids_page2 = {item["track"].id for item in page2["items"]}
    assert ids_page1.isdisjoint(ids_page2)
    assert len(ids_page1 | ids_page2) == len(sample_tracks)


# is_track_liked 

async def test_is_track_liked_true_after_like(svc, user, sample_tracks):
    await svc.like_track(user.id, sample_tracks[0].id)
    assert await svc.is_track_liked(user.id, sample_tracks[0].id) is True


async def test_is_track_liked_false_before_like(svc, user, sample_tracks):
    assert await svc.is_track_liked(user.id, sample_tracks[0].id) is False


async def test_is_track_liked_false_after_unlike(svc, user, sample_tracks):
    await svc.like_track(user.id, sample_tracks[0].id)
    await svc.unlike_track(user.id, sample_tracks[0].id)
    assert await svc.is_track_liked(user.id, sample_tracks[0].id) is False


# like_album / unlike_album

async def test_like_album_success(svc, user, album, async_session):
    ok = await svc.like_album(user.id, album.id)
    assert ok is True

    await async_session.refresh(user)
    assert str(album.id) in (user.liked_albums or [])


async def test_like_album_duplicate_raises(svc, user, album):
    await svc.like_album(user.id, album.id)
    with pytest.raises(ValueError, match="already saved"):
        await svc.like_album(user.id, album.id)


async def test_unlike_album_success(svc, user, album, async_session):
    await svc.like_album(user.id, album.id)
    ok = await svc.unlike_album(user.id, album.id)
    assert ok is True

    await async_session.refresh(user)
    assert str(album.id) not in (user.liked_albums or [])


async def test_unlike_album_not_saved_raises(svc, user, album):
    with pytest.raises(ValueError, match="not in saved albums"):
        await svc.unlike_album(user.id, album.id)


async def test_like_album_unknown_returns_false(svc, user):
    ok = await svc.like_album(user.id, uuid.uuid4())
    assert ok is False


async def test_get_liked_albums_returns_list(svc, user, album):
    await svc.like_album(user.id, album.id)
    albums = await svc.get_liked_albums(user.id)
    assert len(albums) == 1
    assert albums[0].id == album.id


# follow_artist / unfollow_artist 

async def test_follow_artist_increments_followers(svc, user, creator, async_session):
    before = creator.followers or 0
    ok = await svc.follow_creator(user.id, creator.id)
    assert ok is True

    result = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    refreshed = result.scalar_one()
    assert refreshed.followers == before + 1


async def test_follow_artist_unknown_returns_false(svc, user):
    ok = await svc.follow_creator(user.id, uuid.uuid4())
    assert ok is False


async def test_unfollow_artist_decrements_followers(svc, user, creator, async_session):
    await svc.follow_creator(user.id, creator.id)

    result = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    after_follow = result.scalar_one().followers
    print(after_follow)
    await svc.unfollow_creator(user.id, creator.id)

    result2 = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    after_unfollow = result2.scalar_one().followers
    print(after_unfollow)
    assert after_unfollow == after_follow - 1


async def test_unfollow_artist_followers_never_goes_below_zero(svc, user, creator, async_session):
    # Artist has 0 followers — unfollow should clamp at 0
    ok = await svc.unfollow_creator(user.id, creator.id)
    assert ok is True

    result = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    refreshed = result.scalar_one()
    assert (refreshed.followers or 0) >= 0


async def test_unfollow_artist_unknown_returns_false(svc, user):
    ok = await svc.unfollow_creator(user.id, uuid.uuid4())
    assert ok is False