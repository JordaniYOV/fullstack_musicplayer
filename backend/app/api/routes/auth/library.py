"""
Like / follow routes.

Track likes
    POST   /me/tracks/{track_id}/like
    DELETE /me/tracks/{track_id}/like
    GET    /me/tracks/liked

Album saves
    POST   /me/albums/{album_id}/save
    DELETE /me/albums/{album_id}/save
    GET    /me/albums/saved

Creator follows
    POST   /me/creators/{creator_id}/follow
    DELETE /me/creators/{creator_id}/follow
    GET    /me/creators/followed
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException

from app.api.deps import CurrentUser, LikeServiceDep
from app.core.services.like import LikeService
from app.schemas.token import Message
from app.schemas.search import TrackSearchResult, AlbumSearchResult, CreatorSearchResult, PaginationResponse
from app.core.errors import NotSaved, NotFollowing

router = APIRouter(prefix="/me", tags=["library"])


# Track likes

@router.post(
    "/tracks/{track_id}/like",
    response_model=Message,
    summary="Like a track",
)
async def like_track(
    track_id: uuid.UUID,
    current_user: CurrentUser,
    service: LikeServiceDep,
):
    try:
        ok = await service.like_track(
            user_id=current_user.id,
            track_id=track_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if not ok:
        raise HTTPException(status_code=404, detail="Track not found")
    return Message(message="Track added to liked songs")


@router.delete(
    "/tracks/{track_id}/like",
    response_model=Message,
    summary="Unlike a track",
)
async def unlike_track(
    track_id: uuid.UUID,
    current_user: CurrentUser,
    service: LikeServiceDep,
):
  
    ok = await service.unlike_track(
        user_id=current_user.id,
        track_id=track_id,
    )
   
    if not ok:
        raise HTTPException(status_code=404, detail="Track not found")
    return Message(message="Track removed from liked songs")


@router.get(
    "/tracks/liked",
    response_model=PaginationResponse,
    summary="Get liked tracks",
)
async def get_liked_tracks(
    current_user: CurrentUser,
    service: LikeServiceDep,
    limit: int = 20,
    cursor: str | None = None
):
    result = await service.get_liked_tracks(user_id=current_user.id, limit=limit, cursor=cursor)
    tracks = [
        TrackSearchResult(
            id=t.id,
            title=t.title,
            creator=t.creator,
            genre=t.genre,
            duration_sec=t.duration_sec,
            album_id=t.album_id,
            all_time_plays=t.all_time_plays,
            likes=t.likes,
            added_at=item["liked_at"],
        )
        for item in result["items"]
        for t in [item["track"]]
    ]

    return PaginationResponse[TrackSearchResult](
        items=tracks, 
        has_more=result["has_more"],
        next_cursor=result["next_cursor"]
    )


@router.get(
    "/tracks/{track_id}/liked",
    response_model=dict,
    summary="Check if track is liked",
)
async def is_track_liked(
    track_id: uuid.UUID,
    current_user: CurrentUser,
    service: LikeServiceDep,
):
    liked = await service.is_track_liked(
        user_id=current_user.id,
        track_id=track_id,
    )
    return {"track_id": str(track_id), "liked": liked}


# Album saves

@router.post(
    "/albums/{album_id}/save",
    response_model=Message,
    summary="Save an album to library",
)
async def save_album(
    album_id: uuid.UUID,
    current_user: CurrentUser,
    service: LikeServiceDep,
):
    try:
        ok = await service.like_album(
            user_id=current_user.id,
            album_id=album_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if not ok:
        raise HTTPException(status_code=404, detail="Album not found")
    return Message(message="Album saved to library")


@router.delete(
    "/albums/{album_id}/save",
    response_model=Message,
    summary="Remove album from library",
)
async def unsave_album(
    album_id: uuid.UUID,
    current_user: CurrentUser,
    service: LikeServiceDep,
):
    try:
        ok = await service.unlike_album(
            user_id=current_user.id,
            album_id=album_id,
        )
    except NotSaved as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    if not ok:
        raise HTTPException(status_code=404, detail="Album not found")
    return Message(message="Album removed from library")


@router.get(
    "/albums/saved",
    response_model=PaginationResponse,
    summary="Get saved albums",
)
async def get_saved_albums(
    current_user: CurrentUser,
    service: LikeServiceDep,
    limit: int = 20,
    cursor: str | None = None,
):
    result = await service.get_liked_albums(
        user_id=current_user.id,
        limit=limit,
        cursor=cursor,
    )
    albums = [
        AlbumSearchResult(
            id=a.id,
            album_name=a.album_name,
            creator_name=a.creator_name,
            year_release=a.year_release,
            total_tracks=a.total_tracks,
            play_count=a.play_count,
        )
        for item in result["items"]
        for a in [item["album"]]
    ]

    return PaginationResponse[AlbumSearchResult](
        items=albums,
        has_more=result["has_more"],
        next_cursor=result["next_cursor"]
    )


# Creator follows

@router.post(
    "/creators/{creator_id}/follow",
    response_model=Message,
    summary="Follow an creator",
)
async def follow_artist(
    creator_id: uuid.UUID,
    current_user: CurrentUser,
    service: LikeServiceDep,
):
    try:
        ok = await service.follow_creator(
            user_id=current_user.id,
            creator_id=creator_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if not ok:
        raise HTTPException(status_code=404, detail="Creator not found")
    return Message(message="Now following creator")


@router.delete(
    "/creators/{creator_id}/follow",
    response_model=Message,
    summary="Unfollow an artist",
)
async def unfollow_artist(
    creator_id: uuid.UUID,
    current_user: CurrentUser,
    service: LikeServiceDep,
):
    try:
        ok = await service.unfollow_creator(
            user_id=current_user.id,
            creator_id=creator_id,
        )
    except NotFollowing as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    if not ok:
        raise HTTPException(status_code=404, detail="Creator not found")
    return Message(message="Unfollowed creator")


@router.get(
    "/creators/followed",
    response_model=PaginationResponse,
    summary="Get followed creators",
)
async def get_followed_creators(
    current_user: CurrentUser,
    service: LikeServiceDep,
    limit: int = 20,
    cursor: str | None = None,
):
    result = await service.get_followed_creators(
        user_id=current_user.id,
        limit=limit,
        cursor=cursor,
    )
    creators = [
        CreatorSearchResult(
            id=c.id,
            name=c.name,
            bio=c.bio,
            verified=c.verified,
            monthly_listeners=c.monthly_listeners,
            followers=c.followers,
        )
        for item in result["items"]
        for c in [item["creator"]]
    ]

    return PaginationResponse[CreatorSearchResult](
        items=creators,
        has_more=result["has_more"],
        next_cursor=result["next_cursor"]
    )
