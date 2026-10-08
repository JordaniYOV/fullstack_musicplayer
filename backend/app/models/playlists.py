import uuid

from datetime import datetime, timezone
from typing import TYPE_CHECKING
from pydantic import model_validator
from sqlalchemy import CheckConstraint, Column, DateTime, UniqueConstraint
from sqlmodel import SQLModel, Field, Relationship, Index

if TYPE_CHECKING:
    from .users import User
    from .tracks import Track

#Conecting model for tracks in playlists 
class PlaylistTrack(SQLModel, table=True):
    playlist_id: uuid.UUID = Field(foreign_key="playlist.id", primary_key=True, ondelete="CASCADE")
    track_id: uuid.UUID = Field(foreign_key="track.id", primary_key=True, ondelete="CASCADE")

    playlist: "Playlist" = Relationship(back_populates="tracks")
    track: "Track" = Relationship(back_populates="playlists")
    order: int = Field(default=0, description="The order of the track in the playlist")
    added_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    __table_args__ = (
        Index("idx_playlist_order", "playlist_id", "order"), 
        Index("idx_playlist_added", "playlist_id", "added_at"),
        UniqueConstraint("playlist_id", "order", name="uq_playlist_track_order"),
        CheckConstraint('"order" >= 0', name="ck_playlist_track_order"),
    )

#Playlist's models
class PlaylistBase(SQLModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    is_public: bool = False

#Properties to receive on item creation
class PlaylistCreate(PlaylistBase):
    pass

#Properties to receive on item update
class PlaylistUpdate(SQLModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    is_public: bool | None = None

    @model_validator(mode="after")
    def reject_null_required_fields(self):
        for field in ("name", "is_public"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self

#DB Model, database table inferred from class name
class Playlist(PlaylistBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)

    owner_id: uuid.UUID = Field(foreign_key="user.id", ondelete="CASCADE")
    owner: "User" = Relationship(back_populates="own_playlists")
    tracks: list["PlaylistTrack"] = Relationship(
        back_populates="playlist",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True,
                                "order_by": "(PlaylistTrack.order, PlaylistTrack.track_id)"},
    )

# Properties to recieve via API
class PlaylistPublic(PlaylistBase):
    pass
