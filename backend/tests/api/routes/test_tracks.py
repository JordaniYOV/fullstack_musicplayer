"""
Integration tests for track routes.

GET /auth/track/by-genre?genre=X&limit=N&exclude=uuid1,uuid2
"""
from __future__ import annotations

import random
import string

import pytest_asyncio


BY_GENRE_URL = "/auth/track/by-genre/"


async def _register_and_login(async_client) -> str:
    """Register a fresh user via API and return its access token."""
    suffix = "".join(random.choices(string.ascii_lowercase, k=8))
    email = f"trk_{suffix}@example.com"
    password = "Str0ngPass!"
    await async_client.post(
        "/signup",
        json={"email": email, "password": password, "username": f"trk_{suffix}"},
    )
    resp = await async_client.post(
        "/auth/login/access-token",
        data={"username": email, "password": password},
    )
    return resp.json()["access_token"]


@pytest_asyncio.fixture
async def token(async_client) -> str:
    return await _register_and_login(async_client)


# Auth guard

async def test_by_genre_requires_auth(async_client):
    resp = await async_client.get(BY_GENRE_URL, params={"genre": "Rock"})
    assert resp.status_code == 401


# Happy path

async def test_by_genre_returns_tracks(async_client, token, sample_tracks):
    resp = await async_client.get(
        BY_GENRE_URL,
        params={"genre": "Rock"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) == 2
    for item in data:
        assert item["genre"] == "Rock"
    titles = {item["title"] for item in data}
    assert "Bohemian Rhapsody" in titles
    assert "Hotel California" in titles


async def test_by_genre_case_insensitive(async_client, token, sample_tracks):
    resp = await async_client.get(
        BY_GENRE_URL,
        params={"genre": "rock"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert len(resp.json()) == 2


async def test_by_genre_unknown_returns_empty(async_client, token, sample_tracks):
    resp = await async_client.get(
        BY_GENRE_URL,
        params={"genre": "Jazz"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert resp.json() == []


async def test_by_genre_exclude_ids(async_client, token, sample_tracks):
    exclude_id = str(sample_tracks[0].id)  # Bohemian Rhapsody
    resp = await async_client.get(
        BY_GENRE_URL,
        params={"genre": "Rock", "exclude": exclude_id},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["title"] == "Hotel California"


async def test_by_genre_limit(async_client, token, sample_tracks):
    # All seeded tracks have all_time_plays=0, so the order among ties is
    # not guaranteed -- only the count is asserted here.
    resp = await async_client.get(
        BY_GENRE_URL,
        params={"genre": "Pop", "limit": 1},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert len(resp.json()) == 1


async def test_by_genre_invalid_exclude_uuid(async_client, token, sample_tracks):
    resp = await async_client.get(
        BY_GENRE_URL,
        params={"genre": "Rock", "exclude": "not-a-uuid"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
