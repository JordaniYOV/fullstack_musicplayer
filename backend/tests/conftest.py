import asyncio
from unittest.mock import AsyncMock, MagicMock
import pytest
import pytest_asyncio
import sys
import os
import uuid

from datetime import date, datetime, timedelta
from typing import AsyncGenerator
from httpx import ASGITransport, AsyncClient

from sqlmodel import SQLModel, create_engine
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from fastapi import FastAPI
from alembic.config import Config
from alembic import command

from app.api.deps import get_db
from app.models.users import UserRole, CreatorType

TEST_DB_URL = "postgresql+psycopg://postgres:1234@localhost:5431/muse"
# TEST_SYNC_DB_URL = "postgres://test:test@localhost:5433/test_charts"
TEST_REDIS_URL = "redis://localhost:6379"

# @pytest.fixture(scope='session', autouse=True)
# def db() -> Generator[Session, None, None]: 
#     with Session(engine) as session: 
#         yield session

# @pytest.fixture(scope="module")
# def client() -> Generator[TestClient, None, None]: 
#     with TestClient(app) as c: 
#         yield c

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

pytest_plugins = ("pytest_asyncio",)

@pytest.fixture(scope="session")
def event_loop(): 
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()

@pytest_asyncio.fixture(scope="function")
async def async_engine(): 
    """Create async engine for tests"""
    os.environ["ENV"] = 'test'
    engine = create_async_engine(
        TEST_DB_URL, 
        echo=False, 
        future=True, 
        poolclass=StaticPool,
    )

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)
        await conn.run_sync(SQLModel.metadata.create_all)

    yield engine

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)

    await engine.dispose()

@pytest_asyncio.fixture
async def async_session(async_engine) -> AsyncGenerator[AsyncSession, None]: 
    """Create async session"""
    async_session = async_sessionmaker(
        async_engine, 
        class_= AsyncSession,
        expire_on_commit=False, 
        autoflush=False, 
        autocommit=False,
    )

    async with async_session() as session: 
    
        yield session

        await session.rollback()
        
#         await _clean_tables(async_engine)
   
# async def _clean_tables(engine):
#     """Clean all tables data without dropping them"""
#     async with engine.begin() as conn:
#         tables = list(SQLModel.metadata.tables.values())
#         for table in reversed(tables):
#             await conn.execute(table.delete())
#         await conn.commit()

@pytest.fixture
def sync_engine():
    sync_engine = create_engine(
        TEST_DB_URL, 
        echo=False,
        poolclass=StaticPool
    )
    os.environ["ENV"] = 'test'
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    command.upgrade(alembic_cfg, "head")
    # SQLModel.metadata.create_all(bind=sync_engine)

    yield sync_engine

    # SQLModel.metadata.drop_all(bind=sync_engine)
    sync_engine.dispose()

@pytest.fixture
def sync_session(sync_engine):
    """Create sync session for celery"""
    sync_session = sessionmaker(bind=sync_engine)

    with sync_session() as session:
        yield session
        session.rollback()

@pytest.fixture
def mock_kafka_producer():
    """
    A mock KafkaProducerService that records calls without hitting a broker.
    send() returns True by default. Override side_effect in individual tests.
    """

    producer = MagicMock()
    producer.send = AsyncMock(return_value=True)
    producer.start = AsyncMock()
    producer.stop = AsyncMock()
    producer.is_healthy = True
    producer._consecutive_failures = 0
    producer._circuit_opened_at = None
    return producer

@pytest.fixture
def mock_kafka_consumer():
    """
    A mock KafkaConsumerService.
    """
    consumer = MagicMock()
    consumer.start = AsyncMock()
    consumer.stop = AsyncMock()
    consumer.is_healthy = True
    consumer.subscribed_topics = ["play-events"]
    consumer.consume_loop = AsyncMock()
    return consumer
    

