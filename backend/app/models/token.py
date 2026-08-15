from uuid import UUID, uuid4
from datetime import datetime

from sqlmodel import SQLModel, Field


class RefreshToken(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    user_id: UUID = Field(foreign_key="user.id")
    token_hash: str = Field(index=True)
    expires_at: datetime 
    created_at: datetime = Field(default_factory=datetime.now)
    revoked_at: datetime | None = Field(default=None)

