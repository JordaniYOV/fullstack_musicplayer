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
Every service method accepts a date inside the target period and an optional
timezone-aware `as_of`. The source window includes its start and excludes
`min(period_end, as_of)`. Future periods and naive cutoffs are rejected.

The services live in `app.core.services.aggregation`: `AlbumAggregationService`,
`CreatorAggregationService`, and the existing track `AggregationService`.
Track aggregation now lives in `aggregation/charts.py`; its public import and
behavior are preserved.

`AlbumChart` and `CreatorChart` store positive/negative counts, net growth,
rank, period type/start, and calculation cutoff. `ActivityChartSnapshot` remembers
the cutoff even when the chart is empty. PostgreSQL transaction advisory locks
serialize refreshes of the same kind and period. A strictly older cutoff is
skipped; an equal cutoff may be recomputed to include newly committed actions.
Rows and snapshot metadata commit together. PostgreSQL is the durable result
store; these new charts have no Redis cache or HTTP read endpoint yet.

## Celery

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

Before running the updated workers, apply the migration from `backend`:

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
