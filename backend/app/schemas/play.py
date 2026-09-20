"""Request and response schemas for play-event ingestion."""

from datetime import datetime, timezone
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PlayEventInput(BaseModel):
    """One client-originated, retry-safe play event for the batch endpoint."""

    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID
    track_id: uuid.UUID
    duration_listened: int = Field(ge=0, le=14_400)
    completed: bool = False
    played_at: datetime

    @field_validator("played_at")
    @classmethod
    def played_at_must_include_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("played_at must include a timezone offset")
        return value


class PlayBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[PlayEventInput] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def event_ids_must_be_unique(self) -> "PlayBatchRequest":
        event_ids = [event.event_id for event in self.events]
        if len(set(event_ids)) != len(event_ids):
            raise ValueError("event_id values must be unique within a batch")
        return self


class PlayEventResult(BaseModel):
    event_id: uuid.UUID
    track_id: uuid.UUID
    status: Literal["queued", "persisted", "duplicate", "failed", "rejected"]
    error: str | None = None


class PlayBatchResponse(BaseModel):
    results: list[PlayEventResult]


class PlayRequest(BaseModel):
    """Legacy single-event payload.

    New clients should call ``PUT /auth/charts/playevent`` and persist the
    generated event id for retries. The defaults keep older clients working,
    but retries without a supplied id cannot be deduplicated.
    """

    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    track_id: uuid.UUID
    duration_listened: int = Field(ge=0, le=14_400)
    completed: bool = False
    played_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("played_at")
    @classmethod
    def normalize_or_default_legacy_time(cls, value: datetime) -> datetime:
        # Legacy callers historically had no timestamp. Treat supplied naive
        # values as UTC; new batch inputs reject them.
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


class PlayResponse(BaseModel):
    """Response for the legacy ``POST /auth/charts/play`` endpoint."""

    event_id: uuid.UUID
    track_id: uuid.UUID
    recorded_at: datetime
    deduplicated: bool = False
    message: str = "Play event accepted"
    status: Literal["queued", "persisted", "duplicate"] | None = None


class CounterUpdate(BaseModel):
    """Internal payload used by the Celery recount task."""

    track_id: str
    daily_plays: int
    weekly_plays: int
    monthly_plays: int
    all_time_plays: int


class PlayEventPublic(BaseModel):
    """Returned by ``GET /auth/charts/play/history``."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    event_id: uuid.UUID = Field(validation_alias="id")
    track_id: uuid.UUID
    duration_listened: int
    completed: bool
    played_at: datetime
