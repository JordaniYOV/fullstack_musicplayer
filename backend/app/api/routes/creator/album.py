from typing import Annotated
from fastapi import APIRouter, HTTPException, UploadFile, File
from sqlmodel import select

from ...deps import SessionDep, CreatorUser
from app.models.albums import Album, AlbumsCover
from app.crud.track import add_track

router = APIRouter()

@router.post("/me/album")
async def upload_album(
    session: SessionDep, 
    current_user: CreatorUser,
    tracks: Annotated[list[UploadFile], File(description="To add whole album or single track")],
    album_name: str,
    album_cover: UploadFile | None = None,
    release_year:  int = None,
):
    """Create album"""
    if not current_user.creator_profile:
        raise HTTPException(403, "Creator verification required")
    
    statement = select(Album).where(Album.album_name == album_name) 
    album_obj = await session.execute(statement)
    album = album_obj.scalar_one_or_none()
    creatorprofile = current_user.creator_profile

    if album != None: 
        answer = await add_track(
            session=session, 
            track_files=tracks, 
            album_id=album.id, 
            album_existed=True, 
            album_name=album.album_name, 
            creator=current_user.username, 
            creator_id=creatorprofile.id
            )
        return answer
    else:
        cover = await album_cover.read()
        cover_type = album_cover.content_type

        cover = AlbumsCover( 
            album_cover=cover, 
            cover_type=cover_type
        )

        session.add(cover)
        await session.flush()

        album = Album(
            album_name=album_name, 
            creator_name=current_user.username,
            total_tracks=len(tracks), 
            year_release=release_year,
            creator_id=creatorprofile.id, 
            cover_id=cover.id
        )

        session.add(album)
        await session.flush()
        answer = await add_track(
            session=session, 
            track_files=tracks, 
            album_id=album.id, 
            album_existed=False, 
            album_name=album.album_name, 
            creator=current_user.username, 
            creator_id=creatorprofile.id
        )
        return answer
    


