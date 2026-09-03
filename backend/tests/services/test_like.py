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
from app.core.errors import NotLiked, NotSaved, NotFollowing
from app.models.users import User
from app.models.users import CreatorProfile
from app.models.albums import Album, AlbumUserLike, AlbumsCover
from app.models.creator import CreatorUserLike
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

    result = await async_session.execute(
        select(AlbumUserLike).where(
            AlbumUserLike.user_id == user.id,
            AlbumUserLike.album_id == album.id,
        )
    )
    assert result.scalar_one_or_none() is not None


async def test_like_album_increments_added_count(svc, user, album, async_session):
    before = album.added_count or 0

    await svc.like_album(user.id, album.id)

    result = await async_session.execute(select(Album).where(Album.id == album.id))
    refreshed = result.scalar_one()
    assert refreshed.added_count == before + 1


async def test_like_album_duplicate_raises(svc, user, album):
    await svc.like_album(user.id, album.id)
    with pytest.raises(ValueError, match="already saved"):
        await svc.like_album(user.id, album.id)


async def test_unlike_album_success(svc, user, album, async_session):
    await svc.like_album(user.id, album.id)
    ok = await svc.unlike_album(user.id, album.id)
    assert ok is True

    result = await async_session.execute(
        select(AlbumUserLike).where(
            AlbumUserLike.user_id == user.id,
            AlbumUserLike.album_id == album.id,
        )
    )
    assert result.scalar_one_or_none() is None


async def test_unlike_album_decrements_added_count(svc, user, album, async_session):
    await svc.like_album(user.id, album.id)
    before = album.added_count or 0

    await svc.unlike_album(user.id, album.id)

    result = await async_session.execute(select(Album).where(Album.id == album.id))
    refreshed = result.scalar_one()
    assert refreshed.added_count == before


async def test_unlike_album_not_saved_raises(svc, user, album):
    with pytest.raises(NotSaved):
        await svc.unlike_album(user.id, album.id)


async def test_unlike_album_unknown_returns_false(svc, user):
    ok = await svc.unlike_album(user.id, uuid.uuid4())
    assert ok is False


async def test_like_album_unknown_returns_false(svc, user):
    ok = await svc.like_album(user.id, uuid.uuid4())
    assert ok is False


# get_liked_albums 

async def test_get_liked_albums_returns_items(svc, user, album):
    await svc.like_album(user.id, album.id)
    result = await svc.get_liked_albums(user.id)
    assert len(result["items"]) == 1
    assert result["items"][0]["album"].id == album.id
    assert result["items"][0]["saved_at"] is not None
    assert result["has_more"] is False
    assert result["next_cursor"] is None


async def test_get_liked_albums_empty(svc, user):
    result = await svc.get_liked_albums(user.id)
    assert result["items"] == []
    assert result["has_more"] is False
    assert result["next_cursor"] is None


async def test_get_liked_albums_pagination(svc, user, creator, async_session):
    # Create 3 albums, save each for the user
    albums = []
    for i in range(3):
        cover = AlbumsCover(album_cover=b"cover", cover_type="image/jpeg")
        async_session.add(cover)
        await async_session.flush()
        a = Album(
            album_name=f"Pag Album {i}",
            creator_name=creator.name,
            total_tracks=1,
            year_release=2024,
            creator_id=creator.id,
            cover_id=cover.id,
            play_count=0,
        )
        async_session.add(a)
        albums.append(a)
    await async_session.commit()
    for a in albums:
        await async_session.refresh(a)

    for a in albums:
        await svc.like_album(user.id, a.id)

    page1 = await svc.get_liked_albums(user.id, limit=2)
    assert len(page1["items"]) == 2
    assert page1["has_more"] is True
    assert page1["next_cursor"] is not None

    page2 = await svc.get_liked_albums(user.id, limit=2, cursor=page1["next_cursor"])
    assert len(page2["items"]) == 1
    assert page2["has_more"] is False

    ids_page1 = {item["album"].id for item in page1["items"]}
    ids_page2 = {item["album"].id for item in page2["items"]}
    assert ids_page1.isdisjoint(ids_page2)
    assert ids_page1 | ids_page2 == {a.id for a in albums}

    # Newest saved first (ordered by added_at DESC)
    saved_at = [item["saved_at"] for item in page1["items"] + page2["items"]]
    assert saved_at == sorted(saved_at, reverse=True)


# follow / unfollow creators

async def test_follow_creator_creates_link(svc, user, creator, async_session):
    ok = await svc.follow_creator(user.id, creator.id)
    assert ok is True

    result = await async_session.execute(
        select(CreatorUserLike).where(
            CreatorUserLike.user_id == user.id,
            CreatorUserLike.creator_id == creator.id,
        )
    )
    assert result.scalar_one_or_none() is not None


