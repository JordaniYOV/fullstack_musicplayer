from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.kafka.consumer import KafkaConsumerService
from app.core.kafka.topics import TOPIC_PLAY_EVENTS


def record(offset=7):
    return SimpleNamespace(
        topic=TOPIC_PLAY_EVENTS, partition=2, offset=offset, key=b"key",
        value=b"{}", timestamp=0, headers=[],
    )


async def test_transient_handler_retries_same_record_before_committing(monkeypatch):
    consumer = KafkaConsumerService(bootstrap_servers="unused")
    consumer._consumer = AsyncMock()
    handler = AsyncMock(side_effect=[RuntimeError("db is down"), None])
    consumer.register_handler(TOPIC_PLAY_EVENTS, handler)
    monkeypatch.setattr("app.core.kafka.consumer.asyncio.sleep", AsyncMock())

    await consumer._dispatch(record())

    assert handler.await_count == 2
    consumer._consumer.commit.assert_awaited_once()


async def test_cancellation_is_never_converted_to_a_commit():
    consumer = KafkaConsumerService(bootstrap_servers="unused")
    consumer._consumer = AsyncMock()
    consumer.register_handler(TOPIC_PLAY_EVENTS, AsyncMock(side_effect=asyncio.CancelledError()))

    with pytest.raises(asyncio.CancelledError):
        await consumer._dispatch(record())
    consumer._consumer.commit.assert_not_awaited()


async def test_permanent_failure_withholds_offset_when_dlq_retry_is_cancelled(monkeypatch):
    from app.core.services.play_event_store import PermanentPlayEventError

    consumer = KafkaConsumerService(bootstrap_servers="unused")
    consumer._consumer = AsyncMock()
    consumer.register_handler(TOPIC_PLAY_EVENTS, AsyncMock(side_effect=PermanentPlayEventError("bad")))
    consumer._forward_to_dlq = AsyncMock(return_value=False)
    monkeypatch.setattr(
        "app.core.kafka.consumer.asyncio.sleep", AsyncMock(side_effect=asyncio.CancelledError())
    )

    with pytest.raises(asyncio.CancelledError):
        await consumer._dispatch(record())
    consumer._consumer.commit.assert_not_awaited()

async def test_permanent_failure_commits_after_confirmed_dlq(monkeypatch):
    from app.core.services.play_event_store import PermanentPlayEventError

    consumer = KafkaConsumerService(bootstrap_servers="unused")
    consumer._consumer = AsyncMock()
    consumer.register_handler(TOPIC_PLAY_EVENTS, AsyncMock(side_effect=PermanentPlayEventError("bad")))
    consumer._forward_to_dlq = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr("app.core.kafka.consumer.asyncio.sleep", AsyncMock())

    await consumer._dispatch(record())
    consumer._consumer.commit.assert_awaited_once()
