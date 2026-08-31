from __future__ import annotations
import uuid

from datetime import datetime
from typing import TYPE_CHECKING

from sqlmodel import Field, SQLModel, Relationship, Column, Index
from pydantic import EmailStr
from sqlalchemy import BigInteger

from ..schemas.creator import CreatorType, CreatorProfileRequestStatus

if TYPE_CHECKING:
    from .users import User 
    from .tracks import Track
    from .albums import Album

class CreatorProfile(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", unique=True)
    
    name: str = Field(min_length=1, max_length=255)
    hashed_password: str 
    bio: str | None = Field(default=None, max_length=2000)
    type: CreatorType = Field(default=CreatorType.ARTIST)

    verified: bool = False
    verified_at: datetime | None = Field(default=None, description="The date when the artist was verified by an admin")
    
    monthly_listeners: int | None = Field(default=0, sa_column=Column(BigInteger))
    total_plays: int | None = Field(default=0, sa_column=Column(BigInteger))
    followers: int | None = Field(default=0, sa_column=Column(BigInteger))

    own_tracks: list["Track"] = Relationship(back_populates="creator_profile", cascade_delete=True)
    own_albums: list["Album"] = Relationship(back_populates="creator_profile", cascade_delete=True)
    user: User = Relationship(back_populates="creator_profile", sa_relationship_kwargs={"uselist": False}) 
    creator_by_link: "CreatorUserLike" = Relationship(back_populates="creator")

class CreatorProfileRequest(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str
    hashed_password: str
    email: EmailStr
    bio: str | None = Field(default=None)
    type: CreatorType = Field(default=CreatorType.ARTIST)
    status: CreatorProfileRequestStatus
    created_at: datetime = Field(default_factory=datetime.now)
    processed_at: datetime | None = Field(default=None)
    processed_by: uuid.UUID | None = Field(default=None)
    rejection_reason: str | None = Field(default=None)

class CreatorUserLike(SQLModel, table=True):
    user_id: uuid.UUID = Field(primary_key=True, foreign_key="user.id", ondelete="CASCADE")
    creator_id: uuid.UUID = Field(primary_key=True, foreign_key="creatorprofile.id", ondelete="CASCADE")

    added_at: datetime = Field(default_factory=datetime.now)
    user: "User" = Relationship(back_populates="user_creator_link")
    creator: "CreatorProfile" = Relationship(back_populates="creator_by_link")

    __table_args__ = (
        Index("idx_user_creator_added", "user_id", "added_at"),
    )