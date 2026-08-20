
from sqlmodel import select
from typing import Annotated

from fastapi import APIRouter, UploadFile, File
# from ....core.redis.redis import redis_client

from app.api.deps import SessionDep
from app.models.albums import Album, AlbumsCover
from app.models.users import CreatorProfile
from app.crud.track import add_track

router = APIRouter(tags=['tracks_private'])

@router.post('/add/album-tracks')
async def upload_tracks(
    session: SessionDep, 
    tracks: Annotated[list[UploadFile], File(description="To add whole album or single track")],
    creator_name: str, 
    album_name: str,
    album_cover: UploadFile | None = None,
    year_release:  int = None
):

    statement = select(Album).where(Album.album_name == album_name)
    album_obj = await session.execute(statement)
    album = album_obj.scalar_one_or_none()

    if album != None: 
        answer = await add_track(session=session, track_files=tracks, album_id=album.id, album_existed=True, album_name=album.album_name, creator=creator_name)
        return answer
    else:
        cover = await album_cover.read()
        cover_type = album_cover.content_type
        creator_obj = await session.execute(select(CreatorProfile).where(CreatorProfile.name == creator_name))
        creator = creator_obj.scalar_one_or_none()

        cover = AlbumsCover( 
            album_cover=cover, 
            cover_type=cover_type
        )

        session.add(cover)
        await session.flush()

        album = Album(
            album_name=album_name, 
            creator_name=creator_name,
            total_tracks=len(tracks), 
            year_release=year_release,
            creator_id=creator.id, 
            cover_id=cover.id
        )

        session.add(album)
        await session.flush()
        answer = await add_track(session=session, track_files=tracks, album_id=album.id, album_existed=False, album_name=album.album_name, creator=creator_name)
        return answer
    
