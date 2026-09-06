from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.albums import Album, AlbumsCover, PopularAlbums
from app.models.tracks import Track
from app.core.errors import NotFoundError
from app.core.services.utils.cursor_pagination import cursor_paginate

class AlbumService:
    def __init__(self, session: AsyncSession):
        self.session = session
    
    async def get_album_cover(self, album_id):
        """
        Recieve album cover by album_id
        """
        album_obj = await self.session.execute(
            select(Album)
            .where(Album.id == album_id)
        )

        album = album_obj.scalar_one_or_none()

        cover_id = album.cover_id

        cover_obj = await self.session.execute(
            select(AlbumsCover)
            .where(AlbumsCover.id == cover_id)
        )

        cover = cover_obj.scalar_one_or_none()

        return cover

    async def get_popular_albums(
            self, limit: int
    ):
        pop_result = await self.session.execute(
        select(PopularAlbums)
        .order_by(PopularAlbums.play_count.desc())
        .limit(limit)
        )
        popular = pop_result.scalars().all()

        if popular:
            album_ids = [p.album_id for p in popular]
            albums_result = await self.session.execute(
                select(Album).where(Album.id.in_(album_ids))
            )
            album_map = {a.id: a for a in albums_result.scalars().all()}
            albums = [album_map[p.album_id] for p in popular if p.album_id in album_map]
        else:
            result = await self.session.execute(
                select(Album)
                .order_by(Album.play_count.desc())
                .limit(limit)
            )
            albums = result.scalars().all()

        return albums
    
    async def get_new_releases(
            self, limit: int
    ):
        result = await self.session.execute(
        select(Album)
        .order_by(Album.year_release.desc())
        .limit(limit)
        )
        albums = result.scalars().all()

        return albums
    
    async def get_album_metadata(
            self,
            album_id: UUID
    ):
        result = await self.session.execute(
            select(Album)
            .where(Album.id == album_id)
            .options(selectinload(Album.tracks))
        )
        album = result.scalar_one_or_none()
        if album is None:
            raise NotFoundError(resource="Album", identifier=album_id)
    
        return album 
    
    async def get_album_tracks(
            self,
            album_id: UUID,
            limit: int,
            cursor: str | None = None
    ):
        album_result = await self.session.execute(
            select(Album).where(Album.id == album_id)
        )
        if album_result.scalar_one_or_none() is None:
            raise NotFoundError(resource="Album", identifier=album_id)
        
        stmt = select(Track).where(Track.album_id == album_id)

        page = await cursor_paginate(
            session=self.session,
            stmt=stmt,
            order_by=[(Track.created_at, "asc")],
            limit=limit,
            cursor=cursor,
        )

        return {
            "items": [{"track": item.track, "added_at": item.created_at} for item in page["items"]],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"]
        }
