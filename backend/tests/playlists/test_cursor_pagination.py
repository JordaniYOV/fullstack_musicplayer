"""Cursor HTTP contracts, keyset boundaries and shared-helper compatibility."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.services.playlist import PlaylistService
from app.core.services.utils.cursor_pagination import cursor_paginate
from app.models.playlists import PlaylistCreate
from app.models.tracks import UserLikedTrack


async def test_public_cursor_handles_duplicate_unicode_names_and_delimiters(async_session, sample_users, async_client):
    service = PlaylistService(async_session)
    owner = sample_users[0].id
    names = ["Музыка__вечер / % 🌙"] * 3 + ["Я"]
    identifiers = [(await service.create(owner, PlaylistCreate(name=name, is_public=True))).id for name in names]
    first = await async_client.get("/auth/playlists/public", params={"limit": 2})
    assert first.status_code == 200
    assert first.json()["has_more"] is True
    second = await async_client.get("/auth/playlists/public", params={
        "limit": 2, "cursor": first.json()["next_cursor"],
    })
    assert second.status_code == 200
    items = first.json()["items"] + second.json()["items"]
    assert {item["id"] for item in items} == {str(identifier) for identifier in identifiers}
    assert len(items) == 4
    assert second.json()["has_more"] is False
    assert second.json()["next_cursor"] is None


async def test_track_cursor_still_works_after_deleting_the_anchor(async_session, sample_users, sample_tracks, async_client):
    service = PlaylistService(async_session)
    owner = sample_users[0].id
    identifier = (await service.create(owner, PlaylistCreate(name="Tracks", is_public=True))).id
    track_ids = [track.id for track in sample_tracks]
    for track_id in track_ids:
        await service.add_track(identifier, owner, track_id)
    first = await async_client.get(f"/auth/playlists/{identifier}", params={"limit": 2})
    assert first.status_code == 200
    assert first.json()["track_count"] == 4
    assert first.json()["has_more"] is True
    for track_id in track_ids[:2]:
        await service.remove_track(identifier, owner, track_id)
    second = await async_client.get(f"/auth/playlists/{identifier}", params={
        "limit": 2, "cursor": first.json()["next_cursor"],
    })
    assert second.status_code == 200
    assert [item["id"] for item in second.json()["tracks"]] == [str(track_id) for track_id in track_ids[2:]]
    assert second.json()["track_count"] == 2
    assert second.json()["has_more"] is False
    assert second.json()["next_cursor"] is None


async def test_list_cursor_survives_deletion_and_insertion_before_boundary(async_session, sample_users):
    service = PlaylistService(async_session)
    owner = sample_users[0].id
    identifiers = [(await service.create(owner, PlaylistCreate(name=name))).id for name in ("A", "B", "C")]
    first = await service.get_user_playlists(owner, limit=2)
    for identifier in identifiers[:2]:
        await service.delete(identifier, owner)
    await service.create(owner, PlaylistCreate(name="AA"))
    second = await service.get_user_playlists(owner, limit=2, cursor=first["next_cursor"])
    assert [item.id for item in second["items"]] == identifiers[2:]
    assert second["has_more"] is False
    assert second["next_cursor"] is None


@pytest.mark.parametrize("cursor", ["v1.!", "wrong-shape", "name__not-a-uuid", f"bad-number__{uuid4()}"])
async def test_bad_cursors_return_400(async_client, token_factory, cursor):
    token = await token_factory()
    headers = {"Authorization": f"Bearer {token}"}
    playlist = (await async_client.post("/auth/playlists", headers=headers,
                                      json={"name": "Public", "is_public": True})).json()
    for url in ("/auth/playlists", "/auth/playlists/public", f"/auth/playlists/{playlist['id']}"):
        response = await async_client.get(url, headers=headers, params={"cursor": cursor})
        # A string first key is valid for playlist names, but not for track positions.
        if cursor.startswith("bad-number__") and url in ("/auth/playlists", "/auth/playlists/public"):
            assert response.status_code == 200
        else:
            assert response.status_code == 400


@pytest.mark.parametrize("limit", [0, 101])
async def test_limit_is_bounded_for_all_reads(async_client, token_factory, limit):
    token = await token_factory()
    for url in ("/auth/playlists", "/auth/playlists/public", f"/auth/playlists/{uuid4()}"):
        response = await async_client.get(url, headers={"Authorization": f"Bearer {token}"}, params={"limit": limit})
        assert response.status_code == 422


async def test_shared_helper_still_reads_legacy_datetime_uuid_cursors(async_session, sample_users, sample_tracks):
    owner = sample_users[0].id
    instant = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)
    for track in sample_tracks[:3]:
        async_session.add(UserLikedTrack(user_id=owner, track_id=track.id, added_at=instant))
    await async_session.commit()
    statement = select(UserLikedTrack).where(UserLikedTrack.user_id == owner)
    ordering = [(UserLikedTrack.added_at, "desc"), (UserLikedTrack.track_id, "desc")]
    first = await cursor_paginate(async_session, statement, ordering, limit=1)
    anchor = first["items"][0]
    legacy_cursor = f"{anchor.added_at.isoformat()}__{anchor.track_id}"
    new_page = await cursor_paginate(async_session, statement, ordering, limit=2, cursor=first["next_cursor"])
    legacy_page = await cursor_paginate(async_session, statement, ordering, limit=2, cursor=legacy_cursor)
    expected = sorted([track.id for track in sample_tracks[:3]], reverse=True)[1:]
    assert [link.track_id for link in new_page["items"]] == expected
    assert [link.track_id for link in legacy_page["items"]] == expected
    assert legacy_page["has_more"] is False
