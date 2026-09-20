"""Kafka-first ingestion service for client play events."""

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from redis import asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.kafka.producer import KafkaRecord
from app.core.kafka.schemas import MAX_PLAY_EVENT_AGE, PlayEventMessage, validate_play_event_timestamp
from app.core.kafka.topics import PLAY_EVENTS_RETENTION, TOPIC_PLAY_EVENTS
from app.core.services.play_event_store import PermanentPlayEventError, PlayEventStore
from app.core.services.play_event_recount import maybe_trigger_recount
from app.logging_config import get_logger
from app.models.tracks import PlayEvent, Track
from app.schemas.play import (
    PlayBatchRequest,
    PlayBatchResponse,
    PlayEventInput,
    PlayEventResult,
    PlayRequest,
    PlayResponse,
)


logger = get_logger("app.service.play_event", service="PlayEventService")
# Kept only as an import-compatible constant for older callers. Redis-based
# user/track deduplication has intentionally been removed; event_id is now the
# durable idempotency key.
DEDUP_WINDOW_SECONDS = 30
# Leave the full broker retention plus a processing margin before raw-event
# cleanup removes the durable idempotency key. Older valid events bypass Kafka.
MAX_QUEUED_EVENT_AGE = MAX_PLAY_EVENT_AGE - PLAY_EVENTS_RETENTION - timedelta(days=1)


class PlayEventValidationUnavailableError(RuntimeError):
    """Track validation could not reach durable storage before publication."""


class PlayEventUnavailableError(RuntimeError):
    """An event could neither be broker-acknowledged nor persisted locally."""


class PlayEventNotFoundError(ValueError):
    """The requested track does not exist."""


