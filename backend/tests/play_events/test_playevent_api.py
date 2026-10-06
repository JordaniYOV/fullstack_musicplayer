from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
from inspect import signature

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps
from app.api.routes.auth.charts import router
from app.core.services.play_event import PlayEventValidationUnavailableError
from app.core.services.user_activity import ActivityJournalUnavailableError
from app.schemas.play import PlayBatchResponse, PlayEventResult


def test_play_service_dependency_does_not_require_redis():
    assert "redis" not in signature(deps.get_play_event_service).parameters


def payload(**event):
    return {"events": [{
        "event_id": str(event.get("event_id", uuid4())),
        "track_id": str(event.get("track_id", uuid4())),
        "played_at": event.get("played_at", datetime.now(timezone.utc).isoformat()),
        "duration_listened": 9,
        "completed": False,
    }]}


def client_for(service):
    app = FastAPI()
    app.include_router(router, prefix="/auth")
    app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(id=uuid4())
    app.dependency_overrides[deps.get_play_event_service] = lambda: service
    return TestClient(app)


def test_put_playevent_is_authenticated_by_default():
    app = FastAPI()
    app.include_router(router, prefix="/auth")
    with TestClient(app) as client:
        response = client.put("/auth/charts/playevent", json=payload())
    assert response.status_code == 401


def test_put_playevent_returns_202_and_service_result_in_order():
    event_id, track_id = uuid4(), uuid4()
    service = SimpleNamespace(record_batch=AsyncMock(return_value=PlayBatchResponse(results=[
        PlayEventResult(event_id=event_id, track_id=track_id, status="queued"),
    ])))
    with client_for(service) as client:
        response = client.put("/auth/charts/playevent", json=payload(event_id=event_id, track_id=track_id))

    assert response.status_code == 202
    assert response.json()["results"] == [{
        "event_id": str(event_id), "track_id": str(track_id),
        "status": "queued", "error": None,
    }]
    service.record_batch.assert_awaited_once()


def test_put_playevent_rejects_extra_user_id_before_service_call():
    service = SimpleNamespace(record_batch=AsyncMock())
    request = payload()
    request["events"][0]["user_id"] = str(uuid4())
    with client_for(service) as client:
        response = client.put("/auth/charts/playevent", json=request)
    assert response.status_code == 422
    service.record_batch.assert_not_awaited()


def test_put_playevent_returns_503_when_catalog_validation_is_unavailable():
    service = SimpleNamespace(
        record_batch=AsyncMock(side_effect=PlayEventValidationUnavailableError("database unavailable"))
    )
    with client_for(service) as client:
        response = client.put("/auth/charts/playevent", json=payload())
    assert response.status_code == 503


def test_put_playevent_returns_503_when_submission_journal_is_unavailable():
    service = SimpleNamespace(record_batch=AsyncMock(
        side_effect=ActivityJournalUnavailableError("Activity journal is temporarily unavailable"),
    ))
    with client_for(service) as client:
        response = client.put("/auth/charts/playevent", json=payload())
    assert response.status_code == 503
    assert response.json()["detail"] == "Activity journal is temporarily unavailable"
