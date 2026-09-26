"""Use --confcutdir=tests/performance to avoid parent DB-reset fixtures."""

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from .db import load_tracks, production_db_session  


@pytest.fixture(scope="session")
def prod_db_session():
    """Explicit read-only fixture; never creates or drops tables."""
    with production_db_session() as session:
        yield session


@pytest.fixture(scope="session")
def prod_tracks(prod_db_session):
    return load_tracks(prod_db_session)
