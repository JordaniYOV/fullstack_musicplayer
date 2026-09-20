from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.core.kafka.producer import KafkaProducerService, KafkaRecord


async def test_send_many_bounds_inflight_work_and_keeps_input_order(monkeypatch):
    producer = KafkaProducerService(bootstrap_servers="unused")
    active = 0
    peak = 0

    async def send(_topic, value, key=None, headers=None):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return value != b"no"

    monkeypatch.setattr(producer, "send", send)
    records = [KafkaRecord(value=value, key=b"key") for value in (b"yes", b"no", b"yes", b"no", b"yes")]

    assert await producer.send_many("play-events", records, max_concurrency=2) == [True, False, True, False, True]
    assert peak <= 2


async def test_send_many_returns_false_for_a_single_send_timeout(monkeypatch):
    producer = KafkaProducerService(bootstrap_servers="unused")

    async def send(_topic, value, key=None, headers=None):
        if value == b"slow":
            await asyncio.sleep(10)
        return True

    monkeypatch.setattr(producer, "send", send)
    # Production supplies a finite deadline.  Patch it short so this remains
    # a fast regression test regardless of the configured value.
    monkeypatch.setattr("app.core.kafka.producer.SEND_RECORD_DEADLINE_SECONDS", 0.001)

    assert await producer.send_many("play-events", [KafkaRecord(b"slow"), KafkaRecord(b"fast")]) == [False, True]


async def test_send_many_propagates_cancellation(monkeypatch):
    producer = KafkaProducerService(bootstrap_servers="unused")
    started = asyncio.Event()
    released = asyncio.Event()

    async def send(*_args, **_kwargs):
        started.set()
        await released.wait()
        return True

    monkeypatch.setattr(producer, "send", send)
    running = asyncio.create_task(producer.send_many("play-events", [KafkaRecord(b"a"), KafkaRecord(b"b")]))
    await started.wait()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
