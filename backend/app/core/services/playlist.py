"""
Playlist service.

Responsibilities
----------------
1. Create / read / update / delete playlists with ownership enforcement.
2. Add / remove tracks — validates both playlist and track exist.
3. List a user's own playlists and public playlists.
4. Structured logging on every mutation.

All DB work uses AsyncSession. No Redis needed here — playlists are not
a hot read path that warrants caching in Phase 4.

Ownership rule: only the playlist owner can mutate it. Anyone can read a
public playlist; only the owner can read a private one.
"""
from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import select, func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.playlists import Playlist, PlaylistTrack, PlaylistCreate, PlaylistUpdate
from app.models.tracks import Track
from app.core.services.utils.cursor_pagination import cursor_paginate
from app.schemas.playlist import PlaylistResponse, PlaylistSummary, TrackSummary
from app.logging_config import get_logger

logger = get_logger("app.service.playlist", service="PlaylistService", engine="psycopg3")


class PlaylistTrackAlreadyExists(ValueError):
    """The requested track is already present in this playlist."""


class PlaylistService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # Create

    async def create(
        self,
        owner_id: uuid.UUID,
        data: PlaylistCreate,
    ) -> Playlist:
        """Create a new playlist owned by owner_id."""
        playlist = Playlist(
            name=data.name,
            description=data.description,
            is_public=data.is_public,
            owner_id=owner_id,
        )
        self.session.add(playlist)
        await self._commit()
        await self.session.refresh(playlist)

        logger.info(
            "playlist_created",
            extra={
                "playlist_id": str(playlist.id),
                "owner_id": str(owner_id),
                "name": playlist.name,
                "is_public": playlist.is_public,
            },
        )
        return playlist
    
    # Read
  
    async def get_by_id(
        self,
        playlist_id: uuid.UUID,
        requesting_user_id: Optional[uuid.UUID] = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> Optional[PlaylistResponse]:
        """
        Return a playlist with one ordered page of tracks and the total count.
        Private playlists are only visible to their owner.
        Returns None if not found or not authorised.
        """
        result = await self.session.execute(
            select(Playlist)
            .where(
                Playlist.id == playlist_id,
                or_(Playlist.is_public.is_(True), Playlist.owner_id == requesting_user_id),
            )
        )
        playlist = result.scalar_one_or_none()

        if playlist is None:
            logger.debug(
                "playlist_not_found",
                extra={"playlist_id": str(playlist_id)},
            )
            return None

        page = await cursor_paginate(
            session=self.session,
            stmt=select(Track, PlaylistTrack.order, PlaylistTrack.track_id)
            .join(PlaylistTrack, PlaylistTrack.track_id == Track.id)
            .where(PlaylistTrack.playlist_id == playlist_id),
            order_by=[(PlaylistTrack.order, "asc"), (PlaylistTrack.track_id, "asc")],
            limit=limit, cursor=cursor, scalars=False,
        )
        tracks = [TrackSummary.model_validate(row[0]) for row in page["items"]]

        return PlaylistResponse(
            id=playlist.id,
            name=playlist.name,
            description=playlist.description,
            is_public=playlist.is_public,
            owner_id=playlist.owner_id,
            tracks=tracks,
            track_count=await self._track_count(playlist_id),
            has_more=page["has_more"],
            next_cursor=page["next_cursor"],
        )

    async def get_user_playlists(
        self,
        owner_id: uuid.UUID,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict:
        """Return all playlists owned by a user (public + private)."""
        page = await self._list_summaries(Playlist.owner_id == owner_id, limit, cursor)
        logger.debug(
            "user_playlists_read",
            extra={
                "owner_id": str(owner_id),
                "count": len(page["items"]),
                "limit": limit,
                "cursor": cursor,
            },
        )
        return page

    async def get_public_playlists(
        self,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict:
        """Return all public playlists — used for discovery."""
        page = await self._list_summaries(Playlist.is_public.is_(True), limit, cursor)
        logger.debug(
            "public_playlists_read",
            extra={"count": len(page["items"]), "limit": limit, "cursor": cursor},
        )
        return page

    # Update
    
    async def update(
        self,
        playlist_id: uuid.UUID,
        owner_id: uuid.UUID,
        data: PlaylistUpdate,
    ) -> Optional[PlaylistSummary]:
        """
        Update name / description / is_public.
        Returns None if playlist not found or caller is not the owner.
        """
        playlist = await self._get_owned(playlist_id, owner_id, lock=True)
        if playlist is None:
            return None

        playlist.sqlmodel_update(data.model_dump(exclude_unset=True))
        summary = self._summary(playlist, await self._track_count(playlist_id))
        await self._commit()

        logger.info(
            "playlist_updated",
            extra={
                "playlist_id": str(playlist_id),
                "owner_id": str(owner_id),
                "new_name": summary.name,
            },
        )
        return summary

    # Delete

    async def delete(
        self,
        playlist_id: uuid.UUID,
        owner_id: uuid.UUID,
    ) -> bool:
        """
        Delete a playlist and all its PlaylistTrack rows.
        Returns False if not found or caller is not the owner.
        """
        playlist = await self._get_owned(playlist_id, owner_id, lock=True)
        if playlist is None:
            return False

        await self.session.delete(playlist)
        await self._commit()

        logger.info(
            "playlist_deleted",
            extra={
                "playlist_id": str(playlist_id),
                "owner_id": str(owner_id),
            },
        )
        return True

    # Track management
    
    async def add_track(
        self,
        playlist_id: uuid.UUID,
        owner_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> bool:
        """
        Add a track to a playlist.
        Returns False if playlist not found / not owned / track not found.
        Raises ValueError if track is already in the playlist.
        """
        # Serialize append/remove/delete on this playlist until commit.
        playlist = await self._get_owned(playlist_id, owner_id, lock=True)
        if playlist is None:
            return False

        # Verify track exists
        track_result = await self.session.execute(
            select(Track.id).where(Track.id == track_id)
            .with_for_update(read=True, key_share=True)
        )
        if track_result.scalar_one_or_none() is None:
            await self.session.rollback()
            logger.warning(
                "playlist_add_track_not_found",
                extra={
                    "playlist_id": str(playlist_id),
                    "track_id": str(track_id),
                },
            )
            return False

        # Prevent duplicate entries
        existing = await self.session.execute(
            select(PlaylistTrack).where(
                PlaylistTrack.playlist_id == playlist_id,
                PlaylistTrack.track_id == track_id,
            )
        )
        if existing.scalar_one_or_none() is not None:
            await self.session.rollback()
            raise PlaylistTrackAlreadyExists(f"Track {track_id} is already in playlist {playlist_id}")

        maximum = await self.session.scalar(
            select(func.max(PlaylistTrack.order)).where(PlaylistTrack.playlist_id == playlist_id)
        )

        self.session.add(
            PlaylistTrack(playlist_id=playlist_id, track_id=track_id,
                          order=0 if maximum is None else maximum + 1)
        )
        try:
            await self._commit()
        except IntegrityError as exc:
            # Only a duplicate membership is a conflict; do not hide other DB errors.
            diagnostic = getattr(exc.orig, "diag", None)
            duplicate = (
                getattr(exc.orig, "sqlstate", None) == "23505"
                and getattr(diagnostic, "constraint_name", None) == "playlisttrack_pkey"
            ) or str(exc.orig) == (
                "UNIQUE constraint failed: playlisttrack.playlist_id, playlisttrack.track_id"
            )
            if duplicate:
                raise PlaylistTrackAlreadyExists(
                    f"Track {track_id} is already in playlist {playlist_id}"
                ) from exc
            raise

        logger.info(
            "playlist_track_added",
            extra={
                "playlist_id": str(playlist_id),
                "track_id": str(track_id),
                "owner_id": str(owner_id),
            },
        )
        return True

    async def remove_track(
        self,
        playlist_id: uuid.UUID,
        owner_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> bool:
        """
        Remove a track from a playlist.
        Returns False if playlist not found / not owned / track not in playlist.
        """
        playlist = await self._get_owned(playlist_id, owner_id, lock=True)
        if playlist is None:
            return False

        result = await self.session.execute(
            select(PlaylistTrack).where(
                PlaylistTrack.playlist_id == playlist_id,
                PlaylistTrack.track_id == track_id,
            )
        )
        pt = result.scalar_one_or_none()
        if pt is None:
            await self.session.rollback()
            logger.warning(
                "playlist_remove_track_not_in_playlist",
                extra={
                    "playlist_id": str(playlist_id),
                    "track_id": str(track_id),
                },
            )
            return False

        await self.session.delete(pt)
        await self._commit()

        logger.info(
            "playlist_track_removed",
            extra={
                "playlist_id": str(playlist_id),
                "track_id": str(track_id),
                "owner_id": str(owner_id),
            },
        )
        return True

    # Private helpers

    async def _get_owned(
        self,
        playlist_id: uuid.UUID,
        owner_id: uuid.UUID,
        lock: bool = False,
    ) -> Optional[Playlist]:
        """
        Fetch a playlist and verify ownership in one query.
        Returns None (not raises) so callers decide the HTTP status.
        """
        statement = select(Playlist).where(
            Playlist.id == playlist_id,
            Playlist.owner_id == owner_id,
        ).execution_options(populate_existing=True)
        if lock:
            statement = statement.with_for_update()
        result = await self.session.execute(statement)
        playlist = result.scalar_one_or_none()
        if playlist is None:
            logger.debug(
                "playlist_not_found_or_not_owned",
                extra={
                    "playlist_id": str(playlist_id),
                    "owner_id": str(owner_id),
                },
            )
        return playlist

    async def _track_count(self, playlist_id: uuid.UUID) -> int:
        result = await self.session.execute(
            select(func.count(PlaylistTrack.track_id)).where(PlaylistTrack.playlist_id == playlist_id)
        )
        count = result.scalar_one() or 0
        logger.debug(
            "track_count_read",
            extra={"playlist_id": str(playlist_id), "track_count": count},
        )
        return count

    @staticmethod
    def _summary(playlist: Playlist, count: int) -> PlaylistSummary:
        return PlaylistSummary(
            id=playlist.id, name=playlist.name, description=playlist.description,
            is_public=playlist.is_public, owner_id=playlist.owner_id, track_count=count,
        )

    async def _list_summaries(self, condition, limit: int, cursor: str | None) -> dict:
        count = (
            select(func.count(PlaylistTrack.track_id))
            .where(PlaylistTrack.playlist_id == Playlist.id)
            .correlate(Playlist).scalar_subquery()
        )
        page = await cursor_paginate(
            session=self.session,
            stmt=select(*Playlist.__table__.c, count.label("track_count")).where(condition),
            order_by=[(Playlist.name, "asc"), (Playlist.id, "asc")],
            limit=limit, cursor=cursor, scalars=False,
        )
        return {**page, "items": [PlaylistSummary.model_validate(row) for row in page["items"]]}

    async def _commit(self) -> None:
        try:
            await self.session.commit()
        except SQLAlchemyError:
            await self.session.rollback()
            logger.exception("playlist_transaction_failed")
            raise
