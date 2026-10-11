"""Unit checks only: no real HTTP requests or database connections."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.schemas.play import PlayBatchRequest
from . import db
from .utils import TrackData, generate_play_batch_payload, generate_user_profile


def test_user_profiles_are_unique():
    users = [generate_user_profile() for _ in range(100)]
    assert len({user["email"] for user in users}) == 100
    assert len({user["username"] for user in users}) == 100


def test_batch_matches_api_schema_and_uses_catalog_tracks():
    tracks = (
        TrackData(uuid4(), 1),
        TrackData(uuid4(), 240),
        TrackData(uuid4(), 20_000),
    )
    payload = generate_play_batch_payload(tracks, 100)
    parsed = PlayBatchRequest.model_validate(payload)
    durations = {track.id: track.duration_sec for track in tracks}
    assert len(parsed.events) == 100
    assert len({event.event_id for event in parsed.events}) == 100
    for event in parsed.events:
        assert event.track_id in durations
        assert 1 <= event.duration_listened <= min(durations[event.track_id], 14_400)
        assert event.completed == (event.duration_listened == durations[event.track_id])
        assert abs((datetime.now(timezone.utc) - event.played_at).total_seconds()) < 5


@pytest.mark.parametrize("size", [0, 101, -1])
def test_invalid_batch_size(size):
    with pytest.raises(ValueError, match="Batch size"):
        generate_play_batch_payload((TrackData(uuid4(), 240),), size)


def test_empty_catalog():
    with pytest.raises(ValueError, match="No tracks"):
        generate_play_batch_payload(())


def test_load_tracks_only_reads_catalog_metadata():
    track_id = uuid4()
    session = MagicMock()
    session.execute.return_value.all.return_value = [SimpleNamespace(id=str(track_id), duration_sec=240)]
    assert db.load_tracks(session, limit=50) == (TrackData(track_id, 240),)
    statement, parameters = session.execute.call_args.args
    assert "SELECT id, duration_sec FROM track" in str(statement)
    assert parameters == {"limit": 50}


def test_load_tracks_rejects_empty_database():
    session = MagicMock()
    session.execute.return_value.all.return_value = []
    with pytest.raises(ValueError, match="no tracks"):
        db.load_tracks(session)


def test_invalid_track_limit_does_not_query_database():
    session = MagicMock()
    with pytest.raises(ValueError, match="Track limit"):
        db.load_tracks(session, 0)
    session.execute.assert_not_called()


def test_production_session_is_read_only_and_cleans_up_on_error(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(
        settings, "ASYNC_DB_URL", "postgresql+psycopg://user:password@localhost/catalog"
    )
    engine = MagicMock()
    create_engine = MagicMock(return_value=engine)
    session = MagicMock()
    session_factory = MagicMock()
    session_factory.return_value.__enter__.return_value = session
    monkeypatch.setattr(db, "create_engine", create_engine)
    monkeypatch.setattr(db, "Session", session_factory)
    with pytest.raises(RuntimeError, match="query error"):
        with db.production_db_session() as opened:
            assert opened is session
            assert str(session.execute.call_args.args[0]) == "SET TRANSACTION READ ONLY"
            raise RuntimeError("query error")
    assert create_engine.call_args.args[0] == settings.ASYNC_DB_URL
    session.rollback.assert_called_once()
    engine.dispose.assert_called_once()


@pytest.fixture
def locust_user(monkeypatch):
    from locust.env import Environment
    from .locustfile import TestUser

    environment = Environment(host="http://localhost:8000")
    environment.parsed_options = SimpleNamespace(play_batch_size=2, api_prefix="/api", creator_limit=50)
    environment.performance_tracks = (TrackData(uuid4(), 240),)
    environment.performance_creators = (uuid4(), uuid4())
    monkeypatch.setattr(TestUser, "host", environment.host)
    user = TestUser(environment)
    user.tracks = environment.performance_tracks
    user.creators = environment.performance_creators
    user.followed_creators = set()
    user.client = MagicMock()
    return user


def response_context(client_method, status=202, body=None):
    response = MagicMock(status_code=status)
    response.json.return_value = body
    client_method.return_value.__enter__.return_value = response
    return response


def test_signup_then_oauth_login(locust_user):
    response_context(locust_user.client.post, 201)
    locust_user.login = MagicMock()
    locust_user.on_start()
    assert locust_user.client.post.call_args.args[0] == "/api/signup"
    assert locust_user.client.post.call_args.kwargs["json"] == locust_user.payload
    locust_user.login.assert_called_once()
    assert locust_user.creators == locust_user.environment.performance_creators
    assert locust_user.followed_creators == set()


def test_login_uses_form_data_and_access_token(locust_user):
    locust_user.payload = generate_user_profile()
    response = response_context(
        locust_user.client.post, 200, {"access_token": "test-token"}
    )
    locust_user.login()
    assert locust_user.client.post.call_args.args[0] == "/api/auth/login/access-token"
    assert (
        locust_user.client.post.call_args.kwargs["data"]["username"]
        == locust_user.payload["email"]
    )
    assert locust_user.client.headers.__setitem__.call_args.args == (
        "Authorization",
        "Bearer test-token",
    )
    response.failure.assert_not_called()


@pytest.mark.parametrize(
    "status", ["queued", "persisted", "duplicate", "failed", "rejected"]
)
def test_batch_checks_per_event_results(locust_user, monkeypatch, status):
    from . import locustfile

    payload = generate_play_batch_payload(locust_user.tracks, 2)
    monkeypatch.setattr(
        locustfile, "generate_play_batch_payload", lambda *args: payload
    )
    results = [
        {"event_id": event["event_id"], "track_id": event["track_id"], "status": status}
        for event in payload["events"]
    ]
    response = response_context(locust_user.client.put, body={"results": results})
    locust_user.send_play_batch()
    assert locust_user.client.put.call_args.args[0] == "/api/auth/charts/playevent"
    assert locust_user.client.put.call_args.kwargs["json"] == payload
    if status in {"failed", "rejected"}:
        response.failure.assert_called_once()
    else:
        response.failure.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [{"results": []}, {}, {"results": None}, {"results": [{"status": "queued"}]}],
)
def test_invalid_batch_response_is_failure(locust_user, body):
    response = response_context(locust_user.client.put, body=body)
    locust_user.send_play_batch()
    response.failure.assert_called_once()


@pytest.mark.parametrize("status", [401, 403])
def test_expired_token_reauthenticates(locust_user, status):
    response = response_context(locust_user.client.put, status)
    locust_user.login = MagicMock()
    locust_user.send_play_batch()
    response.failure.assert_called_once()
    locust_user.login.assert_called_once()


def test_catalog_is_loaded_once_before_users_start(monkeypatch):
    from . import locustfile

    tracks = (TrackData(uuid4(), 240),)
    session_context = MagicMock()
    loader = MagicMock(return_value=tracks)
    creators = (uuid4(),)
    creator_loader = MagicMock(return_value=creators)
    monkeypatch.setattr(locustfile, "production_db_session", session_context)
    monkeypatch.setattr(locustfile, "load_tracks", loader)
    monkeypatch.setattr(locustfile, "load_creators", creator_loader)
    environment = SimpleNamespace(
        runner=MagicMock(), parsed_options=SimpleNamespace(track_limit=50, creator_limit=30)
    )
    locustfile.prepare_tracks(environment)
    session_context.assert_called_once()
    loader.assert_called_once_with(
        session_context.return_value.__enter__.return_value, 50
    )
    assert environment.performance_tracks == tracks
    creator_loader.assert_called_once_with(
        session_context.return_value.__enter__.return_value, 30
    )
    assert environment.performance_creators == creators


def test_catalog_error_stops_run_with_failure_exit_code(monkeypatch):
    from . import locustfile

    monkeypatch.setattr(
        locustfile,
        "production_db_session",
        MagicMock(side_effect=RuntimeError("offline")),
    )
    environment = SimpleNamespace(runner=MagicMock())
    locustfile.prepare_tracks(environment)
    assert environment.performance_tracks == ()
    assert environment.performance_creators == ()
    assert environment.process_exit_code == 1
    environment.runner.quit.assert_called_once()


def test_load_creators_only_reads_ids():
    identifier = uuid4()
    session = MagicMock()
    session.execute.return_value.all.return_value = [SimpleNamespace(id=str(identifier))]
    assert db.load_creators(session, 30) == (identifier,)
    statement, parameters = session.execute.call_args.args
    assert str(statement) == "SELECT id FROM creatorprofile ORDER BY id LIMIT :limit"
    assert parameters == {"limit": 30}


def test_empty_creator_catalog_is_allowed():
    session = MagicMock()
    session.execute.return_value.all.return_value = []
    assert db.load_creators(session) == ()


def test_invalid_creator_limit_does_not_query_database():
    session = MagicMock()
    with pytest.raises(ValueError, match="Creator limit"):
        db.load_creators(session, 0)
    session.execute.assert_not_called()


@pytest.mark.parametrize("status", [200, 409])
def test_follow_adds_creator_to_user_state(locust_user, status):
    identifier = locust_user.creators[0]
    locust_user.followed_creators.add(locust_user.creators[1])
    response = response_context(locust_user.client.post, status)
    locust_user.follow_creator()
    assert locust_user.client.post.call_args.args == (f"/api/auth/me/creators/{identifier}/follow",)
    assert locust_user.client.post.call_args.kwargs["name"] == "/api/auth/me/creators/[creator_id]/follow"
    assert identifier in locust_user.followed_creators
    response.success.assert_called_once()
    response.failure.assert_not_called()


@pytest.mark.parametrize("status", [200, 404])
def test_unfollow_removes_only_a_followed_creator(locust_user, status):
    identifier = locust_user.creators[0]
    locust_user.followed_creators.add(identifier)
    response = response_context(locust_user.client.delete, status)
    locust_user.unfollow_creator()
    assert locust_user.client.delete.call_args.args == (f"/api/auth/me/creators/{identifier}/follow",)
    assert locust_user.client.delete.call_args.kwargs["name"] == "/api/auth/me/creators/[creator_id]/follow"
    assert locust_user.followed_creators == set()
    response.success.assert_called_once()
    response.failure.assert_not_called()


def test_empty_creator_catalog_skips_follow_tasks(locust_user):
    locust_user.creators = ()
    locust_user.follow_creator()
    locust_user.unfollow_creator()
    locust_user.client.post.assert_not_called()
    locust_user.client.delete.assert_not_called()


def test_follow_skips_already_followed_creators(locust_user):
    locust_user.followed_creators.update(locust_user.creators)
    locust_user.follow_creator()
    locust_user.client.post.assert_not_called()


@pytest.mark.parametrize("follow", [True, False])
@pytest.mark.parametrize("status", [401, 403, 500])
def test_follow_error_keeps_state_and_reauthenticates_only_when_needed(locust_user, follow, status):
    identifier = locust_user.creators[0]
    if not follow:
        locust_user.followed_creators.add(identifier)
    before = locust_user.followed_creators.copy()
    method = locust_user.client.post if follow else locust_user.client.delete
    response = response_context(method, status)
    locust_user.login = MagicMock()
    locust_user._change_follow(identifier, follow=follow)
    assert locust_user.followed_creators == before
    response.failure.assert_called_once()
    if status in (401, 403):
        locust_user.login.assert_called_once()
    else:
        locust_user.login.assert_not_called()


def test_follow_state_is_independent_for_each_user(locust_user):
    from .locustfile import TestUser

    another = TestUser(locust_user.environment)
    another.client = MagicMock()
    another.login = MagicMock()
    response_context(another.client.post, 201)
    another.on_start()
    locust_user.followed_creators.add(locust_user.creators[0])
    assert another.followed_creators == set()


def test_failed_creator_catalog_load_does_not_leave_partial_catalogs(monkeypatch):
    from . import locustfile

    monkeypatch.setattr(locustfile, "production_db_session", MagicMock())
    monkeypatch.setattr(locustfile, "load_tracks", MagicMock(return_value=(TrackData(uuid4(), 120),)))
    monkeypatch.setattr(locustfile, "load_creators", MagicMock(side_effect=RuntimeError("offline")))
    environment = SimpleNamespace(runner=MagicMock(), parsed_options=SimpleNamespace(track_limit=50, creator_limit=30))
    locustfile.prepare_tracks(environment)
    assert environment.performance_tracks == ()
    assert environment.performance_creators == ()
    assert environment.process_exit_code == 1
    environment.runner.quit.assert_called_once()


def test_follow_missing_creator_is_counted_as_failure(locust_user):
    response = response_context(locust_user.client.post, 404)
    locust_user._change_follow(locust_user.creators[0], follow=True)
    response.failure.assert_called_once()
    assert locust_user.followed_creators == set()
