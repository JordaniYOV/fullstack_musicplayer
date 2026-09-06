"""
Public album routes.

GET /albums/{album_id}           Album detail with track list
GET /albums/{album_id}/tracks    Album's tracks in order
GET /albums/popular              Most-played albums (uses PopularAlbums table)
GET /albums/new-releases         Most recently released albums
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import AlbumServiceDep, SessionDep
from app.models.albums import Album
from app.models.tracks import Track
from app.schemas.search import AlbumSearchResult, PaginationResponse, TrackSearchResult
from app.schemas.playlist import TrackSummary
from app.schemas.search import AlbumSearchResult

router = APIRouter(prefix="/albums", tags=["albums"])


# Routes 

@router.get(
    "/cover", 
    summary="Get album's cover", 
)
async def get_albums_cover(service: AlbumServiceDep, album_id):
    """
    Recieve album's cover with album_id
    """
    cover = await service.get_album_cover(album_id)

    return Response(
            content=cover.album_cover,
            media_type=cover.cover_type,
            headers={"Cache-Control": "public, max-age=86400"}
        )

@router.get(
    "/popular",
    response_model=list[AlbumSearchResult],
    summary="Most played albums",
    description=(
        "Returns albums ranked by play_count. "
        "Falls back to direct Album.play_count ordering if the PopularAlbums "
        "aggregation table is empty."
    ),
)
async def get_popular_albums(
    service: AlbumServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
):
    # Try PopularAlbums table first (populated by Celery aggregation)
    albums = await service.get_popular_albums(limit=limit)

    return [
        AlbumSearchResult(
            id=a.id,
            album_name=a.album_name,
            creator_name=a.creator_name,
            year_release=a.year_release,
            total_tracks=a.total_tracks,
            play_count=a.play_count,
        )
        for a in albums
    ]


@router.get(
    "/new-releases",
    response_model=list[AlbumSearchResult],
    summary="Most recently released albums",
)
async def get_new_releases(
    service: AlbumServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
):
    albums = await service.get_new_releases(limit=limit)

    return [
        AlbumSearchResult(
            id=a.id,
            album_name=a.album_name,
            creator_name=a.creator_name,
            year_release=a.year_release,
            total_tracks=a.total_tracks,
            play_count=a.play_count,
        )
        for a in albums
    ]


@router.get(
    "/{album_id}",
    response_model=AlbumSearchResult,
    summary="Album detail with full track list",
)
async def get_album(album_id: uuid.UUID, service: AlbumServiceDep):
    """
    Return album metadata
    """
    album = await service.get_album_with_track(album_id=album_id)

    return AlbumSearchResult(
        id=album.id,
        album_name=album.album_name,
        creator_name=album.creator_name,
        year_release=album.year_release,
        total_tracks=album.total_tracks,
        play_count=album.play_count,
    )

@router.get(
    "/{album_id}/tracks",
    response_model=PaginationResponse,
    summary="Album tracks",
)
async def get_album_tracks(
    service: AlbumServiceDep,
    album_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=200),
    cursor: str | None = None
):
    result = await service.get_album_tracks(album_id=album_id, limit=limit, cursor=cursor)

    tracks =  [
        TrackSearchResult(
            id=t.id,
            title=t.title,
            creator=t.creator,
            genre=t.genre,
            duration_sec=t.duration_sec,
            album_id=t.album_id,
            all_time_plays=t.all_time_plays,
            likes=t.likes,
        )
        for item in result["items"]
        for t in [item["track"]]
    ]

    return PaginationResponse[TrackSearchResult](
        items=tracks,
        has_more=result["has_more"], 
        next_cursor=result["next_cursor"]
    )