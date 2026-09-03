"""
Like and follow service.

Spotify equivalents
-------------------
- Like a track       -> "Save to Your Liked Songs"
- Like an album      -> "Add to Library"
- Follow an creator  -> "Follow"
"""
from __future__ import annotations

import uuid

from datetime import datetime
from typing import Optional

from sqlalchemy import select, update, delete
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.users import CreatorProfile, User
from app.models.tracks import Track, UserLikedTrack
from app.models.albums import Album, AlbumUserLike
from app.models.creator import CreatorUserLike
from app.core.errors import NotLiked, NotSaved, NotFollowing

from app.logging_config import get_logger

logger = get_logger("app.core.services.like", service="LikeSerice", engine="psycopg3")


class LikeService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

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
        user, track = await self._get_user_and_track(user_id, track_id)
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

        user_liked = UserLikedTrack(user_id=user_id, track_id=track_id)
        self.session.add(user_liked)

        await self.session.execute(
            update(Track)
            .where(Track.id == track_id)
            .values(likes=Track.likes + 1)
        )
        await self.session.commit()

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
        user, track = await self._get_user_and_track(user_id, track_id)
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
            .values(likes=Track.likes - 1 if track.likes > 0 else 0)
        )
        await self.session.commit()

        logger.info(
            "track_unliked",
            extra={"user_id": str(user_id), "track_id": str(track_id)},
        )
        return True

    async def get_liked_tracks(
        self,
        user_id: uuid.UUID,
        limit: int = 50,
        cursor: uuid.UUID | None = None
    ) -> dict[list[Track]]:
        """Return Track objects for every track in user's liked_songs list."""

        stmt = (
            select(UserLikedTrack)
            .where(UserLikedTrack.user_id == user_id)
            .order_by(UserLikedTrack.added_at.desc(), UserLikedTrack.track_id.desc())
            .limit(limit + 1)
            .options(selectinload(UserLikedTrack.track))
        )

        if cursor:
            date_str, track_id = cursor.split("__")
            last_date = datetime.fromisoformat(date_str)

            stmt = stmt.where(
                (UserLikedTrack.added_at < last_date) |
                (
                    (UserLikedTrack.added_at == last_date) &
                    (UserLikedTrack.track_id < uuid.UUID(track_id))
                )
            )

        result = await self.session.execute(stmt)
        liked = result.scalars().all()

        has_more = len(liked) > limit
        liked = liked[:limit]

        next_cursor = None
        if liked and has_more:
            last = liked[-1]
            next_cursor = f"{last.added_at.isoformat()}__{last.track_id}"

        logger.debug(
            "liked_tracks_read",
            extra={
                "user_id": str(user_id),
                "total_liked": len(liked),
                "cursor": cursor,
                "limit": limit,
            },
        )

        return {
            "items": [{"track": item.track, "liked_at": item.added_at} for item in liked],
            "next_cursor": next_cursor,
            "has_more": has_more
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

        self.session.add(AlbumUserLike(user_id=user_id, album_id=album_id))

        await self.session.execute(
            update(Album)
            .where(Album.id == album_id)
            .values(added_count=Album.added_count + 1)
        )
        await self.session.commit()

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
        if result.scalar_one_or_none() is None:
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
            .where(Album.added_count > 0)
            .values(added_count=Album.added_count - 1)
        )
        await self.session.commit()

        logger.info(
            "album_unsaved",
            extra={"user_id": str(user_id), "album_id": str(album_id)},
        )
        return True

    async def get_liked_albums(
        self,
        user_id: uuid.UUID,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict:
        """Return saved albums for user as cursor-paginated dict."""
        stmt = (
            select(AlbumUserLike)
            .where(AlbumUserLike.user_id == user_id)
            .order_by(AlbumUserLike.added_at.desc(), AlbumUserLike.album_id.desc())
            .limit(limit + 1)
            .options(selectinload(AlbumUserLike.album))
        )

        if cursor:
            date_str, album_id = cursor.split("__")
            last_date = datetime.fromisoformat(date_str)

            stmt = stmt.where(
                (AlbumUserLike.added_at < last_date) |
                (
                    (AlbumUserLike.added_at == last_date) &
                    (AlbumUserLike.album_id < uuid.UUID(album_id))
                )
            )

        result = await self.session.execute(stmt)
        saved = result.scalars().all()

        has_more = len(saved) > limit
        saved = saved[:limit]

        next_cursor = None
        if saved and has_more:
            last = saved[-1]
            next_cursor = f"{last.added_at.isoformat()}__{last.album_id}"

        logger.debug(
            "liked_albums_read",
            extra={
                "user_id": str(user_id),
                "total_saved": len(saved),
                "cursor": cursor,
                "limit": limit,
            },
        )

        return {
            "items": [{"album": item.album, "saved_at": item.added_at} for item in saved],
            "next_cursor": next_cursor,
            "has_more": has_more,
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
        creator = await self._get_creator(creator_id)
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

        self.session.add(CreatorUserLike(user_id=user_id, creator_id=creator_id))

        await self.session.execute(
            update(CreatorProfile)
            .where(CreatorProfile.id == creator_id)
            .values(followers=CreatorProfile.followers + 1)
        )
        await self.session.commit()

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
        creator = await self._get_creator(creator_id)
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
            .where(CreatorProfile.followers > 0)
            .values(followers=CreatorProfile.followers - 1)
        )
        await self.session.commit()

        logger.info(
            "creator_unfollowed",
            extra={"user_id": str(user_id), "creator_id": str(creator_id)},
        )
        return True

    async def get_followed_creators(
        self,
        user_id: uuid.UUID,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict:
        """Return followed creators for user as cursor-paginated dict."""
        stmt = (
            select(CreatorUserLike)
            .where(CreatorUserLike.user_id == user_id)
            .order_by(CreatorUserLike.added_at.desc(), CreatorUserLike.creator_id.desc())
            .limit(limit + 1)
            .options(selectinload(CreatorUserLike.creator))
        )

        if cursor:
            date_str, creator_id = cursor.split("__")
            last_date = datetime.fromisoformat(date_str)

            stmt = stmt.where(
                (CreatorUserLike.added_at < last_date) |
                (
                    (CreatorUserLike.added_at == last_date) &
                    (CreatorUserLike.creator_id < uuid.UUID(creator_id))
                )
            )

        result = await self.session.execute(stmt)
        followed = result.scalars().all()

        has_more = len(followed) > limit
        followed = followed[:limit]

        next_cursor = None
        if followed and has_more:
            last = followed[-1]
            next_cursor = f"{last.added_at.isoformat()}__{last.creator_id}"

        logger.debug(
            "followed_creators_read",
            extra={
                "user_id": str(user_id),
                "total_followed": len(followed),
                "cursor": cursor,
                "limit": limit,
            },
        )

        return {
            "items": [{"creator": item.creator, "followed_at": item.added_at} for item in followed],
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    # Private helpers

    async def _get_user(self, user_id: uuid.UUID) -> Optional[User]:
        result = await self.session.execute(
            select(User).where(User.id == user_id)
        )
        return result.scalar_one_or_none()

    async def _get_user_and_track(
        self,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> tuple[Optional[User], Optional[Track]]:
        user = await self._get_user(user_id)
        if user is None:
            return None, None
        result = await self.session.execute(
            select(Track).where(Track.id == track_id)
        )
        return user, result.scalar_one_or_none()

    async def _get_creator(self, creator_id: uuid.UUID) -> CreatorProfile | None:
        result = await self.session.execute(
            select(CreatorProfile).where(CreatorProfile.id == creator_id)
        )
        return result.scalar_one_or_none()