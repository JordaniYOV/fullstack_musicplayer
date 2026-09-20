from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.core.kafka.schemas import PlayEventMessage
from app.core.services.play_event_store import PermanentPlayEventError, PlayEventStore


def message(**changes):
    values = {
        "event_id": uuid4(), "track_id": uuid4(), "user_id": uuid4(),
        "duration_listened": 23, "completed": False,
        "played_at": datetime.now(timezone.utc),
    }
    values.update(changes)
    return PlayEventMessage(**values)


async def test_insert_and_counter_failure_roll_back_as_one_transaction():
    session = AsyncMock()
    inserted = MagicMock()
    inserted.scalar_one_or_none.return_value = uuid4()
    no_track = MagicMock(rowcount=0)
    session.execute = AsyncMock(side_effect=[inserted, no_track])
    store = PlayEventStore(session)

    with pytest.raises(PermanentPlayEventError, match="not found"):
        await store.persist_once(message())

    session.commit.assert_not_awaited()
    session.rollback.assert_awaited_once()


async def test_identical_replayed_id_is_duplicate_and_never_increments():
    event = message()
    session = AsyncMock()
    not_inserted = MagicMock()
    not_inserted.scalar_one_or_none.return_value = None
    existing = SimpleNamespace(
        id=event.event_id, track_id=event.track_id, user_id=event.user_id,
        duration_listened=event.duration_listened, completed=event.completed,
        played_at=event.played_at.replace(tzinfo=None),
    )
    query = MagicMock()
    query.scalar_one_or_none.return_value = existing
    session.execute = AsyncMock(side_effect=[not_inserted, query])
    store = PlayEventStore(session)

    assert await store.persist_once(event) is False
    session.commit.assert_awaited_once()
    assert session.execute.await_count == 2


async def test_reusing_id_for_different_payload_rolls_back_and_is_permanent():
    event = message()
    session = AsyncMock()
    not_inserted = MagicMock()
    not_inserted.scalar_one_or_none.return_value = None
    existing = SimpleNamespace(
        id=event.event_id, track_id=uuid4(), user_id=event.user_id,
        duration_listened=event.duration_listened, completed=event.completed,
        played_at=event.played_at.replace(tzinfo=None),
    )
    query = MagicMock()
    query.scalar_one_or_none.return_value = existing
    session.execute = AsyncMock(side_effect=[not_inserted, query])

    with pytest.raises(PermanentPlayEventError, match="already used"):
        await PlayEventStore(session).persist_once(event)
    session.commit.assert_not_awaited()
    session.rollback.assert_awaited_once()
