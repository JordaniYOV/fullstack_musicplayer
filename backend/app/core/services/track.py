"""
Track service.

Provides genre-based track discovery for the player queue:
when a user starts playback from a block (Trending, Favourites, ...)
and the block has fewer tracks than the queue limit, the frontend
fetches similar tracks by genre via this service to fill the queue.

Endpoint
--------
GET /track/by-genre?genre=Rock&limit=20&exclude=<uuid,uuid,...>

Returns TrackSearchResult[] ordered by all_time_plays DESC.
"""
from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tracks import Track
from app.logging_config import get_logger

logger = get_logger("app.core.services.track", service="TrackService", engine="psycopg3")


class TrackService:
    """Read-only track queries (genre discovery, catalog browsing)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_tracks_by_genre(
        self,
        genre: str,
        limit: int = 20,
        exclude_ids: Optional[list[uuid.UUID]] = None,
    ) -> list[Track]:
        """
        Return tracks matching `genre`, excluding `exclude_ids`,
        ordered by all_time_plays DESC.

        Genre match is case-insensitive exact (genre is a required,
        non-free-text column, so exact ILIKE match is correct).
        """
        stmt = select(Track).where(Track.genre.ilike(genre))
        if exclude_ids:
            stmt = stmt.where(Track.id.notin_(exclude_ids))
        stmt = stmt.order_by(Track.all_time_plays.desc()).limit(limit)
        result = await self.session.execute(stmt)
        tracks = list(result.scalars().all())
        logger.debug(
            "tracks_by_genre_read",
            extra={
                "genre": genre,
                "limit": limit,
                "excluded": len(exclude_ids or []),
                "returned": len(tracks),
            },
        )
        return tracks
