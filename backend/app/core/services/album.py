from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.albums import Album, AlbumsCover, PopularAlbums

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
    
    