@pytest.fixture
async def test_app(async_engine) -> FastAPI:
    """Create test app with override dependecies"""
    from app.main import app

    async def override_get_db():
        async_session = async_sessionmaker(
            async_engine, 
            class_=AsyncSession, 
            expire_on_commit=False
        )
        async with async_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    from app.core.redis import redis
    get_async_redis_orig = redis.get_async_redis

    async def ovveride_get_async_redis(): 
        if redis.async_redis_client is None:
            redis.async_redis_client = redis.aioredis.from_url(
                TEST_REDIS_URL, 
                decode_response=True
            )

        return redis.async_redis_client
    
    redis.get_async_redis = ovveride_get_async_redis

    app.state.kafka_producer = mock_kafka_producer
    app.state.kafka_consumer = mock_kafka_consumer
    
    yield app

    app.dependency_overrides.clear()
    redis.get_async_redis = get_async_redis_orig

    try:
        redis_client = await ovveride_get_async_redis()
        await redis_client.flushdb()
        await redis_client.close()
    except Exception:
        pass

@pytest_asyncio.fixture()
async def async_client(test_app) -> AsyncGenerator[AsyncClient, None]: 
    """Async client for tests"""
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client: 
        yield client

@pytest.fixture()
def sync_client(test_app) -> TestClient:
    """Sync client for simple test"""
    return TestClient(test_app)

@pytest_asyncio.fixture(autouse=True)
async def clean_redis(): 
    """Clean redis before each test"""
    try: 
        from app.core.redis.redis import get_async_redis
        redis = await get_async_redis()
        await redis.flushdb()
        yield
        await redis.aclose()
    except:
        yield

@pytest.fixture
def sample_tracks_data(): 
    """Test data """

    return [
        {"title": "Bohemian Rhapsody", "creator": "Queen", "duration_sec": 354, "genre": "Rock"},
        {"title": "Billie Jean", "creator": "Michael Jackson", "duration_sec": 294, "genre": "Pop"},
        {"title": "Smells Like Teen Spirit", "creator": "Nirvana", "duration_sec": 301, "genre": "Grunge"},
        {"title": "Imagine", "creator": "John Lennon", "duration_sec": 183, "genre": "Pop"},
        {"title": "Hotel California", "creator": "Eagles", "duration_sec": 391, "genre": "Rock"},
    ]

@pytest.fixture
def sample_users_data():
    """Test data"""

    return [
    {
        "username": "queen_official",
        "email": "quenn@gmail.com", 
        "password": "queen",  # заглушка
        "role": UserRole.CREATOR,
        "created_at": datetime(2023, 1, 15, 10, 30, 0),
    },
    {
        "username": "michaeljackson",
        "email": "michael@gmail.com",
        "password": "mick",
        "role": UserRole.CREATOR,
        "created_at": datetime(2023, 2, 20, 14, 15, 0),
    },
    {
        "username": "nirvana",
        "email": "nirvana@gmail.com",
        "password": "nirvana",
        "role": UserRole.CREATOR,
        "created_at": datetime(2023, 3, 10, 9, 0, 0),
    },
    {
        "username": "johnlennon",
        "email": "john@gmail.com",
        "password": "john",
        "role": UserRole.CREATOR,
        "created_at": datetime(2023, 4, 5, 16, 45, 0),
    },
    {
        "username": "eagles",
        "email": "eagle@gmail.com",
        "password": "eagle",
        "role": UserRole.CREATOR,
        "created_at": datetime(2023, 5, 12, 11, 20, 0),
    },
]

@pytest.fixture
def sample_creators_data(): 
    return [
    {
        "name": "Queen", 
        "bio": "British rock band formed in London in 1970. Known for 'Bohemian Rhapsody' and 'We Will Rock You'.",
        "type": CreatorType.BAND,
        "verified": True,
        "verified_at": datetime(2023, 1, 16, 12, 0, 0),
        "monthly_listeners": 52_000_000,
        "total_plays": 8_500_000_000,
        "followers": 18_500_000,
    },
    {
        "name": "Michael Jackson",
        "bio": "The King of Pop. Best-selling music artist of all time.",
        "type": CreatorType.ARTIST,
        "verified": True,
        "verified_at": datetime(2023, 2, 21, 10, 0, 0),
        "monthly_listeners": 78_000_000,
        "total_plays": 15_200_000_000,
        "followers": 32_000_000,
    },
    {
        "name": "Nirvana",
        "bio": "American rock band formed in Aberdeen, Washington in 1987. Pioneers of grunge.",
        "type": CreatorType.BAND,
        "verified": True,
        "verified_at": datetime(2023, 3, 11, 14, 0, 0),
        "monthly_listeners": 28_000_000,
        "total_plays": 4_100_000_000,
        "followers": 12_000_000,
    },
    {
        "name": "John Lennon",
        "bio": "English musician, singer and songwriter. Founding member of The Beatles.",
        "type": CreatorType.ARTIST,
        "verified": True,
        "verified_at": datetime(2023, 4, 6, 9, 30, 0),
        "monthly_listeners": 35_000_000,
        "total_plays": 5_800_000_000,
        "followers": 15_000_000,
    },
    {
        "name": "Eagles",
        "bio": "American rock band formed in Los Angeles in 1971. Known for 'Hotel California'.",
        "type": CreatorType.BAND,
        "verified": True,
        "verified_at": datetime(2023, 5, 13, 11, 0, 0),
        "monthly_listeners": 41_000_000,
        "total_plays": 6_200_000_000,
        "followers": 14_500_000,
    },
]

