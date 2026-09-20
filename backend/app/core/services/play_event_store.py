"""Durable, idempotent persistence for play events."""

from datetime import datetime, timezone
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.kafka.schemas import (
    PlayEventMessage,
    normalize_utc_naive,
    validate_play_event_timestamp,
)
from app.models.tracks import PlayEvent, Track


class PermanentPlayEventError(ValueError):
    """A poison play event that will not succeed when retried unchanged."""


class PlayEventStore:
    """Persist one event and its counters in a single transaction.

    The event primary key is the idempotency key. Counter increments only run
    when the insert wins, so a producer timeout followed by a synchronous
    fallback and a later Kafka delivery cannot double-count the play.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def persist_once(self, event: PlayEventMessage) -> bool:
        """Persist ``event`` exactly once within this database.

        Returns ``True`` when a new row and counters were committed, or
        ``False`` for an identical duplicate. Reusing an event ID for a
        different payload, a missing track, and timestamps outside the replay
        window are permanent errors. Infrastructure/database failures remain
        transient and propagate after rollback.
        """
        try:
            if not self.session.in_transaction():
                await self.session.begin()

            try:
                played_at = validate_play_event_timestamp(event.played_at)
            except ValueError as exc:
                raise PermanentPlayEventError(str(exc)) from exc

            if not 0 <= event.duration_listened <= 14_400:
                raise PermanentPlayEventError(
                    "duration_listened must be between 0 and 14400 seconds"
                )

            statement = (
                insert(PlayEvent)
                .values(
                    id=event.event_id,
                    track_id=event.track_id,
                    user_id=event.user_id,
                    duration_listened=event.duration_listened,
                    completed=event.completed,
                    played_at=played_at,
                )
                .on_conflict_do_nothing(index_elements=[PlayEvent.id])
                .returning(PlayEvent.id)
            )
            result = await self.session.execute(statement)
            inserted_id = result.scalar_one_or_none()

            if inserted_id is None:
                existing_result = await self.session.execute(
                    select(PlayEvent).where(PlayEvent.id == event.event_id)
                )
                existing = existing_result.scalar_one_or_none()
                if existing is None:
                    raise RuntimeError(
                        "play event conflict was reported but the row is unavailable"
                    )
                if not self._same_payload(existing, event, played_at):
                    raise PermanentPlayEventError(
                        f"event_id {event.event_id} is already used by another payload"
                    )

                await self.session.commit()
                return False

            await self.increment_counters(event.track_id, played_at)
            await self.session.commit()
            return True
        except BaseException:
            # Includes cancellation: never leave this owned transaction open.
            await self.session.rollback()
            raise

    async def increment_counters(
        self,
        track_id: uuid.UUID,
        played_at: datetime,
    ) -> None:
        """Increment applicable counters without committing the transaction."""
        played_at = normalize_utc_naive(played_at)
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        values = {"all_time_plays": func.coalesce(Track.all_time_plays, 0) + 1}
        if played_at.date() == now.date():
            values["daily_plays"] = func.coalesce(Track.daily_plays, 0) + 1
        if played_at.isocalendar()[:2] == now.isocalendar()[:2]:
            values["weekly_plays"] = func.coalesce(Track.weekly_plays, 0) + 1
        if (played_at.year, played_at.month) == (now.year, now.month):
            values["monthly_plays"] = func.coalesce(Track.monthly_plays, 0) + 1

        result = await self.session.execute(
            update(Track).where(Track.id == track_id).values(**values)
        )
        if result.rowcount == 0:
            raise PermanentPlayEventError(f"Track {track_id} not found")

    @staticmethod
    def _same_payload(
        existing: PlayEvent,
        event: PlayEventMessage,
        played_at: datetime,
    ) -> bool:
        return (
            existing.track_id == event.track_id
            and existing.user_id == event.user_id
            and existing.duration_listened == event.duration_listened
            and bool(existing.completed) is event.completed
            and normalize_utc_naive(existing.played_at) == played_at
        )
