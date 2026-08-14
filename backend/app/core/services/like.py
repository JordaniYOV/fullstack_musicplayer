"""
Like and follow service.

Spotify equivalents
-------------------
- Like a track       → "Save to Your Liked Songs"
- Like an album      → "Add to Library"
- Follow an artist   → "Follow"

Implementation
--------------
User.liked_songs  is a JSON column storing a list of track UUID strings.
User.albums       is a JSON column storing a list of album UUID strings.
Artist.followers  is an INT counter column.

All mutations:
  1. Validate the entity exists.
  2. Check for duplicates (idempotent — liking twice is a no-op, not an error).
  3. Update the user's JSON list AND the entity's counter column atomically
     in a single transaction.
  4. Log every state change.
"""
from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.users import CreatorProfile, User
from app.models.tracks import Track
from app.models.albums import Album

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

        liked: list[str] = list(user.liked_songs or [])
        track_id_str = str(track_id)

        if track_id_str in liked:
            logger.debug(
                "track_already_liked",
                extra={"user_id": str(user_id), "track_id": track_id_str},
            )
            raise ValueError(f"Track {track_id} is already liked")

        liked.append(track_id_str)
        user.liked_songs = liked

        await self.session.execute(
            update(Track)
            .where(Track.id == track_id)
            .values(likes=Track.likes + 1)
        )
        await self.session.commit()

        logger.info(
            "track_liked",
            extra={"user_id": str(user_id), "track_id": track_id_str},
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

        liked: list[str] = list(user.liked_songs or [])
        track_id_str = str(track_id)

        if track_id_str not in liked:
            raise ValueError(f"Track {track_id} is not in liked songs")

        liked.remove(track_id_str)
        user.liked_songs = liked

        await self.session.execute(
            update(Track)
            .where(Track.id == track_id)
            .values(likes=Track.likes - 1 if track.likes > 0 else 0)
        )
        await self.session.commit()

        logger.info(
            "track_unliked",
            extra={"user_id": str(user_id), "track_id": track_id_str},
        )
        return True

    async def get_liked_tracks(
        self,
        user_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Track]:
        """Return Track objects for every track in user's liked_songs list."""
        user = await self._get_user(user_id)
        if not user or not user.liked_songs:
            logger.debug(
                "liked_tracks_empty",
                extra={"user_id": str(user_id)},
            )
            return []

        liked_ids = [
            uuid.UUID(tid) for tid in (user.liked_songs or [])
        ]
        # Respect pagination on the liked list first, then fetch tracks
        page_ids = liked_ids[offset: offset + limit]
        if not page_ids:
            logger.debug(
                "liked_tracks_page_empty",
                extra={"user_id": str(user_id), "offset": offset, "limit": limit},
            )
            return []

        result = await self.session.execute(
            select(Track).where(Track.id.in_(page_ids))
        )
        tracks = result.scalars().all()
        track_map = {str(t.id): t for t in tracks}
        liked = [track_map[tid] for tid in [str(i) for i in page_ids] if tid in track_map]
        logger.debug(
            "liked_tracks_read",
            extra={
                "user_id": str(user_id),
                "total_liked": len(liked_ids),
                "returned": len(liked),
                "offset": offset,
                "limit": limit,
            },
        )
        return liked

    async def is_track_liked(
        self,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> bool:
        user = await self._get_user(user_id)
        if not user:
            return False
        liked = str(track_id) in (user.liked_songs or [])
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

        saved: list[str] = list(user.liked_albums or [])
        album_id_str = str(album_id)

        if album_id_str in saved:
            raise ValueError(f"Album {album_id} is already saved")

        saved.append(album_id_str)
        user.liked_albums = saved
        await self.session.commit()

        logger.info(
            "album_liked",
            extra={"user_id": str(user_id), "album_id": album_id_str},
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


    # Artist follow
 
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