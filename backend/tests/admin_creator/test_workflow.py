from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.api.deps import get_current_user, get_db
from app.api.routes.admin.creator import router
from app.api.routes.creator.profile import router as creator_router
from app.core.kafka.schemas import AdminNotificationMessage, CreatorProfileRequestMessage
from app.core.kafka.topics import TOPIC_ADMIN_NOTIFICATIONS, TOPIC_CREATOR_PROFILE_REQUESTS
from app.core.services.creator_request import creator_request_service
from app.models.users import AdminProfile, CreatorProfile, CreatorProfileRequest, User, UserRole
from app.schemas.creator import CreatorProfileRegister, CreatorProfileRequestStatus as Status


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: SQLModel.metadata.create_all(
            conn, tables=[User.__table__, AdminProfile.__table__, CreatorProfile.__table__, CreatorProfileRequest.__table__],
        ))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest_asyncio.fixture
async def web(db):
    app = FastAPI()
    app.include_router(router, prefix='/admin')
    app.include_router(creator_router, prefix='/creator')
    app.state.kafka_producer = SimpleNamespace(send=AsyncMock(return_value=True))
    actor = SimpleNamespace(id=uuid4(), role=UserRole.ADMIN, admin_profile=object(), creator_profile=None)

    async def session_dep():
        async with db() as session:
            yield session
            await session.rollback()

    async def current_user():
        return actor

    app.dependency_overrides[get_db] = session_dep
    app.dependency_overrides[get_current_user] = current_user
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        yield app, client, actor


async def seed(db, **changes):
    values = dict(name='Artist', email='artist@example.com', hashed_password='already-hashed-password-' * 3,
                  type='artist', status=Status.PENDING, created_at=datetime(2026, 10, 1))
    values.update(changes)
    request = CreatorProfileRequest(**values)
    async with db() as session:
        session.add(request)
        await session.commit()
    return request


async def test_list_filters_paginates_and_never_exposes_credentials(db, web):
    _, client, _ = web
    first = await seed(db, id=UUID(int=1))
    second = await seed(db, id=UUID(int=2))
    rejected = await seed(db, status=Status.REJECTED, rejection_reason='Incomplete')
    response = await client.get('/admin/creators/requests')
    assert response.status_code == 200
    assert [row['id'] for row in response.json()] == [str(first.id), str(second.id)]
    assert all('hashed_password' not in row and 'password' not in row for row in response.json())
    assert (await client.get('/admin/creators/requests?limit=1&offset=1')).json()[0]['id'] == str(second.id)
    history = await client.get('/admin/creators/requests?status=rejected')
    assert [row['id'] for row in history.json()] == [str(rejected.id)]
    details = await client.get(f'/admin/creators/requests/{first.id}')
    assert details.status_code == 200
    assert 'hashed_password' not in details.json()


@pytest.mark.parametrize('query', ['limit=0', 'limit=101', 'offset=-1', 'status=unknown'])
async def test_list_validates_query(web, query):
    _, client, _ = web
    assert (await client.get(f'/admin/creators/requests?{query}')).status_code == 422


@pytest.mark.parametrize('role,profile', [(UserRole.USER, None), (UserRole.CREATOR, None), (UserRole.ADMIN, None)])
async def test_every_admin_action_requires_admin_profile(web, role, profile):
    _, client, actor = web
    actor.role, actor.admin_profile = role, profile
    identifier = uuid4()
    for method, path in [('GET', '/requests'), ('GET', f'/requests/{identifier}'),
                         ('POST', f'/approve/{identifier}'), ('POST', f'/reject/{identifier}?rejection_reason=no')]:
        assert (await client.request(method, '/admin/creators' + path)).status_code == 403


async def test_unauthenticated_list_is_denied(web):
    app, client, _ = web
    del app.dependency_overrides[get_current_user]
    assert (await client.get('/admin/creators/requests')).status_code == 401


async def test_rejection_commits_auditable_decision_and_cannot_be_repeated(db, web):
    _, client, actor = web
    request = await seed(db)
    response = await client.post(f'/admin/creators/reject/{request.id}', params={'rejection_reason': '  Incomplete bio  '})
    assert response.status_code == 200
    assert response.json()['rejection_reason'] == 'Incomplete bio'
    async with db() as session:
        stored = await session.get(CreatorProfileRequest, request.id)
        assert stored.status == Status.REJECTED
        assert stored.processed_by == actor.id and stored.processed_at is not None
    assert (await client.post(f'/admin/creators/reject/{request.id}?rejection_reason=other')).status_code == 409
    assert (await client.post(f'/admin/creators/approve/{request.id}')).status_code == 409


@pytest.mark.parametrize('reason', ['', '   ', 'x' * 2001])
async def test_invalid_rejection_does_not_change_status(db, web, reason):
    _, client, _ = web
    request = await seed(db)
    assert (await client.post(f'/admin/creators/reject/{request.id}', params={'rejection_reason': reason})).status_code == 422
    async with db() as session:
        assert (await session.get(CreatorProfileRequest, request.id)).status == Status.PENDING


