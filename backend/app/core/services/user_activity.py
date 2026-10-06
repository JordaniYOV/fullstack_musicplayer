"""Append user actions with transaction ownership explicit at the call site."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.activity import UserActivityEvent, UserActivityType


class ActivityJournalUnavailableError(RuntimeError):
    """A submission could not be recorded before play-event dispatch."""


class UserActivityService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(
        self,
        user_id: UUID,
        event_type: UserActivityType,
        *,
        entity_id: UUID | None = None,
        records_count: int | None = None,
    ) -> UserActivityEvent:
        """Stage a row; the caller commits it with the corresponding action."""
        if event_type == UserActivityType.PLAY_BATCH_SUBMITTED:
            if entity_id is not None or records_count is None or records_count <= 0:
                raise ValueError("Batch activity requires a positive records_count and no entity")
        elif entity_id is None or records_count is not None:
            raise ValueError("Library activity requires an entity and no records_count")
        event = UserActivityEvent(
            user_id=user_id, event_type=event_type,
            entity_id=entity_id, records_count=records_count,
        )
        self.session.add(event)
        return event

    async def record_batch_submission(self, user_id: UUID, records_count: int) -> None:
        """Persist receipt before validation rollbacks or Kafka/fallback side effects.

        Each request is a new submission, even when all its event_ids are repeats.
        This count does not claim successful persistence of individual plays.
        """
        self.add(user_id, UserActivityType.PLAY_BATCH_SUBMITTED, records_count=records_count)
        try:
            await self.session.commit()
        except Exception as exc:
            await self.session.rollback()
            raise ActivityJournalUnavailableError("Activity journal is temporarily unavailable") from exc
