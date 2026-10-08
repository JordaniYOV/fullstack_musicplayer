# Playlist regression tests

From `backend`, run:

```sh
python -m pytest --confcutdir=tests/playlists tests/playlists -q
```

The default database is disposable SQLite with foreign keys enabled. PostgreSQL
concurrency and migration tests require `PLAYLIST_TEST_DATABASE_URL` pointing to
a PostgreSQL database where the test user can create schemas. Each test creates
its own random `playlist_test_*` schema and removes only that schema afterward.
The suite does not clear Redis or modify existing application tables.

The previous service and route test files now live here, with corrected
`/auth/playlists` URLs and isolated authenticated-user fixtures. Registration and
login are outside this suite's scope.

For existing application databases, apply revision `ab31e70d9c42` with
`alembic upgrade head` before running the updated application. It normalizes old
track positions, converts stored playlist timestamps from UTC to timestamptz,
and adds the foreign-key cascades and position constraints. The historical
`51effcea4752` migration also backfills timestamps when upgrading older databases
with existing playlist memberships.

All playlist reads accept `limit` (1–100) and an optional opaque `cursor`.
Own/public playlist lists return `{items, has_more, next_cursor}`. Playlist
details keep `tracks` and the total `track_count`, adding `has_more` and
`next_cursor` for the track page. Pass `next_cursor` unchanged to the next request.
Lists sort by `(name, id)`; tracks sort by `(order, track_id)`. Pagination uses the
shared `cursor_paginate` helper. New tokens safely encode arbitrary playlist names;
legacy delimiter-based tokens remain accepted by the shared helper.
