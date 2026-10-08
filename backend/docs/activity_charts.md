# Album and creator growth charts

`AlbumUserLike` and `CreatorUserLike` continue to hold the current library state.
Chart aggregation reads confirmed `UserActivityEvent` actions directly:

- Albums: `album_saved` minus `album_unsaved`.
- Creators: `creator_followed` minus `creator_unfollowed`.

Only positive net growth appears in the top 100. Equal scores are ordered by
entity UUID. Each real state transition counts; repeated save/unsave cycles
cancel in the net score. Deleted objects are filtered before the top-100 limit.
Existing library relationships from before the journal do not provide historical
events. An unsave/unfollow of an old relationship legitimately contributes -1.

## Periods and persistence

All periods use UTC: calendar day, Monday-based week, and calendar month.
Album/creator service methods accept a date inside the target period. All three
services accept an optional timezone-aware `as_of`. The source window includes its start and excludes
`min(period_end, as_of)`. Future periods and naive cutoffs are rejected.

The services live in `app.core.services.aggregation`: `AlbumAggregationService`,
`CreatorAggregationService`, and the existing track `AggregationService`.
All three inherit `AggregationBase` in `aggregation/base.py`. Its `aggregate()`
owns UTC normalization, calendar boundaries, the per-period lock, freshness
check, snapshot update, commit/rollback and logs identifying the child service.
Children implement `_aggregate_period(window)` with their own source queries
and chart writes; this hook must not commit or roll back.

Track charts read `PlayEvent` directly for all three periods. Weekly/monthly
rankings no longer sum truncated daily tops, and listeners are distinct across
the whole period. Track methods keep the existing `%Y-W%W` and `YYYY-MM` keys;
weeks are identified by their Monday's year and week number, including across
New Year. Equal play counts use track UUID order. Deleted tracks are excluded
before the top-100 limit, just like deleted albums and creators.

`AlbumChart` and `CreatorChart` store positive/negative counts, net growth,
rank, period type/start, and calculation cutoff. `ActivityChartSnapshot` remembers
the cutoff for tracks, albums and creators even when the chart is empty.
PostgreSQL transaction advisory locks
serialize refreshes of the same kind and period. A strictly older cutoff is
skipped; an equal cutoff may be recomputed to include newly committed actions.
Rows and snapshot metadata commit together. PostgreSQL is the durable result
store. Album and creator charts have no Redis cache; the album read endpoint
queries the saved chart directly.

`AggregationValidationError` identifies invalid arguments; Celery does not retry
it. `AggregationExecutionError` rolls back the transaction and retains the
original exception as its cause for diagnostics and task retries.

## Reading album charts

`GET /auth/albums/popular?period=weekly&chart_date=2026-10-07&limit=20` returns
album metadata in `AlbumChart.rank_position` order. `period` accepts `daily`
(default), `weekly` or `monthly`. `chart_date` defaults to today in UTC and may
be any date within the requested period; weeks start on Monday, months on the
first day. `limit` is between 1 and 100. Invalid query arguments and future
periods return HTTP 422. Empty charts return `[]`.

The response remains a list of `AlbumSearchResult`: its `play_count` is the
album's total plays; ordering comes from net saves in the chart. Creator chart
reads do not have an HTTP endpoint yet.

## Track source retention

The default `PlayEvent` cleanup retention is 64 days, covering the previous
and current calendar months. A timestamp index supports period queries and
cleanup. Saved historical chart rows are retained. Historical recomputation
requires the original events: increasing retention cannot restore events
already deleted under the previous 30-day policy. Do not manually recompute
old periods whose source has been deleted; they would produce incomplete tops.
The 30-day limit on accepting client play events remains separate from cleanup.

## Celery

- `refresh_current_charts_task`: every hour at minute 10 UTC; refreshes the current
  track day/week/month with one shared `as_of` cutoff.
- `finalize_completed_charts_task`: daily at 00:05 UTC; finalizes the previous
  track day and the week/month when they have just ended.
- `refresh_current_activity_charts_task`: every hour at minute 15 UTC; refreshes
  the current day/week/month for both kinds.
- `finalize_completed_activity_charts_task`: daily at 00:10 UTC; refreshes the
  previous day, previous week on Monday, and previous month on the first day.
- `aggregate_activity_charts_task(period, target_date_str)`: manual historical
  recomputation, for example `("weekly", "2026-09-30")`.

These tasks use the `aggregation` queue and retry database failures. A retry
recomputes snapshots rather than incrementing old totals. Nightly finalization
reflects committed events visible to the query; actions committed afterward need
a later historical recomputation.

Before running the updated workers, apply migration `d935e4a27c61` from `backend`.
It extends snapshot kinds and adds the event timestamp index. Stop old track
workers during rollout: they do not participate in the new shared chart lock.

```sh
alembic upgrade head
docker compose up -d --build celery-worker celery-beat
```

## Isolated tests

The suites use unittest and do not load the application fixtures that reset the
normal test database:

```sh
python -m unittest discover -s tests/services -p 'test*aggregation*.py' -q
```

Set `MUSE_ACTIVITY_TEST_DATABASE_URL` to a disposable PostgreSQL database to run
the same behavior checks plus actual concurrent-writer and migration tests.
Each PostgreSQL check creates and removes its own UUID-named schema.
