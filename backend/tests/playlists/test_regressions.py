"""Behavior regressions from the playlist pipeline review."""
import asyncio
from datetime import timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.services.playlist import PlaylistService, PlaylistTrackAlreadyExists
from app.models.albums import Album, AlbumsCover
from app.models.playlists import Playlist, PlaylistCreate, PlaylistTrack
from app.models.tracks import Track
from app.models.users import User


async def test_patch_preserves_omitted_values_and_accepts_explicit_clear(async_client, token_factory):
    token = await token_factory()
    headers = {"Authorization": f"Bearer {token}"}
    created = await async_client.post("/auth/playlists", headers=headers, json={
        "name": "Original", "description": "Keep me", "is_public": True,
    })
    url = f"/auth/playlists/{created.json()['id']}"
    response = await async_client.patch(url, headers=headers, json={"name": "Renamed"})
    assert response.status_code == 200
    assert response.json()["description"] == "Keep me"
    assert response.json()["is_public"] is True
    response = await async_client.patch(url, headers=headers, json={"description": None})
    assert response.status_code == 200
    assert response.json()["description"] is None
    assert response.json()["name"] == "Renamed"
    response = await async_client.patch(url, headers=headers, json={"is_public": False})
    assert response.status_code == 200
    assert response.json()["is_public"] is False


@pytest.mark.parametrize("body", [{"name": None}, {"name": ""}, {"is_public": None}])
async def test_patch_rejects_invalid_required_values(async_client, token_factory, body):
    token = await token_factory()
    response = await async_client.patch(f"/auth/playlists/{uuid4()}",
        headers={"Authorization": f"Bearer {token}"}, json=body)
    assert response.status_code == 422


async def test_public_read_needs_no_token_but_private_read_does(async_client, token_factory, capsys):
    token = await token_factory()
    headers = {"Authorization": f"Bearer {token}"}
    for public in (True, False):
        response = await async_client.post("/auth/playlists", headers=headers,
                                           json={"name": "Visibility", "is_public": public})
        url = f"/auth/playlists/{response.json()['id']}"
        anonymous = await async_client.get(url)
        assert anonymous.status_code == (200 if public else 404)
        assert (await async_client.get(url, headers=headers)).status_code == 200
    assert "test-only-hash" not in capsys.readouterr().out


async def test_optional_auth_rejects_a_supplied_invalid_token(async_client):
    response = await async_client.get(f"/auth/playlists/{uuid4()}",
                                     headers={"Authorization": "Bearer invalid"})
    assert response.status_code == 403


async def test_order_pagination_and_total_survive_remove_and_append(async_session, sample_users, sample_tracks):
    service = PlaylistService(async_session)
    owner = sample_users[0].id
    playlist = await service.create(owner, PlaylistCreate(name="Ordered", is_public=True))
    identifier = playlist.id
    for track in sample_tracks[:3]:
        assert await service.add_track(identifier, owner, track.id)
    assert await service.remove_track(identifier, owner, sample_tracks[1].id)
    assert await service.add_track(identifier, owner, sample_tracks[3].id)
    first = await service.get_by_id(identifier, limit=1)
    page = await service.get_by_id(identifier, limit=1, cursor=first.next_cursor)
    assert page.track_count == 3
    assert [track.id for track in page.tracks] == [sample_tracks[2].id]
    assert page.tracks[0].creator == "Creator"
    full = await service.get_by_id(identifier)
    assert [track.id for track in full.tracks] == [sample_tracks[i].id for i in (0, 2, 3)]
    last = await service.get_by_id(identifier, limit=1, cursor=page.next_cursor)
    assert last.track_count == 3
    assert last.has_more is False
    assert last.next_cursor is None
    assert PlaylistTrack().added_at.tzinfo == timezone.utc


