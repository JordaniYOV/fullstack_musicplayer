"""
Search response schemas.

Search returns a unified response with separate buckets for each entity type
so the frontend can render sections ("Tracks", "Albums", "Artists") from one
request instead of three.
"""
from __future__ import annotations

from typing import TypeVar, Generic
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

T = TypeVar('T')

class PaginationResponse(BaseModel, Generic[T]):
    items: list[T]
    has_more: bool
    next_cursor: str | None = None

class TrackSearchResult(BaseModel):
    id: UUID
    title: str
    creator: str
    genre: str
    duration_sec: int
    album_id: UUID | None = None
    all_time_plays: int
    likes: int
    added_at: datetime | None = None

    class Config:
        from_attributes = True


class AlbumSearchResult(BaseModel):
    id: UUID
    album_name: str
    creator_name: str
    year_release: int
    total_tracks: int
    play_count: int

    class Config:
        from_attributes = True


class CreatorSearchResult(BaseModel):
    id: UUID
    name: str
    bio: str | None = None
    verified: bool
    monthly_listeners: int | None = None
    followers: int | None = None

    class Config:
        from_attributes = True

class SearchResponse(BaseModel):
    query: str
    tracks: list[TrackSearchResult] = Field(default_factory=list)
    albums: list[AlbumSearchResult] = Field(default_factory=list)
    creators: list[CreatorSearchResult] = Field(default_factory=list)
    total_tracks: int = 0
    total_albums: int = 0
    total_creators: int = 0