class PlayEventService:
    """Validate and dispatch play events, falling back to durable storage.

    The Kafka consumer owns normal persistence.  Synchronous persistence is a
    serial fallback only, because an ``AsyncSession`` cannot be shared across
    concurrent writes.
    """

    def __init__(
        self,
        session: AsyncSession,
        redis: aioredis.Redis | None = None,
        kafka_producer: Any | None = None,
    ) -> None:
        self.session = session
        self.redis = redis
        self.kafka_producer = kafka_producer
        self.logger = logger.bind(instance_id=id(self))

    async def record_batch(
        self,
        user_id: uuid.UUID,
        payload: PlayBatchRequest,
    ) -> PlayBatchResponse:
        """Accept a batch and return one disposition per input, in order."""
        messages: list[PlayEventMessage | None] = []
        results: list[PlayEventResult | None] = []

        for event in payload.events:
            try:
                # Enforce the replay boundary before an event can enter Kafka.
                played_at = validate_play_event_timestamp(event.played_at)
                messages.append(
                    PlayEventMessage(
                        event_id=event.event_id,
                        track_id=event.track_id,
                        user_id=user_id,
                        duration_listened=event.duration_listened,
                        completed=event.completed,
                        played_at=played_at,
                    )
                )
                results.append(None)
            except ValueError as exc:
                messages.append(None)
                results.append(self._result(event, "rejected", str(exc)))

        valid_indexes = [index for index, message in enumerate(messages) if message is not None]
        if valid_indexes:
            existing_track_ids = await self._existing_track_ids(
                [messages[index].track_id for index in valid_indexes if messages[index] is not None]
            )
            for index in valid_indexes:
                message = messages[index]
                assert message is not None
                if message.track_id not in existing_track_ids:
                    results[index] = self._result(
                        payload.events[index], "rejected", "Track not found"
                    )

        candidates = [
            index
            for index, message in enumerate(messages)
            if message is not None and results[index] is None
        ]
        if candidates:
            await self._publish_or_persist(candidates, messages, payload.events, results)

        return PlayBatchResponse(results=[result for result in results if result is not None])

    async def record(self, user_id: uuid.UUID, payload: PlayRequest) -> PlayResponse:
        """Compatibility entry point for the legacy single-event endpoint."""
        batch = PlayBatchRequest(
            events=[
                PlayEventInput(
                    event_id=payload.event_id,
                    track_id=payload.track_id,
                    duration_listened=payload.duration_listened,
                    completed=payload.completed,
                    played_at=payload.played_at,
                )
            ]
        )
        result = (await self.record_batch(user_id, batch)).results[0]

        if result.status == "failed":
            raise PlayEventUnavailableError(result.error or "Play event could not be recorded")
        if result.status == "rejected":
            if result.error == "Track not found":
                raise PlayEventNotFoundError(result.error)
            raise ValueError(result.error or "Play event was rejected")

        messages = {
            "queued": "Play event queued for processing",
            "persisted": "Play event persisted",
            "duplicate": "Play event was already recorded",
        }
        return PlayResponse(
            event_id=result.event_id,
            track_id=result.track_id,
            recorded_at=payload.played_at,
            deduplicated=result.status == "duplicate",
            status=result.status,
            message=messages[result.status],
        )

    async def get_user_history(
        self,
        user_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> list[PlayEvent]:
        result = await self.session.execute(
            select(PlayEvent)
            .where(PlayEvent.user_id == user_id)
            .order_by(PlayEvent.played_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    # Backwards-compatible spelling used by an older route.
    get_user_play_history = get_user_history

    async def increment_counters(self, track_id: uuid.UUID, played_at: datetime | None = None) -> None:
        """Delegate counter changes without committing an independent transaction."""
        await PlayEventStore(self.session).increment_counters(
            track_id,
            played_at or datetime.now(timezone.utc),
        )

    async def maybe_trigger_recount(self, track_id: uuid.UUID, played_at: datetime) -> None:
        """Use the same best-effort post-commit hook as the Kafka handler."""
        await maybe_trigger_recount(self.redis, track_id, played_at)

    async def _existing_track_ids(self, track_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        try:
            result = await self.session.execute(select(Track.id).where(Track.id.in_(track_ids)))
            track_ids_found = set(result.scalars().all())
            # Authentication and catalog validation only read in this request.
            # Release their transaction/connection before waiting for Kafka;
            # fallback opens a fresh owned transaction for each event.
            await self.session.rollback()
        except Exception as exc:
            self.logger.error("play_event_track_validation_failed", exc_info=True)
            raise PlayEventValidationUnavailableError("Track validation is temporarily unavailable") from exc
        return track_ids_found

    async def publish_to_kafka(
        self,
        messages: list[PlayEventMessage],
    ) -> list[bool] | None:
        """Publish a validated batch and return ordered broker acknowledgements.

        ``None`` means the outcome is uncertain or unusable, so callers must
        synchronously persist every supplied message through the idempotent
        store.  A ``False`` value is a known non-acknowledgement for that one
        message and only that message needs the fallback.
        """
        if self.kafka_producer is None:
            return None

        records = [
            KafkaRecord(value=message.to_bytes(), key=str(message.track_id).encode())
            for message in messages
        ]
        try:
            acknowledgements = await self.kafka_producer.send_many(
                TOPIC_PLAY_EVENTS, records, max_concurrency=8
            )
        except Exception as exc:
            # An exception can leave an unknown subset accepted by Kafka.
            # Idempotent local persistence makes replaying every item safe.
            self.logger.warning(
                "play_event_batch_publish_failed", extra={"error": str(exc)}, exc_info=True
            )
            return None

        if (
            not isinstance(acknowledgements, list)
            or len(acknowledgements) != len(messages)
            or any(type(acknowledged) is not bool for acknowledged in acknowledgements)
        ):
            self.logger.error("play_event_batch_publish_invalid_result")
            return None
        return acknowledgements

    async def _publish_or_persist(
        self,
        candidates: list[int],
        messages: list[PlayEventMessage | None],
        events: list[PlayEventInput],
        results: list[PlayEventResult | None],
    ) -> None:
        queue_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - MAX_QUEUED_EVENT_AGE
        queued_indexes = [
            index for index in candidates
            if messages[index] is not None and messages[index].played_at >= queue_cutoff
        ]
        candidate_messages = [messages[index] for index in queued_indexes]
        acknowledgements = (
            await self.publish_to_kafka(candidate_messages) if candidate_messages else []
        )

        fallback_indexes = candidates
        if acknowledgements is not None:
            acknowledged_indexes = set()
            for index, acknowledged in zip(queued_indexes, acknowledgements, strict=True):
                if acknowledged:
                    results[index] = self._result(events[index], "queued")
                    acknowledged_indexes.add(index)
            fallback_indexes = [index for index in candidates if index not in acknowledged_indexes]

        for index in fallback_indexes:
            message = messages[index]
            assert message is not None
            try:
                inserted = await PlayEventStore(self.session).persist_once(message)
                status = "persisted" if inserted else "duplicate"
                results[index] = self._result(events[index], status)
                if inserted:
                    await self.maybe_trigger_recount(message.track_id, message.played_at)
            except PermanentPlayEventError as exc:
                results[index] = self._result(events[index], "rejected", str(exc))
            except Exception as exc:
                self.logger.error(
                    "play_event_fallback_persist_failed",
                    extra={"event_id": str(message.event_id), "error": str(exc)},
                    exc_info=True,
                )
                results[index] = self._result(
                    events[index], "failed", "Play event storage is temporarily unavailable"
                )

    @staticmethod
    def _result(
        event: PlayEventInput,
        status: str,
        error: str | None = None,
    ) -> PlayEventResult:
        return PlayEventResult(
            event_id=event.event_id,
            track_id=event.track_id,
            status=status,
            error=error,
        )
