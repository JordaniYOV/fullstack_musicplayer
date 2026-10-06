"""User actions, retained independently of the current library state."""

from datetime import datetime, timezone
from enum import Enum
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Column, DateTime, Enum as SAEnum, Index
from sqlmodel import Field, SQLModel


class UserActivityType(str, Enum):
    PLAY_BATCH_SUBMITTED = "play_batch_submitted"
    TRACK_LIKED = "track_liked"
    TRACK_UNLIKED = "track_unliked"
    ALBUM_SAVED = "album_saved"
    ALBUM_UNSAVED = "album_unsaved"
    CREATOR_FOLLOWED = "creator_followed"
    CREATOR_UNFOLLOWED = "creator_unfollowed"


class UserActivityEvent(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    user_id: UUID = Field(foreign_key="user.id", ondelete="CASCADE")
    event_type: UserActivityType = Field(sa_column=Column(
        SAEnum(UserActivityType, values_callable=lambda enum: [item.value for item in enum],
               native_enum=False, create_constraint=True, name="user_activity_type"),
        nullable=False,
    ))
    entity_id: UUID | None = Field(default=None)
    records_count: int | None = Field(default=None)
    occurred_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    __table_args__ = (
        CheckConstraint(
            "(event_type = 'play_batch_submitted' AND entity_id IS NULL "
            "AND records_count IS NOT NULL AND records_count > 0) OR "
            "(event_type <> 'play_batch_submitted' AND entity_id IS NOT NULL "
            "AND records_count IS NULL)",
            name="ck_user_activity_payload",
        ),
        Index("idx_user_activity_user_time", "user_id", "occurred_at"),
        Index("idx_user_activity_type_time_entity", "event_type", "occurred_at", "entity_id"),
    )