async def test_approval_creates_account_without_rehashing_and_commits_once(db, web):
    _, client, actor = web
    request = await seed(db)
    response = await client.post(f'/admin/creators/approve/{request.id}')
    assert response.status_code == 200
    assert 'hashed_password' not in response.json()
    async with db() as session:
        stored = await session.get(CreatorProfileRequest, request.id)
        user = (await session.execute(select(User).where(User.email == request.email))).scalar_one()
        creator = (await session.execute(select(CreatorProfile))).scalar_one()
        assert stored.status == Status.APPROVED and stored.processed_by == actor.id
        assert user.hashed_password == request.hashed_password == creator.hashed_password
        assert user.role == UserRole.CREATOR and user.is_active
        assert creator.user_id == user.id
    assert (await client.post(f'/admin/creators/approve/{request.id}')).status_code == 409
    assert (await client.post(f'/admin/creators/reject/{request.id}?rejection_reason=no')).status_code == 409


async def test_approval_upgrades_existing_user_without_changing_login_password(db, web):
    _, client, _ = web
    request = await seed(db)
    async with db() as session:
        user = User(email=request.email, hashed_password='original-login-hash', role=UserRole.USER, is_active=True)
        session.add(user)
        await session.commit()
        identifier = user.id
    response = await client.post(f'/admin/creators/approve/{request.id}')
    assert response.status_code == 200
    async with db() as session:
        user = await session.get(User, identifier)
        assert user.role == UserRole.CREATOR and user.hashed_password == 'original-login-hash'


@pytest.mark.parametrize('action', ['requests', 'approve', 'reject'])
async def test_missing_and_malformed_identifiers(web, action):
    _, client, _ = web
    method = 'GET' if action == 'requests' else 'POST'
    suffix = '?rejection_reason=no' if action == 'reject' else ''
    assert (await client.request(method, f'/admin/creators/{action}/{uuid4()}{suffix}')).status_code == 404
    assert (await client.request(method, f'/admin/creators/{action}/invalid{suffix}')).status_code == 422


@pytest.mark.parametrize('outcome', [True, False, RuntimeError('broker unavailable'), None])
async def test_submission_persists_even_when_kafka_is_unavailable_and_uses_bytes(db, outcome, monkeypatch):
    monkeypatch.setattr('app.core.kafka.producer.kafka_producer', None)
    producer = None if outcome is None else SimpleNamespace(send=AsyncMock())
    if producer:
        if isinstance(outcome, Exception):
            producer.send.side_effect = outcome
        else:
            producer.send.return_value = outcome
    async with db() as session:
        response = await creator_request_service.submit_creator_request(
            session=session,
            creator_in=CreatorProfileRegister(name='Artist', email='artist@example.com', password='password123', type='artist'),
            kafka_producer=producer,
        )
    assert response.status == Status.PENDING
    async with db() as session:
        request = await session.get(CreatorProfileRequest, response.request_id)
        assert request is not None
    if producer:
        assert producer.send.await_count == 2
        expected = [(TOPIC_CREATOR_PROFILE_REQUESTS, CreatorProfileRequestMessage), (TOPIC_ADMIN_NOTIFICATIONS, AdminNotificationMessage)]
        for call, (topic, schema) in zip(producer.send.await_args_list, expected):
            assert call.kwargs['topic'] == topic
            assert call.kwargs['key'] == str(request.id).encode()
            event = schema.from_bytes(call.kwargs['value'])
            assert event.request_id == request.id
            assert b'password' not in call.kwargs['value']


async def test_failed_profile_creation_rolls_back_new_account_and_keeps_request_pending(db, monkeypatch):
    from app.core.services.creator import create_creator_from_request

    request = await seed(db)
    failing_create = AsyncMock(side_effect=RuntimeError('profile persistence failed'))
    monkeypatch.setattr('app.core.services.creator.create_creator_profile', failing_create)
    async with db() as session:
        with pytest.raises(RuntimeError, match='profile persistence failed'):
            await create_creator_from_request(session, request.id, SimpleNamespace(id=uuid4()))
    async with db() as session:
        assert (await session.execute(select(User))).scalars().all() == []
        assert (await session.execute(select(CreatorProfile))).scalars().all() == []
        assert (await session.get(CreatorProfileRequest, request.id)).status == Status.PENDING


async def test_duplicate_profile_returns_conflict_and_keeps_application_pending(db, web):
    _, client, _ = web
    first = await seed(db)
    assert (await client.post(f'/admin/creators/approve/{first.id}')).status_code == 200
    duplicate = await seed(db)
    assert (await client.post(f'/admin/creators/approve/{duplicate.id}')).status_code == 409
    async with db() as session:
        assert (await session.get(CreatorProfileRequest, duplicate.id)).status == Status.PENDING
        assert len((await session.execute(select(CreatorProfile))).scalars().all()) == 1


async def test_submission_route_uses_running_app_producer(db, web):
    app, client, _ = web
    response = await client.post('/creator/request', json={
        'name': 'Artist', 'email': 'artist@example.com', 'password': 'password123', 'type': 'artist',
    })
    assert response.status_code == 202
    assert app.state.kafka_producer.send.await_count == 2
    async with db() as session:
        assert await session.get(CreatorProfileRequest, UUID(response.json()['request_id'])) is not None
