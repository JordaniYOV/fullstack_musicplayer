import uuid

from typing import TYPE_CHECKING
from datetime import datetime

from sqlmodel import SQLModel, Field, Relationship, Index

if TYPE_CHECKING:
    from .tracks import Track
    from .users import User
    from .creator import CreatorProfile

#Album's model
class AlbumBase(SQLModel):
    album_name: str = Field(min_length=1, max_length=255)
    creator_name: str = Field(min_length=1, max_length=255) 
    total_tracks: int 
    play_count: int = Field(default=0)
    added_count: int = Field(default=0)
    year_release: int = Field(le=3000, ge=1000)
    
#DB model
class Album(AlbumBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    creator_id: uuid.UUID = Field(foreign_key="creatorprofile.id", ondelete='CASCADE')
    cover_id: uuid.UUID = Field(foreign_key='albumscover.id', ondelete="CASCADE")
    
    creator_profile: "CreatorProfile" = Relationship(back_populates="own_albums")
    tracks: list["Track"] = Relationship(back_populates="album", cascade_delete=True)
    cover: "AlbumsCover" = Relationship(back_populates="album")
    albums_by_link: "AlbumUserLike" = Relationship(back_populates="album")

#Album cover table
class AlbumsCover(SQLModel, table=True): 
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    album_cover: bytes
    cover_type: str 
    
    album: "Album" = Relationship(back_populates="cover")

#Popular albums
class PopularAlbums(SQLModel, table=True): 
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    album_id: uuid.UUID = Field(foreign_key="album.id", ondelete='CASCADE')
    period: str 
    play_count: int
    calculated_at: datetime = Field(default_factory=datetime.now)
    # album: "Album" = Relationship(back_populates="popular_albums")

#Album UserLike
class AlbumUserLike(SQLModel, table=True):
    user_id: uuid.UUID = Field(primary_key=True, foreign_key="user.id", ondelete="CASCADE")
    album_id: uuid.UUID = Field(primary_key=True, foreign_key="album.id", ondelete="CASCADE")

    added_at: datetime = Field(default_factory=datetime.now)
    user: "User" = Relationship(back_populates="user_albums_link")
    album: "Album" = Relationship(back_populates="albums_by_link")

    __table_args__ = (
        Index("idx_user_album_added", "user_id", "added_at"),
    )
