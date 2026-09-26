"""Play-event handling finishes after durable persistence, without Redis hooks."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.core.kafka import handlers
from app.core.kafka.schemas import PlayEventMessage


@pytest.mark.parametrize("inserted", [True, False])
async def test_handler_persists_without_connecting_to_redis(monkeypatch, inserted):
    event = PlayEventMessage(
        event_id=uuid4(),
        track_id=uuid4(),
        user_id=uuid4(),
        duration_listened=30,
        completed=False,
        played_at=datetime.now(timezone.utc),
    )
    session = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session
    persist = AsyncMock(return_value=inserted)
    redis = AsyncMock(
        side_effect=AssertionError("Redis is not part of play persistence")
    )
    monkeypatch.setattr(handlers, "_async_session_factory", factory)
    monkeypatch.setattr(handlers.PlayEventStore, "persist_once", persist)
    monkeypatch.setattr("app.core.redis.redis.get_async_redis", redis)

    await handlers.handle_play_event(
        SimpleNamespace(
            value=event.to_bytes(),
            topic="play-events",
            partition=0,
            offset=1,
        )
    )

    persist.assert_awaited_once()
    assert persist.await_args.args[0].event_id == event.event_id
    redis.assert_not_awaited()
