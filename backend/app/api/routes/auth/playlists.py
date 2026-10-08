"""
Playlist routes.

POST   /playlists                         Create playlist
GET    /playlists                         List current user's playlists
GET    /playlists/public                  Browse public playlists
GET    /playlists/{id}                    Get full playlist with tracks
PATCH  /playlists/{id}                    Update name/description/visibility
DELETE /playlists/{id}                    Delete playlist
POST   /playlists/{id}/tracks             Add track
DELETE /playlists/{id}/tracks/{track_id}  Remove track
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import CurrentUser, OptionalCurrentUser, PlaylistServiceDep
from app.core.services.playlist import PlaylistTrackAlreadyExists
from app.core.services.utils.cursor_pagination import InvalidCursorError
from app.schemas.search import PaginationResponse
from app.models.playlists import PlaylistCreate, PlaylistUpdate
from app.schemas.playlist import (
    AddTrackRequest,
    PlaylistResponse,
    PlaylistSummary,
)
from app.schemas.token import Message

router = APIRouter(prefix="/playlists", tags=["playlists"])


# ------------------------------------------------------------------
# Create
# ------------------------------------------------------------------

@router.post(
    "",
    response_model=PlaylistSummary,
    status_code=201,
    summary="Create a playlist",
)
async def create_playlist(
    data: PlaylistCreate,
    current_user: CurrentUser,
    service: PlaylistServiceDep,
):
    playlist = await service.create(
        owner_id=current_user.id,
        data=data,
    )
    return PlaylistSummary(
        id=playlist.id,
        name=playlist.name,
        description=playlist.description,
        is_public=playlist.is_public,
        owner_id=playlist.owner_id,
        track_count=0,
    )


# ------------------------------------------------------------------
# List / browse
# ------------------------------------------------------------------

@router.get(
    "",
    response_model=PaginationResponse[PlaylistSummary],
    summary="My playlists",
)
async def list_my_playlists(
    current_user: CurrentUser,
    service: PlaylistServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=2048),
):
    try:
        return await service.get_user_playlists(
            owner_id=current_user.id, limit=limit, cursor=cursor,
        )
    except InvalidCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/public",
    response_model=PaginationResponse[PlaylistSummary],
    summary="Browse public playlists",
)
async def list_public_playlists(
    service: PlaylistServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=2048),
):
    try:
        return await service.get_public_playlists(limit=limit, cursor=cursor)
    except InvalidCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ------------------------------------------------------------------
# Single playlist
# ------------------------------------------------------------------

@router.get(
    "/{playlist_id}",
    response_model=PlaylistResponse,
    summary="Get playlist with tracks",
)
async def get_playlist(
    playlist_id: uuid.UUID,
    service: PlaylistServiceDep,
    current_user: OptionalCurrentUser,
    limit: int = Query(default=100, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=2048),
):
    user_id = current_user.id if current_user else None
    try:
        playlist = await service.get_by_id(
            playlist_id=playlist_id, requesting_user_id=user_id,
            limit=limit, cursor=cursor,
        )
    except InvalidCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if playlist is None:
        raise HTTPException(
            status_code=404,
            detail="Playlist not found or access denied",
        )
    return playlist



# ------------------------------------------------------------------
# Update
# ------------------------------------------------------------------

@router.patch(
    "/{playlist_id}",
    response_model=PlaylistSummary,
    summary="Update playlist metadata",
)
async def update_playlist(
    playlist_id: uuid.UUID,
    data: PlaylistUpdate,
    current_user: CurrentUser,
    service: PlaylistServiceDep,
):
    updated = await service.update(
        playlist_id=playlist_id,
        owner_id=current_user.id,
        data=data,
    )
    if updated is None:
        raise HTTPException(
            status_code=404,
            detail="Playlist not found or you are not the owner",
        )
    return updated


# ------------------------------------------------------------------
# Delete
# ------------------------------------------------------------------

@router.delete(
    "/{playlist_id}",
    response_model=Message,
    summary="Delete a playlist",
)
async def delete_playlist(
    playlist_id: uuid.UUID,
    current_user: CurrentUser,
    service: PlaylistServiceDep,
):
    deleted = await service.delete(
        playlist_id=playlist_id,
        owner_id=current_user.id,
    )
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail="Playlist not found or you are not the owner",
        )
    return Message(message="Playlist deleted")


# ------------------------------------------------------------------
# Track management
# ------------------------------------------------------------------

@router.post(
    "/{playlist_id}/tracks",
    response_model=Message,
    summary="Add a track to a playlist",
)
async def add_track(
    playlist_id: uuid.UUID,
    body: AddTrackRequest,
    current_user: CurrentUser,
    service: PlaylistServiceDep,
):
    try:
        ok = await service.add_track(
            playlist_id=playlist_id,
            owner_id=current_user.id,
            track_id=body.track_id,
        )
    except PlaylistTrackAlreadyExists as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if not ok:
        raise HTTPException(
            status_code=404,
            detail="Playlist or track not found, or you are not the owner",
        )
    return Message(message="Track added to playlist")


@router.delete(
    "/{playlist_id}/tracks/{track_id}",
    response_model=Message,
    summary="Remove a track from a playlist",
)
async def remove_track(
    playlist_id: uuid.UUID,
    track_id: uuid.UUID,
    current_user: CurrentUser,
    service: PlaylistServiceDep,
):
    ok = await service.remove_track(
        playlist_id=playlist_id,
        owner_id=current_user.id,
        track_id=track_id,
    )
    if not ok:
        raise HTTPException(
            status_code=404,
            detail="Playlist or track not found, or you are not the owner",
        )
    return Message(message="Track removed from playlist")
