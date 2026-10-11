"""Read-only access to the application's configured PostgreSQL catalog."""

from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from .utils import TrackData


@contextmanager
def production_db_session():
    from app.core.config import settings

    url = settings.ASYNC_DB_URL
    engine = create_engine(
        url, poolclass=NullPool, connect_args={"connect_timeout": 10}
    )
    try:
        with Session(engine) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            try:
                yield session
            finally:
                session.rollback()
    finally:
        engine.dispose()


def load_tracks(session: Session, limit: int = 10_000) -> tuple[TrackData, ...]:
    """Read IDs and durations without loading audio blobs or ORM relations."""
    if limit < 1:
        raise ValueError("Track limit must be positive")
    rows = session.execute(
        text(
            "SELECT id, duration_sec FROM track WHERE duration_sec > 0 ORDER BY id LIMIT :limit"
        ),
        {"limit": limit},
    ).all()
    tracks = tuple(TrackData(UUID(str(row.id)), row.duration_sec) for row in rows)
    if not tracks:
        raise ValueError(
            "The configured database has no tracks with a positive duration"
        )
    return tracks


def load_creators(session: Session, limit: int = 10_000) -> tuple[UUID, ...]:
    """Read creator IDs once, without loading profiles or account data."""
    if limit < 1:
        raise ValueError("Creator limit must be positive")
    rows = session.execute(
        text("SELECT id FROM creatorprofile ORDER BY id LIMIT :limit"),
        {"limit": limit},
    ).all()
    return tuple(UUID(str(row.id)) for row in rows)