async def test_follow_artist_increments_followers(svc, user, creator, async_session):
    before = creator.followers or 0
    ok = await svc.follow_creator(user.id, creator.id)
    assert ok is True

    result = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    refreshed = result.scalar_one()
    assert refreshed.followers == before + 1


async def test_follow_creator_duplicate_raises(svc, user, creator):
    await svc.follow_creator(user.id, creator.id)
    with pytest.raises(ValueError, match="already following"):
        await svc.follow_creator(user.id, creator.id)


async def test_follow_artist_unknown_returns_false(svc, user):
    ok = await svc.follow_creator(user.id, uuid.uuid4())
    assert ok is False


async def test_follow_creator_persistent_user_no_missing_greenlet(svc, user, creator, async_session):
    """Regression test for MissingGreenlet.

    Reproduces production conditions: the user is a persistent instance
    selected from the DB with unloaded relationships (user_creator_link).
    follow_creator must not touch lazy relationships (no relationship kwargs,
    no collection append), otherwise async SQLAlchemy raises MissingGreenlet.
    """
    # Fresh select from DB: persistent instance, user_creator_link NOT loaded
    result = await async_session.execute(select(User).where(User.id == user.id))
    fresh_user = result.scalar_one()

    ok = await svc.follow_creator(fresh_user.id, creator.id)
    assert ok is True

    result = await async_session.execute(
        select(CreatorUserLike).where(
            CreatorUserLike.user_id == fresh_user.id,
            CreatorUserLike.creator_id == creator.id,
        )
    )
    assert result.scalar_one_or_none() is not None

async def test_unfollow_creator_removes_link(svc, user, creator, async_session):
    await svc.follow_creator(user.id, creator.id)
    ok = await svc.unfollow_creator(user.id, creator.id)
    assert ok is True

    result = await async_session.execute(
        select(CreatorUserLike).where(
            CreatorUserLike.user_id == user.id,
            CreatorUserLike.creator_id == creator.id,
        )
    )
    assert result.scalar_one_or_none() is None


async def test_unfollow_artist_decrements_followers(svc, user, creator, async_session):
    await svc.follow_creator(user.id, creator.id)

    result = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    after_follow = result.scalar_one().followers

    await svc.unfollow_creator(user.id, creator.id)

    result2 = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    after_unfollow = result2.scalar_one().followers
    assert after_unfollow == after_follow - 1


async def test_unfollow_creator_not_following_raises(svc, user, creator):
    with pytest.raises(NotFollowing):
        await svc.unfollow_creator(user.id, creator.id)


async def test_unfollow_artist_followers_never_goes_below_zero(svc, user, creator, async_session):
    # Artist has 0 followers - unfollow should clamp at 0
    ok = await svc.unfollow_creator(user.id, creator.id)
    assert ok is True

    result = await async_session.execute(select(CreatorProfile).where(CreatorProfile.id == creator.id))
    refreshed = result.scalar_one()
    assert (refreshed.followers or 0) >= 0


async def test_unfollow_artist_unknown_returns_false(svc, user):
    ok = await svc.unfollow_creator(user.id, uuid.uuid4())
    assert ok is False


# get_followed_creators 

async def test_get_followed_creators_empty(svc, user):
    result = await svc.get_followed_creators(user.id)
    assert result["items"] == []
    assert result["has_more"] is False
    assert result["next_cursor"] is None


async def test_get_followed_creators_order(svc, user, sample_creators):
    for creator in sample_creators[:3]:
        await svc.follow_creator(user.id, creator.id)

    result = await svc.get_followed_creators(user.id)
    items = result["items"]
    assert len(items) == 3
    assert {item["creator"].id for item in items} == {c.id for c in sample_creators[:3]}
    # Newest followed creator comes first (ordered by added_at DESC)
    followed_at = [item["followed_at"] for item in items]
    assert followed_at == sorted(followed_at, reverse=True)


async def test_get_followed_creators_pagination(svc, user, sample_creators):
    for creator in sample_creators:
        await svc.follow_creator(user.id, creator.id)

    page1 = await svc.get_followed_creators(user.id, limit=3)
    assert len(page1["items"]) == 3
    assert page1["has_more"] is True
    assert page1["next_cursor"] is not None

    page2 = await svc.get_followed_creators(user.id, limit=3, cursor=page1["next_cursor"])
    assert len(page2["items"]) == 2
    assert page2["has_more"] is False

    ids_page1 = {item["creator"].id for item in page1["items"]}
    ids_page2 = {item["creator"].id for item in page2["items"]}
    assert ids_page1.isdisjoint(ids_page2)
    assert len(ids_page1 | ids_page2) == len(sample_creators)