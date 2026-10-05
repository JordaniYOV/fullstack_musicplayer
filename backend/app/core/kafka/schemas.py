import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from app.schemas.creator import CreatorType


MAX_PLAY_EVENT_AGE = timedelta(days=30)
MAX_PLAY_EVENT_FUTURE_SKEW = timedelta(minutes=5)


def normalize_utc_naive(value: datetime) -> datetime:
    """Return a naive UTC datetime for the existing TIMESTAMP columns.

    Legacy producers emitted naive timestamps, which are interpreted as UTC.
    New producers may send an offset-aware timestamp; that value is converted
    to UTC before the timezone information is removed.
    """
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def validate_play_event_timestamp(
    played_at: datetime,
    *,
    now: datetime | None = None,
) -> datetime:
    """Validate the replay window and return ``played_at`` as naive UTC.

    Events older than the database cleanup horizon cannot be deduplicated
    safely after their original row is deleted, so they are rejected instead
    of being counted again. A small future skew is tolerated for client clocks.
    """
    normalized = normalize_utc_naive(played_at)
    current = normalize_utc_naive(now or datetime.now(timezone.utc))

    if normalized < current - MAX_PLAY_EVENT_AGE:
        raise ValueError("play event is older than the 30-day replay window")
    if normalized > current + MAX_PLAY_EVENT_FUTURE_SKEW:
        raise ValueError("play event is more than 5 minutes in the future")
    return normalized

class KafkaMessage(BaseModel): 
    """Common envelope fields present on every message"""
    event_id: uuid.UUID = Field(default_factory=uuid.uuid4, description="Unique identifier for the event")
    produced_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        description="Timestamp when the event was produced",
    )
    schema_version: int = Field(default = 1)

    @field_validator("produced_at")
    @classmethod
    def normalise_produced_at(cls, value: datetime) -> datetime:
        return normalize_utc_naive(value)

    def to_bytes(self) -> bytes:
        return self.model_dump_json().encode("utf-8")
    
    @classmethod
    def from_bytes(cls, data: bytes) -> "KafkaMessage":
        return cls.model_validate_json(data.decode("utf-8"))
    

class CreatorProfileRequestMessage(KafkaMessage):
    request_id: uuid.UUID
    name: str
    email: str
    bio: str | None = None
    type: CreatorType
    timestamp: datetime


class AdminNotificationMessage(KafkaMessage):
    type: Literal["new_creator_request"] = "new_creator_request"
    request_id: uuid.UUID
    email: str
    message: str


class PlayEventMessage(KafkaMessage):
    """
    Produced by POST /charts/play after a successful play event. 
    Partitioned by track_id so all events for the same track land on the same partition, allowing for efficient aggregation.
    """
    event_id: uuid.UUID = Field(..., description="Stable client-generated idempotency key")
    schema_version: Literal[1] = 1
    track_id: uuid.UUID
    user_id: uuid.UUID
    duration_listened: int = Field(ge=0, le=14_400)
    completed: bool
    played_at: datetime

    @field_validator("played_at")
    @classmethod
    def normalise_played_at(cls, value: datetime) -> datetime:
        # Age validation is intentionally repeated at persistence time so a
        # record delayed in Kafka cannot bypass the replay-safety boundary.
        return normalize_utc_naive(value)

class PlayEventDLQMessage(KafkaMessage):
    """
    Wraps a failed play-event message with error context
    """
    original_topic: str
    original_partition: int
    original_offset: int
    raw_value: str 
    error_type: str
    error_message: str
    failed_at: datetime = Field(default_factory=datetime.now, description="Timestamp when the message failed processing")

class UserLikeMessage(KafkaMessage):
    """
    Produced when a user lieks or unlikes a track / album.
    action: "like" or "unlike"
    entity_type: "track" or "album"
    """

    user_id: uuid.UUID
    entity_id: uuid.UUID
    entity_type: str
    action: str

class ChartUpdateMessage(KafkaMessage):
    """
    Produced by Celery aggregation tasks after writing tto FailyTop/WeeklyTop/MonthlyTop
    Consumers can use this to notify clients that the chart has changed.
    """

    chart_type: str
    period: str
    tracks_count: int
    aggregated_at: datetime = Field(default_factory=datetime.now, description="Timestamp when the chart was aggregated")
