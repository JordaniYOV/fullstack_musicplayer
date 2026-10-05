from uuid import UUID
from datetime import datetime
from pydantic import BaseModel, ConfigDict
from enum import Enum

class CreatorType(str, Enum): 
    ARTIST = "artist"
    BAND = "band"

class CreatorProfileRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"

class CreatorProfileRegister(BaseModel):
    email: str
    password: str 
    name: str
    bio: str | None = None
    type: CreatorType

class CreatorProfileRequestResponse(BaseModel):
    """Ответ пользователю после подачи заявки."""
    request_id: UUID
    status: CreatorProfileRequestStatus
    message: str

class AdminCreatorRequestResponse(BaseModel):
    """Application details visible to admins; credentials are never exposed."""
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    email: str
    bio: str | None
    type: CreatorType
    status: CreatorProfileRequestStatus
    created_at: datetime
    processed_at: datetime | None
    processed_by: UUID | None
    rejection_reason: str | None

class CreatorProfileCreate(BaseModel):
    user_id: UUID
    name: str
    type: CreatorType
    bio: str | None = None
    verified: bool = False
    monthly_listeners: int = 0
    total_listeners: int = 0

class CreatorProfileUpdate(BaseModel):
    """Schema to update creator profile"""
    bio: str | None = None
    name: str | None = None
    type: CreatorType | None = None
    verified: bool | None = None
    monthly_listeners: int | None = None
    total_listeners: int | None = None

class CreatorProfileResponse(BaseModel):
    id: UUID
    name: str
    bio: str | None
    type: CreatorType
    verified: bool
    monthly_listeners: int
    total_plays: int
    user_id: UUID
    
    class Config:
        from_attributes = True