@pytest_asyncio.fixture
async def sample_users(async_session, sample_users_data): 
    """Create sample users in DB"""
    from app.models.users import User

    users = []
    for data in sample_users_data: 
        user = User(
            email=data["email"], 
            hashed_password=data["password"], 
            username=data["username"], 
            role=data["role"], 
            created_at=data["created_at"]
        )
        async_session.add(user)
        users.append(user)

    await async_session.commit()

    for user in users:
        await async_session.refresh(user)

    return users

@pytest_asyncio.fixture
async def sample_creators(async_session, sample_creators_data, sample_users):
    from app.models.users import CreatorProfile

    creators = []
    for user, creator in zip(sample_users, sample_creators_data):
        creator_profile=CreatorProfile(
            user_id=user.id,
            hashed_password=user.hashed_password,
            bio=creator["bio"], 
            type=creator["type"], 
            name=creator["name"], 
            verified=creator["verified"], 
            verified_at=creator["verified_at"], 
            monthly_listeners=creator["monthly_listeners"],
            total_plays=creator["total_plays"], 
            followers=creator["followers"], 
        )
        async_session.add(creator_profile)
        creators.append(creator_profile)

    await async_session.commit()
    for creator in creators:
        await async_session.refresh(creator)
    return creators

@pytest_asyncio.fixture
async def sample_tracks(async_session, sample_tracks_data, sample_users, sample_creators):
    """Create test tracks in DB"""

    from app.models.tracks import Track

    tracks = []
    for track, creator in zip(sample_tracks_data, sample_creators): 
        track = Track(**track, creator_id=creator.id)
        async_session.add(track)
        tracks.append(track)

    await async_session.commit()

    for track in tracks:
        await async_session.refresh(track)

    return tracks

@pytest_asyncio.fixture
async def sample_plays_events(async_session, sample_tracks): 
    """Create test listen event"""
    from app.models.tracks import PlayEvent

    events = []
    base_time = datetime.combine(date.today(), datetime.min.time()) + timedelta(hours=12)

    for _ in range(100):
        events.append(PlayEvent(
            track_id=sample_tracks[0].id, 
            user_id=uuid.uuid4(),
            played_at=base_time + timedelta(minutes=1),
            duration_listened=354, 
            completed=1
        ))
    
    for _ in range(80):
        events.append(PlayEvent(
            track_id=sample_tracks[1].id, 
            user_id=uuid.uuid4(), 
            played_at=base_time + timedelta(minutes=1),
            duration_listened=333, 
            completed=1
        ))

    for _ in range(50):
        events.append(PlayEvent(
            track_id=sample_tracks[2].id, 
            user_id=uuid.uuid4(), 
            played_at=base_time + timedelta(minutes=1),
            duration_listened=344, 
            completed=1
        ))

    for event in events:
        async_session.add(event)
    
    await async_session.commit()
    return events

# @pytest.fixture
# def sample_users_data(): 
#     """Sample user data for tests"""
#     return [
#         {"email": "temp1@email.com", "password": "1"}, 
#         {"email": "temp2@email.com", "password": "12"}
#     ]

# @pytest_asyncio.fixture
# async def sample_users(async_session, sample_users_data): 
#     """Create sample users in DB"""
#     from app.models.users import User

#     users = []
#     for data in sample_users_data: 
#         user = User(
#             email=data["email"], 
#             hashed_password=data["password"]
#         )
#         async_session.add(user)
#         users.append(user)

#     await async_session.commit()

#     for user in users:
#         await async_session.refresh(user)

#     return users