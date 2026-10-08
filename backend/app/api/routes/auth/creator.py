"""
Public creator routes.

GET /creators/top
GET /creators/{creator_id}              Creator profile
GET /creators/{creator_id}/tracks       Creator's top tracks (ranked by all_time_plays)
GET /creators/{creator_id}/albums       Creator's discography
GET /creators/{creator_id}/popular      Creator's most-played tracks (top 10)
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import SessionDep
from app.models.users import CreatorProfile
from app.models.albums import Album
from app.models.tracks import Track
from app.schemas.search import AlbumSearchResult, TrackSearchResult

router = APIRouter(prefix="/creators")


# Response schemas

class CreatorProfileResponse(BaseModel):
    id: uuid.UUID
    name: str
    bio: Optional[str]
    verified: bool
    monthly_listeners: Optional[int]
    followers: Optional[int]
    album_count: int

    class Config:
        from_attributes = True

# Routes 

@router.get(
    "/{creator_id}",
    response_model=CreatorProfileResponse,
    summary="Get creator profile",
)
async def get_creator(creator_id: uuid.UUID, session: SessionDep):
    result = await session.execute(
        select(CreatorProfile)
        .where(CreatorProfile.id == creator_id)
        .options(selectinload(CreatorProfile.own_albums))
    )
    creator = result.scalar_one_or_none()
    if creator is None:
        raise HTTPException(status_code=404, detail="Creator not found")

    return CreatorProfileResponse(
        id=creator.id,
        name=creator.name,
        bio=creator.bio,
        verified=creator.verified,
        monthly_listeners=creator.monthly_listeners,
        followers=creator.followers,
        album_count=len(creator.own_albums),
    )


@router.get(
    "/{creator_id}/tracks",
    response_model=list[TrackSearchResult],
    summary="Creator's tracks sorted by popularity",
)
async def get_creator_tracks(
    creator_id: uuid.UUID,
    session: SessionDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    # Verify artist exists
    creator_result = await session.execute(
        select(CreatorProfile).where(CreatorProfile.id == creator_id)
    )
    if creator_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Creator not found")

    result = await session.execute(
        select(Track)
        .where(Track.creator == (
            await session.execute(
                select(CreatorProfile.name).where(CreatorProfile.id == creator_id)
            )
        ).scalar_one())
        .order_by(Track.all_time_plays.desc())
        .limit(limit)
        .offset(offset)
    )
    tracks = result.scalars().all()

    return [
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
        for t in tracks
    ]


@router.get(
    "/{creator_id}/albums",
    response_model=list[AlbumSearchResult],
    summary="Creator's discography",
)
async def get_creator_albums(
    creator_id: uuid.UUID,
    session: SessionDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    creator_result = await session.execute(
        select(CreatorProfile).where(CreatorProfile.id == creator_id)
    )
    if creator_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Creator not found")

    result = await session.execute(
        select(Album)
        .where(Album.creator_id == creator_id)
        .order_by(Album.year_release.desc())
        .limit(limit)
        .offset(offset)
    )
    albums = result.scalars().all()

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
    "/{creator_id}/popular",
    response_model=list[TrackSearchResult],
    summary="Creator's top 10 most played tracks",
)
async def get_creator_popular_tracks(
    creator_id: uuid.UUID,
    session: SessionDep,
):
    creator_result = await session.execute(
        select(CreatorProfile.name).where(CreatorProfile.id == creator_id)
    )
    creator_name = creator_result.scalar_one_or_none()
    if creator_name is None:
        raise HTTPException(status_code=404, detail="creator not found")

    result = await session.execute(
        select(Track)
        .where(Track.creator == creator_name)
        .order_by(Track.all_time_plays.desc())
        .limit(10)
    )
    tracks = result.scalars().all()

    return [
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
        for t in tracks
    ]