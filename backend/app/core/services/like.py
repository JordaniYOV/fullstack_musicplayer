"""
Like and follow service.

Spotify equivalents
-------------------
- Like a track       → "Save to Your Liked Songs"
- Like an album      → "Add to Library"
- Follow an creator   → "Follow"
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
from app.core.errors import NotLiked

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
        Raises ValueError if already liked (idempotent — caller can ignore).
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
        Raises ValueError if track was not liked.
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
        user, album = await self._get_user_and_album(user_id, album_id)
        if album is None:
            return False
        
        existing = await self.session.execute(
            select(AlbumUserLike).where(
                AlbumUserLike.user_id==user_id,
                AlbumUserLike.album_id==album_id
                )
            )
        
        if existing.scalar_one_or_none() is not None:
            raise ValueError(f"Album {album_id} is already added by user {user_id}")

        user_added = AlbumUserLike(user_id=user_id, album_id=album_id)        
        
        self.session.add(user_added)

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
        user, album = await self._get_user_and_album(user_id, album_id)
        if album is None:
            return False

        saved: list[str] = list(user.liked_albums or [])
        album_id_str = str(album_id)

        if album_id_str not in saved:
            raise ValueError(f"Album {album_id} is not in saved albums")

        saved.remove(album_id_str)
        user.liked_albums = saved
        await self.session.commit()

        logger.info(
            "album_unliked",
            extra={"user_id": str(user_id), "album_id": album_id_str},
        )
        return True

    async def get_liked_albums(
        self,
        user_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Album]:
        user = await self._get_user(user_id)
        if not user or not user.liked_albums:
            logger.debug(
                "liked_albums_empty",
                extra={"user_id": str(user_id)},
            )
            return []

        album_ids = [uuid.UUID(aid) for aid in (user.liked_albums or [])]
        page_ids = album_ids[offset: offset + limit]
        if not page_ids:
            logger.debug(
                "liked_albums_page_empty",
                extra={"user_id": str(user_id), "offset": offset, "limit": limit},
            )
            return []

        result = await self.session.execute(
            select(Album).where(Album.id.in_(page_ids))
        )
        albums = result.scalars().all()
        album_map = {str(a.id): a for a in albums}
        liked = [album_map[aid] for aid in [str(i) for i in page_ids] if aid in album_map]
        logger.debug(
            "liked_albums_read",
            extra={
                "user_id": str(user_id),
                "total_saved": len(album_ids),
                "returned": len(liked),
                "offset": offset,
                "limit": limit,
            },
        )
        return liked


    # Creator follow
 
    async def follow_creator(
        self,
        user_id: uuid.UUID,
        creator_id: uuid.UUID,
    ) -> bool:
        """
        Follow an creator.
        Increments Creator.followers counter.
        Returns False if artist not found.
        Raises ValueError if already following.
        """
        creator = await self._get_creator(creator_id)
        if creator is None:
            logger.warning(
                "follow_creator_not_found",
                extra={"user_id": str(user_id), "creator_id": str(creator_id)},
            )
            return False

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
        creator = await self._get_creator(creator_id)
        if creator is None:
            return False

        await self.session.execute(
            update(CreatorProfile)
            .where(CreatorProfile.id == creator_id)
            .where(CreatorProfile.followers > 0)
            .values(followers=(CreatorProfile.followers - 1))
        )
        await self.session.commit()

        logger.info(
            "creator_unfollowed",
            extra={"user_id": str(user_id), "creator_id": str(creator_id)},
        )
        return True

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

    async def _get_user_and_album(
        self,
        user_id: uuid.UUID,
        album_id: uuid.UUID,
    ) -> tuple[Optional[User], Optional[Album]]:
        user = await self._get_user(user_id)
        if user is None:
            return None, None
        result = await self.session.execute(
            select(Album).where(Album.id == album_id)
        )
        return user, result.scalar_one_or_none()

    async def _get_creator(self, creator_id: uuid.UUID) -> CreatorProfile | None:
        result = await self.session.execute(
            select(CreatorProfile).where(CreatorProfile.id == creator_id)
        )
        return result.scalar_one_or_none()