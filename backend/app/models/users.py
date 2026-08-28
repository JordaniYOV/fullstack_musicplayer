# from __future__ import annotations

import uuid
import sqlalchemy as sa
from typing import TYPE_CHECKING, Optional
from datetime import datetime
from enum import Enum
from sqlmodel import SQLModel, Field, Relationship, JSON, Column
from sqlalchemy import Enum as SAEnum, BigInteger
from pydantic import EmailStr

from ..schemas.creator import CreatorProfileRequestStatus, CreatorType

if TYPE_CHECKING:
    from .tracks import Track, UserLikedTrack
    from .albums import Album
    from .playlists import Playlist

class UserRole(str, Enum):
    GUEST = "guest" 
    USER = "user"
    CREATOR = "creator"
    ADMIN = "admin"

# User's Models
class UserBase(SQLModel):
    username: str | None = Field(default=None, max_length=255) 
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    is_active: bool = Field(default=False, description="False if user has not confirmed email yet or has been deactivated")
    has_subscription: bool = Field(default=False, description="True if user has an active subscription")
    role: UserRole = Field(
        default=UserRole.USER, 
        sa_column=sa.Column(SAEnum(
            UserRole, values_callable=lambda x: [e.value for e in x]),
            default=UserRole.USER, 
            nullable=False
    ))

# DB model
class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    hashed_password: str 
    avatar: bytes | None = Field(default=None)
    avatar_type: str | None = Field(default=None, description="MIME type of the avatar image")

    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime | None = Field(default=None, description="the last time when user data was updated")

    user_liked_link: list["UserLikedTrack"] = Relationship(back_populates="user")
    own_playlists: list["Playlist"] = Relationship(back_populates="owner")
    liked_albums: list[uuid.UUID] | None = Field(default=None, sa_column=Column(JSON))
    follows: list[uuid.UUID] | None = Field(default=None, sa_column=Column(JSON))

    creator_profile: Optional["CreatorProfile"] = Relationship(back_populates="user", sa_relationship_kwargs={"uselist": False})
    admin_profile: Optional["AdminProfile"] = Relationship(back_populates="user", sa_relationship_kwargs={"uselist": False})

    @property 
    def is_staff(self) -> bool:
        return self.role in (UserRole.ADMIN, UserRole.CREATOR)

    @property
    def is_admin(self) -> bool:
        return self.role == UserRole.ADMIN  

    @property
    def is_artist(self) -> bool:
        return self.role == UserRole.CREATOR

    @property
    def display_name(self) -> str:
        if self.is_artist and self.creator_profile:
            return self.creator_profile.name or self.username
        return self.username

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

class AdminProfile(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", unique=True)

    access_level: int = Field(default=1,description="1=support, 2=moderator, 3=superadmin")

    user: User = Relationship(back_populates="admin_profile", sa_relationship_kwargs={"uselist": False})
