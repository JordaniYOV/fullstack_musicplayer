from uuid import uuid4, UUID

from typing import TYPE_CHECKING
from datetime import datetime, timedelta, date
from sqlalchemy import UniqueConstraint
from sqlmodel import SQLModel, Field, Relationship, Index
from pydantic import BaseModel

from .albums import Album

if TYPE_CHECKING:
    from .users import CreatorProfile, User
    from .playlists import PlaylistTrack

class UserLikedTrack(SQLModel, table=True):
    user_id: UUID = Field(foreign_key="user.id", primary_key=True, ondelete="CASCADE")
    track_id: UUID = Field(foreign_key="track.id", primary_key=True, ondelete="CASCADE")
    added_at: datetime = Field(default_factory=datetime.now)

    user: "User" = Relationship(back_populates="user_liked_link")
    track: "Track" = Relationship(back_populates="liked_by_link")

    __table_args__ = (
        Index("idx_user_liked_added", "user_id", "added_at"),
    )

class TrackBase(SQLModel):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    title: str = Field(min_length=1, max_length=255)
    duration_sec: int = Field(ge=1)
    daily_plays: int = Field(default=0)
    weekly_plays: int  = Field(default=0)
    monthly_plays: int = Field(default=0)
    all_time_plays: int = Field(default=0)
    likes: int = Field(default=0)
    creator: str = Field(min_length=1, max_length=255)
    genre: str = Field(min_length=1, max_length=255)

class Track(TrackBase, table=True):
    created_at: datetime = Field(default_factory=datetime.now)
    album_id: UUID | None = Field(foreign_key="album.id", default=None, ondelete='CASCADE')
    creator_id: UUID = Field(foreign_key="creatorprofile.id", ondelete='CASCADE')

    creator_profile: "CreatorProfile"= Relationship(back_populates="own_tracks", sa_relationship_kwargs={"uselist": False})
    track_low: "TrackLow" = Relationship(back_populates="track", sa_relationship_kwargs={"uselist": False})
    track_medium: "TrackMedium" = Relationship(back_populates="track", sa_relationship_kwargs={"uselist": False})
    track_high: "TrackHigh" = Relationship(back_populates="track", sa_relationship_kwargs={"uselist": False})
    album: "Album" = Relationship(back_populates="tracks")
    playlists: list["PlaylistTrack"] = Relationship(
        back_populates="track",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True},
    )
    
    liked_by_link: list["UserLikedTrack"] = Relationship(back_populates="track")

class TrackQualityBase(SQLModel):
    id: UUID = Field(primary_key=True, foreign_key="track.id", ondelete='CASCADE')
    audio_file: bytes
    audio_type: str 
    audio_size: int

class TrackLow(TrackQualityBase, table=True):
    track: "Track" = Relationship(back_populates='track_low')

class TrackMedium(TrackQualityBase, table=True):
    track: "Track" = Relationship(back_populates='track_medium')

class TrackHigh(TrackQualityBase, table=True):
    track: "Track" = Relationship(back_populates='track_high')

class PlayEventBase(SQLModel): 
    track_id: UUID = Field(default=None)
    user_id: UUID = Field(default=None)
    duration_listened: int = Field(default=0)
    completed: bool = Field(default=False)

class PlayEvent(PlayEventBase, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    played_at: datetime = Field(default_factory=datetime.now)

    __table_args__ = (Index("idx_playevent_played_at", "played_at"),)

class PlayEventCreate(PlayEventBase): 
    pass

class PlayEventResponse(PlayEventBase):
    id: UUID
    played_at: datetime

class DailyTop(SQLModel, table=True): 
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    chart_date: date = Field(default_factory=date.today, nullable=False)
    track_id: UUID = Field(default=None, foreign_key="track.id", ondelete='CASCADE', nullable=False)
    play_count: int = Field(default=0)
    unique_listeners: int = Field(default=0)
    avg_listen_duration: int = Field(default=0)
    rank_position: int = Field(default=0, nullable=False)
    trend: int = Field(default=0)

    __table_args__ = (
        UniqueConstraint('chart_date', 'track_id', name='uix_daily_track'), 
        Index('idx_daily_top_date_rank', 'chart_date', 'rank_position'),
    )

class WeeklyTop(SQLModel, table=True): 
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    track_id: UUID = Field(default=None, foreign_key="track.id", ondelete='CASCADE', nullable=False)
    year_week: str = Field(default=None)
    week_start: datetime = Field(default_factory=datetime.now)
    week_end: datetime = Field(default_factory=lambda: datetime.now() + timedelta(weeks=1))
    play_count: int = Field(default=0)
    unique_listeners: int = Field(default=0)
    rank_position: int = Field(default=0, nullable=False)
    trend: int = Field(default=0)

    __table_args__ = (
        UniqueConstraint('year_week', 'track_id', name='uix_weekly_track'),
    )

class MonthlyTop(SQLModel, table=True): 
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    track_id: UUID = Field(default=None, foreign_key="track.id", ondelete='CASCADE', nullable=False)
    year_month: str = Field(default=None)
    month_start: datetime = Field(default_factory=datetime.now)
    month_end: datetime = Field(default_factory=lambda: datetime.now() + timedelta(weeks=4))
    play_count: int = Field(default=0)
    unique_listeners: int = Field(default=0)
    rank_position: int = Field(default=0, nullable=False)

    __table_args__ = (
        UniqueConstraint('year_month', 'track_id', name='uix_monthly_track'),
    )

class ChartEntry(BaseModel): 
    rank: int = Field(..., ge=1, le=100)
    track_id: UUID
    title: str
    creator: str
    play_count: int
    unique_listeners: int
    trend: int | None = None
    previous_rank: int | None = None

class ChartResponse(BaseModel): 
    chart_type: str
    period: str
    generated_at: datetime = Field(default_factory=datetime)
    entries: list[ChartEntry]
    total_plays: int

class TrendingTrack(BaseModel): 
    track_id: UUID
    title: str
    creator: str
    duration: int
    plays: int 
    added_at: datetime | None = None
    album_id: UUID | None = None
    album: str | None = None
    current_rank: int
    previous_rank: int | None = None
    position_change: int | None = None
    velocity: float | None = None
