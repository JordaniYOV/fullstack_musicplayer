from typing import List

from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from sqlalchemy import func
from sqlalchemy.ext.asyncio.session import AsyncSession
from sqlmodel import select

from ...deps import SessionDep, CreatorUser
from app.models.albums import Album, AlbumsCover
from app.models.tracks import Track
from app.crud.track import add_track

router = APIRouter()


async def _sync_total_tracks(session: AsyncSession, album: Album) -> None:
    """Recalculate album.total_tracks from the DB after a batch add.

    The frontend uploads tracks in sequential batches, so len(tracks) of a
    single request is not the album's real track count.
    """
    count_stmt = select(func.count()).select_from(Track).where(Track.album_id == album.id)
    count_res = await session.execute(count_stmt)
    album.total_tracks = count_res.scalar_one()
    session.add(album)
    await session.commit()


@router.post("/me/album")
async def upload_album(
    session: SessionDep,
    current_user: CreatorUser,
    album_name: str = Form(...),
    tracks: List[UploadFile] = File(description="Load tracks"),
    album_cover: UploadFile | None = File(None),
    release_year: int | None = Form(None),
):
    """
    Create an album or add a batch of tracks to an existing one.
    """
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
            creator_id=creatorprofile.id,
        )
        return answer

    if album_cover is None:
        raise HTTPException(
            400,
            "album_cover file is required when creating a new album",
        )

    cover = await album_cover.read()
    cover_type = album_cover.content_type

    cover = AlbumsCover(
        album_cover=cover,
        cover_type=cover_type,
    )

    session.add(cover)
    await session.flush()

    album = Album(
        album_name=album_name,
        creator_name=current_user.username,
        total_tracks=len(tracks),
        year_release=release_year,
        creator_id=creatorprofile.id,
        cover_id=cover.id,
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
        creator_id=creatorprofile.id,
    )
    return answer