from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.core.kafka.schemas import PlayEventMessage, validate_play_event_timestamp
from app.core.services.play_event import PlayEventService
from app.core.services.user_activity import ActivityJournalUnavailableError
from app.models.activity import UserActivityType
from app.schemas.play import PlayBatchRequest, PlayEventInput, PlayRequest


def event(*, event_id=None, track_id=None, played_at=None):
    return PlayEventInput(
        event_id=event_id or uuid4(),
        track_id=track_id or uuid4(),
        played_at=played_at or datetime.now(timezone.utc),
        duration_listened=12,
        completed=False,
    )


def service(*, producer_results, valid_tracks):
    session = AsyncMock()
    session.add = MagicMock()
    producer = MagicMock()
    producer.send_many = AsyncMock(return_value=producer_results)
    svc = PlayEventService(session=session, kafka_producer=producer)
    # The batch API deliberately does one set-based lookup; keeping this
    # boundary mocked makes the contract test independent of a real database.
    svc._existing_track_ids = AsyncMock(return_value=set(valid_tracks))
    return svc, producer


async def test_batch_acknowledged_records_never_use_fallback_store(monkeypatch):
    accepted = event()
    svc, producer = service(producer_results=[True], valid_tracks=[accepted.track_id])
    persist = AsyncMock()
    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once", persist)

    response = await svc.record_batch(uuid4(), PlayBatchRequest(events=[accepted]))

    assert [result.status for result in response.results] == ["queued"]
    persist.assert_not_awaited()
    producer.send_many.assert_awaited_once()
    record = producer.send_many.await_args.args[1][0]
    decoded = PlayEventMessage.from_bytes(record.value)
    assert decoded.event_id == accepted.event_id
    assert decoded.track_id == accepted.track_id


async def test_batch_falls_back_per_failed_record_and_preserves_event_id(monkeypatch):
    queued, fallback = event(), event()
    svc, _ = service(
        producer_results=[True, False], valid_tracks=[queued.track_id, fallback.track_id]
    )
    persist = AsyncMock(return_value=True)
    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once", persist)

    response = await svc.record_batch(uuid4(), PlayBatchRequest(events=[queued, fallback]))

    assert [item.status for item in response.results] == ["queued", "persisted"]
    persisted = persist.await_args.args[0]
    assert persisted.event_id == fallback.event_id
    assert persisted.track_id == fallback.track_id


async def test_partial_fallback_errors_are_reported_without_losing_other_events(monkeypatch):
    first, second = event(), event()
    svc, _ = service(producer_results=[False, False], valid_tracks=[first.track_id, second.track_id])
    persist = AsyncMock(side_effect=[True, RuntimeError("database unavailable")])
    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once", persist)

    response = await svc.record_batch(uuid4(), PlayBatchRequest(events=[first, second]))

    assert [item.status for item in response.results] == ["persisted", "failed"]
    assert response.results[1].error == "Play event storage is temporarily unavailable"


async def test_unknown_tracks_are_rejected_and_never_published(monkeypatch):
    known, unknown = event(), event()
    svc, producer = service(producer_results=[True], valid_tracks=[known.track_id])
    persist = AsyncMock()
    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once", persist)

    response = await svc.record_batch(uuid4(), PlayBatchRequest(events=[known, unknown]))

    assert [item.status for item in response.results] == ["queued", "rejected"]
    assert response.results[1].error == "Track not found"
    records = producer.send_many.await_args.args[1]
    assert len(records) == 1
    persist.assert_not_awaited()


def test_batch_schema_rejects_duplicate_ids_and_bad_clock_values():
    repeated_id = uuid4()
    with pytest.raises(ValueError):
        PlayBatchRequest(events=[event(event_id=repeated_id), event(event_id=repeated_id)])
    with pytest.raises(ValueError):
        event(played_at=datetime.now())
    # Replay-window validation occurs at durable persistence time as well as
    # (where applicable) ingress: a Kafka-delayed record must not bypass it.
    with pytest.raises(ValueError):
        validate_play_event_timestamp(datetime.now(timezone.utc) - timedelta(days=31))
    with pytest.raises(ValueError):
        validate_play_event_timestamp(datetime.now(timezone.utc) + timedelta(minutes=6))


async def test_submission_counts_all_inputs_and_commits_before_validation(monkeypatch):
    queued, duplicate, failed, unknown = event(), event(), event(), event()
    svc, producer = service(producer_results=[True, False, False],
                            valid_tracks=[queued.track_id, duplicate.track_id, failed.track_id])

    async def validate(track_ids):
        svc.session.commit.assert_awaited_once()
        return {queued.track_id, duplicate.track_id, failed.track_id}

    svc._existing_track_ids.side_effect = validate
    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once",
                        AsyncMock(side_effect=[False, RuntimeError("failed")]))
    user_id = uuid4()
    response = await svc.record_batch(user_id, PlayBatchRequest(events=[queued, duplicate, failed, unknown]))
    assert [r.status for r in response.results] == ["queued", "duplicate", "failed", "rejected"]
    svc.session.add.assert_called_once()
    row = svc.session.add.call_args.args[0]
    assert (row.user_id, row.event_type, row.records_count, row.entity_id) == (
        user_id, UserActivityType.PLAY_BATCH_SUBMITTED, 4, None,
    )
    assert row.occurred_at.utcoffset() == timedelta(0)


async def test_all_rejected_submission_is_still_recorded():
    svc, producer = service(producer_results=[], valid_tracks=[])
    response = await svc.record_batch(uuid4(), PlayBatchRequest(events=[event()]))
    assert response.results[0].status == "rejected"
    svc.session.commit.assert_awaited_once()
    producer.send_many.assert_not_awaited()


async def test_journal_failure_blocks_validation_and_dispatch(monkeypatch):
    accepted = event()
    svc, producer = service(producer_results=[True], valid_tracks=[accepted.track_id])
    svc.session.commit.side_effect = RuntimeError("storage unavailable")
    persist = AsyncMock()
    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once", persist)
    with pytest.raises(ActivityJournalUnavailableError):
        await svc.record_batch(uuid4(), PlayBatchRequest(events=[accepted]))
    svc.session.rollback.assert_awaited_once()
    svc._existing_track_ids.assert_not_awaited()
    producer.send_many.assert_not_awaited()
    persist.assert_not_awaited()


async def test_repeated_submission_has_new_journal_id(monkeypatch):
    accepted = event()
    svc, _ = service(producer_results=[False], valid_tracks=[accepted.track_id])
    persist = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr("app.core.services.play_event.PlayEventStore.persist_once", persist)
    user_id, payload = uuid4(), PlayBatchRequest(events=[accepted])
    first = await svc.record_batch(user_id, payload)
    second = await svc.record_batch(user_id, payload)
    assert [first.results[0].status, second.results[0].status] == ["persisted", "duplicate"]
    rows = [call.args[0] for call in svc.session.add.call_args_list]
    assert len(rows) == 2 and rows[0].id != rows[1].id
    assert [row.records_count for row in rows] == [1, 1]
    assert all(call.args[0].event_id == accepted.event_id for call in persist.await_args_list)


async def test_legacy_single_play_does_not_create_batch_activity():
    accepted = event()
    svc, _ = service(producer_results=[True], valid_tracks=[accepted.track_id])
    await svc.record(uuid4(), PlayRequest(**accepted.model_dump()))
    svc.session.add.assert_not_called()
    svc.session.commit.assert_not_awaited()
