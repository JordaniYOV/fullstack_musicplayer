from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.albums import Album, AlbumsCover 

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
