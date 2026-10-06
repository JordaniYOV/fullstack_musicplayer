"""
Like and follow service.

Spotify equivalents
-------------------
- Like a track       -> "Save to Your Liked Songs"
- Like an album      -> "Add to Library"
- Follow an creator  -> "Follow"
"""

import uuid

from datetime import datetime, timezone

from sqlalchemy import select, update, delete, func
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.users import CreatorProfile
from app.models.tracks import Track, UserLikedTrack
from app.models.albums import Album, AlbumUserLike
from app.models.creator import CreatorUserLike
from app.crud.track import get_track_by_id
from app.crud.creator import get_creator_by_id
from app.core.errors import NotLiked, NotSaved, NotFollowing
from app.core.services.user_activity import UserActivityService
from app.models.activity import UserActivityType

from app.logging_config import get_logger
from app.core.services.utils.cursor_pagination import cursor_paginate

logger = get_logger("app.core.services.like", service="LikeSerice", engine="psycopg3")


class LikeService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _commit_activity(
        self, user_id: uuid.UUID, event_type: UserActivityType, entity_id: uuid.UUID,
    ) -> None:
        # Association, counter and journal must either all commit or all roll back.
        UserActivityService(self.session).add(user_id, event_type, entity_id=entity_id)
        try:
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    # Track likes

    async def like_track(
        self,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> bool:
        """
        Add track_id to user's liked_songs list and increment Track.likes.
        Returns True if liked, False if track not found.
        Raises ValueError if already liked (idempotent - caller can ignore).
        """
        track = await get_track_by_id(session=self.session, track_id=track_id)

        if track is None:
            return False

        existing = await self.session.execute(
            select(UserLikedTrack).where(
                UserLikedTrack.user_id == user_id,
                UserLikedTrack.track_id == track_id,
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise ValueError(f"Track {track_id} is already liked by user {user_id}")

        user_liked = UserLikedTrack(user_id=user_id, track_id=track_id, added_at=datetime.now(timezone.utc))
        self.session.add(user_liked)

        await self.session.execute(
            update(Track)
            .where(Track.id == track_id)
            .values(likes=Track.likes + 1)
        )
        await self._commit_activity(user_id, UserActivityType.TRACK_LIKED, track_id)

        logger.info(
            "track_liked",
            extra={"user_id": str(user_id), "track_id": str(track_id)},
        )
        return True

    async def unlike_track(
        self,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> bool:
        """
        Remove track_id from user's liked_songs list and decrement Track.likes.
        Returns True if unliked, False if track not found.
        Raises NotLiked if track was not liked.
        """
        track = await get_track_by_id(session=self.session, track_id=track_id)

        if track is None:
            return False

        stmt = delete(UserLikedTrack).where(UserLikedTrack.user_id == user_id, UserLikedTrack.track_id == track_id)
        liked = await self.session.execute(stmt)
        liked_deleted = liked.rowcount

        if liked_deleted == 0:
            raise NotLiked(user_id, track_id)

        await self.session.execute(
            update(Track)
            .where(Track.id == track_id)
            .values(likes=func.greatest(Track.likes - 1, 0 ))
        )
        await self._commit_activity(user_id, UserActivityType.TRACK_UNLIKED, track_id)

        logger.info(
            "track_unliked",
            extra={"user_id": str(user_id), "track_id": str(track_id)},
        )
        return True

    async def get_liked_tracks(
        self,
        user_id: uuid.UUID,
        limit: int,
        cursor: str | None = None
    ) -> dict[list[Track]]:
        """Return Track objects for every track in user's liked_songs list."""

        stmt = (
            select(UserLikedTrack)
            .where(UserLikedTrack.user_id == user_id)
            .options(selectinload(UserLikedTrack.track))
        )

        page = await cursor_paginate(
            session=self.session, 
            stmt=stmt,
            order_by=[(UserLikedTrack.added_at, "desc"), (UserLikedTrack.track_id, "desc")],
            limit=limit,
            cursor=cursor
        )

        logger.debug(
            "liked_tracks_read",
            extra={
                "user_id": str(user_id),
                "total_liked": len(page["items"]),
                "cursor": cursor,
                "limit": limit,
            },
        )

        return {
            "items": [{"track": item.track, "liked_at": item.added_at} for item in page["items"]],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"]
        }

    async def is_track_liked(
        self,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> bool:
        result = await self.session.execute(
            select(UserLikedTrack).where(
                UserLikedTrack.user_id == user_id,
                UserLikedTrack.track_id == track_id,
            )
        )
        liked = result.scalar_one_or_none() is not None
        logger.debug(
            "track_liked_check",
            extra={"user_id": str(user_id), "track_id": str(track_id), "liked": liked},
        )
        return liked

    # Album likes

    async def like_album(
        self,
        user_id: uuid.UUID,
        album_id: uuid.UUID,
    ) -> bool:
        """
        Save album_id to user's library (AlbumUserLike) and increment Album.added_count.
        Returns True if saved, False if album not found.
        Raises ValueError if already saved (idempotent - caller can ignore).
        """
        result = await self.session.execute(
            select(Album).where(Album.id == album_id)
        )
        if result.scalar_one_or_none() is None:
            return False

        existing = await self.session.execute(
            select(AlbumUserLike).where(
                AlbumUserLike.user_id == user_id,
                AlbumUserLike.album_id == album_id,
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise ValueError(f"Album {album_id} is already saved by user {user_id}")

        self.session.add(AlbumUserLike(user_id=user_id, album_id=album_id, added_at=datetime.now(timezone.utc)))

        await self.session.execute(
            update(Album)
            .where(Album.id == album_id)
            .values(added_count=Album.added_count + 1)
        )
        await self._commit_activity(user_id, UserActivityType.ALBUM_SAVED, album_id)

        logger.info(
            "album_added",
            extra={"user_id": str(user_id), "album_id": str(album_id)},
        )
        return True

    async def unlike_album(
        self,
        user_id: uuid.UUID,
        album_id: uuid.UUID,
    ) -> bool:
        """
        Remove album_id from user's library (AlbumUserLike) and decrement Album.added_count.
        Returns True if removed, False if album not found.
        Raises NotSaved if album was not saved by user.
        """
        result = await self.session.execute(
            select(Album).where(Album.id == album_id)
        )
        album = result.scalar_one_or_none()
        if album is None:
            return False

        stmt = delete(AlbumUserLike).where(
            AlbumUserLike.user_id == user_id,
            AlbumUserLike.album_id == album_id,
        )
        removed = await self.session.execute(stmt)

        if removed.rowcount == 0:
            raise NotSaved(user_id, album_id)

        await self.session.execute(
            update(Album)
            .where(Album.id == album_id)
            .values(added_count=func.greatest(Album.added_count - 1, 0))
        )
        await self._commit_activity(user_id, UserActivityType.ALBUM_UNSAVED, album_id)

        logger.info(
            "album_unsaved",
            extra={"user_id": str(user_id), "album_id": str(album_id)},
        )
        return True

    async def get_liked_albums(
        self,
        user_id: uuid.UUID,
        limit: int,
        cursor: str | None = None,
    ) -> dict:
        """Return saved albums for user as cursor-paginated dict."""
        stmt = (
            select(AlbumUserLike)
            .where(AlbumUserLike.user_id == user_id)
            .options(selectinload(AlbumUserLike.album))
        )

        page = await cursor_paginate(
            session=self.session,
            stmt=stmt,
            order_by=[(AlbumUserLike.added_at, "desc"), (AlbumUserLike.album_id, "desc")]
        )

        logger.debug(
            "liked_albums_read",
            extra={
                "user_id": str(user_id),
                "total_saved": len(page["items"]),
                "cursor": cursor,
                "limit": limit,
            },
        )

        return {
            "items": [{"album": item.album, "saved_at": item.added_at} for item in page["items"]],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"],
        }

    # Creator follow

    async def follow_creator(
        self,
        user_id: uuid.UUID,
        creator_id: uuid.UUID,
    ) -> bool:
        """
        Follow an creator.
        Inserts CreatorUserLike (pure FKs, no relationship kwargs) and
        increments CreatorProfile.followers counter.
        Returns False if creator not found.
        Raises ValueError if already following.
        """
        creator = await get_creator_by_id(session=self.session, creator_id=creator_id)
        if creator is None:
            logger.warning(
                "follow_creator_not_found",
                extra={"user_id": str(user_id), "creator_id": str(creator_id)},
            )
            return False

        existing = await self.session.execute(
            select(CreatorUserLike).where(
                CreatorUserLike.user_id == user_id,
                CreatorUserLike.creator_id == creator_id,
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise ValueError(f"Creator {creator_id} is already followed by user {user_id}")

        self.session.add(CreatorUserLike(user_id=user_id, creator_id=creator_id, added_at=datetime.now(timezone.utc)))

        await self.session.execute(
            update(CreatorProfile)
            .where(CreatorProfile.id == creator_id)
            .values(followers=CreatorProfile.followers + 1)
        )
        await self._commit_activity(user_id, UserActivityType.CREATOR_FOLLOWED, creator_id)

        logger.info(
            "creator_followed",
            extra={"user_id": str(user_id), "creator_id": str(creator_id)},
        )
        return True

    async def unfollow_creator(
        self,
        user_id: uuid.UUID,
        creator_id: uuid.UUID,
    ) -> bool:
        """
        Unfollow an creator.
        Deletes CreatorUserLike row and decrements CreatorProfile.followers
        (never below zero). Returns False if creator not found.
        Raises NotFollowing if user was not following the creator.
        """
        creator = await get_creator_by_id(session=self.session, creator_id=creator_id)
        if creator is None:
            return False

        stmt = delete(CreatorUserLike).where(
            CreatorUserLike.user_id == user_id,
            CreatorUserLike.creator_id == creator_id,
        )
        removed = await self.session.execute(stmt)

        if removed.rowcount == 0:
            raise NotFollowing(user_id, creator_id)

        await self.session.execute(
            update(CreatorProfile)
            .where(CreatorProfile.id == creator_id)
            .values(followers=func.greatest(CreatorProfile.followers - 1, 0))
        )
        await self._commit_activity(user_id, UserActivityType.CREATOR_UNFOLLOWED, creator_id)

        logger.info(
            "creator_unfollowed",
            extra={"user_id": str(user_id), "creator_id": str(creator_id)},
        )
        return True

    async def get_followed_creators(
        self,
        user_id: uuid.UUID,
        limit: int,
        cursor: str | None = None,
    ) -> dict:
        """Return followed creators for user as cursor-paginated dict."""
        stmt = (
            select(CreatorUserLike)
            .where(CreatorUserLike.user_id == user_id)
            .options(selectinload(CreatorUserLike.creator))
        )

        page = await cursor_paginate(
            session=self.session,
            stmt=stmt,
            order_by=[(CreatorUserLike.added_at, "desc"), (CreatorUserLike.creator_id, "desc")],
            limit=limit,
            cursor=cursor
        )

        logger.debug(
            "followed_creators_read",
            extra={
                "user_id": str(user_id),
                "total_followed": len(page["items"]),
                "cursor": cursor,
                "limit": limit,
            },
        )

        return {
            "items": [{"creator": item.creator, "followed_at": item.added_at} for item in page["items"]],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"],
        }