async def test_counts_are_one_query_and_equal_names_have_stable_pages(async_session, async_engine, sample_users, sample_tracks):
    owner = sample_users[0].id
    service = PlaylistService(async_session)
    identifiers = [(await service.create(owner, PlaylistCreate(name="Same", is_public=True))).id for _ in range(3)]
    await service.add_track(identifiers[0], owner, sample_tracks[0].id)
    statements = []

    def record(*args):
        statements.append(args[2])

    event.listen(async_engine.sync_engine, "before_cursor_execute", record)
    try:
        public = await service.get_public_playlists()
        assert len(statements) == 1
        statements.clear()
        mine = await service.get_user_playlists(owner)
        assert len(statements) == 1
    finally:
        event.remove(async_engine.sync_engine, "before_cursor_execute", record)
    assert [p.id for p in public["items"]] == sorted(identifiers)
    assert {p.id: p.track_count for p in mine["items"]}[identifiers[0]] == 1
    first = await service.get_user_playlists(owner, limit=1)
    second = await service.get_user_playlists(owner, limit=1, cursor=first["next_cursor"])
    assert first["items"][0].id != second["items"][0].id


@pytest.mark.parametrize("loaded", [False, True])
@pytest.mark.parametrize("parent_kind", ["playlist", "owner", "album"])
async def test_cascades_clean_only_memberships(async_session, sample_users, sample_tracks, parent_kind, loaded):
    service = PlaylistService(async_session)
    owner_id = sample_users[0].id
    playlist = await service.create(owner_id, PlaylistCreate(name="Cascade", is_public=True))
    playlist_id, track_id = playlist.id, sample_tracks[0].id
    await service.add_track(playlist_id, owner_id, track_id)
    if parent_kind == "album":
        cover = AlbumsCover(album_cover=b"cover", cover_type="image/png")
        async_session.add(cover)
        await async_session.flush()
        album = Album(album_name="Album", creator_name="Creator", total_tracks=1,
                      year_release=2026, creator_id=sample_tracks[0].creator_id, cover_id=cover.id)
        async_session.add(album)
        await async_session.flush()
        sample_tracks[0].album_id = album.id
        await async_session.commit()
        parent_id = album.id
    else:
        parent_id = playlist_id if parent_kind == "playlist" else owner_id
    async_session.expunge_all()
    model, relation = {
        "playlist": (Playlist, Playlist.tracks),
        "owner": (User, User.own_playlists),
        "album": (Album, Album.tracks),
    }[parent_kind]
    statement = select(model).where(model.id == parent_id)
    if loaded:
        statement = statement.options(selectinload(relation))
        if parent_kind == "album":
            statement = statement.options(selectinload(Album.tracks).selectinload(Track.playlists))
        if parent_kind == "owner":
            statement = statement.options(selectinload(User.own_playlists).selectinload(Playlist.tracks))
    parent = (await async_session.execute(statement)).scalar_one()
    await async_session.delete(parent)
    await async_session.commit()
    assert await async_session.scalar(select(func.count()).select_from(PlaylistTrack)) == 0
    if parent_kind == "album":
        assert await async_session.get(Playlist, playlist_id) is not None
        assert await async_session.get(Track, track_id) is None
    else:
        assert await async_session.get(Track, track_id) is not None


async def test_failed_commit_rolls_back_and_session_can_be_reused(async_session, sample_users):
    service = PlaylistService(async_session)
    playlist = await service.create(sample_users[0].id, PlaylistCreate(name="Rollback"))
    async_session.add(PlaylistTrack(playlist_id=playlist.id, track_id=uuid4()))
    with pytest.raises(IntegrityError):
        await service._commit()
    assert await async_session.scalar(select(func.count()).select_from(Playlist)) == 1


@pytest.mark.parametrize("same_track", [True, False])
async def test_concurrent_appends_are_serialized(async_engine, async_session, sample_users, sample_tracks, same_track):
    if async_engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row locks require a PostgreSQL test URL")
    owner = sample_users[0].id
    playlist = await PlaylistService(async_session).create(owner, PlaylistCreate(name="Concurrent", is_public=True))
    identifier = playlist.id

    async def append(track_id):
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            return await PlaylistService(session).add_track(identifier, owner, track_id)

    tasks = [append(sample_tracks[0].id), append(sample_tracks[0 if same_track else 1].id)]
    results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=15)
    assert results.count(True) == (1 if same_track else 2)
    assert sum(isinstance(result, PlaylistTrackAlreadyExists) for result in results) == (1 if same_track else 0)
    links = (await async_session.execute(select(PlaylistTrack).where(PlaylistTrack.playlist_id == identifier))).scalars().all()
    assert sorted(link.order for link in links) == list(range(len(links)))
