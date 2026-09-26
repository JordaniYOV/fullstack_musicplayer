# Play-event ingestion

The API accepts a client batch, but publishes one Kafka record per listening
event. `PlayEventService` owns validation and database fallback;
`KafkaProducerService.send_many()` owns bounded concurrent delivery and returns
one confirmation result per input record. The consumer and fallback share
`PlayEventStore.persist_once()`.

## Batch API

`PUT /auth/charts/playevent`, authenticated with an access token.

```json
{
  "events": [
    {
      "event_id": "d94d0e62-05af-463a-90bc-6e4b35914611",
      "track_id": "7cadb2b2-aa50-4dfb-9953-c2d49fbfb932",
      "played_at": "2026-09-19T12:00:00Z",
      "duration_listened": 95,
      "completed": false
    }
  ]
}
```

- Send between 1 and 100 events. IDs must be unique within a request.
- Generate `event_id` when the client first stores the event and reuse it on
  retries. A different real listen requires a different ID, even for the same track.
- `user_id` comes from authentication, never from the request body. Keep offline
  queues separate for each account.
- `played_at` must include a timezone. New batches accept events up to 30 days
  old and at most five minutes in the future. The 30-day limit matches the
  existing raw-event retention and bounds the idempotency window.
- Events older than 22 days are persisted directly, even when Kafka is healthy.
  This leaves the configured seven-day topic retention plus a one-day processing
  margin before the 30-day validation/cleanup boundary for queued events.
  Existing broker topics must actually use the configured retention: topic
  creation does not update existing topic configuration. Outages exceeding
  broker retention are outside this delivery guarantee.
- Duration is between 0 and 14400 seconds; `completed` defaults to false.
- Unknown fields and malformed batches return 422. Track existence is checked
  in a single query before publication; failure of this lookup returns 503.

A 202 response is a per-event receipt, not proof that the consumer has already
updated the statistics:

```json
{
  "results": [
    {
      "event_id": "d94d0e62-05af-463a-90bc-6e4b35914611",
      "track_id": "7cadb2b2-aa50-4dfb-9953-c2d49fbfb932",
      "status": "queued"
    }
  ]
}
```

| Status | Meaning | Client action |
| --- | --- | --- |
| queued | Kafka acknowledged the primary-topic record | Remove from pending queue |
| persisted | Database fallback committed the event and statistics | Remove from pending queue |
| duplicate | The same event was already persisted | Remove from pending queue |
| failed | No successful receipt; retryable failure | Retain and retry with the same ID |
| rejected | Permanent validation/identity/track error | Surface or quarantine; do not blindly retry |

On a lost HTTP response, retry with the same IDs. A batch is not one atomic
transaction: earlier events may have succeeded when later ones fail.

`POST /auth/charts/play` remains the single-event compatibility endpoint.
Supplying a stable `event_id` is required for safe retries; older clients that
omit it receive a server-generated ID and cannot deduplicate a lost response.
History remains `GET /auth/charts/play/history` and reflects committed events.

## Persistence and delivery

`persist_once()` uses the existing PostgreSQL `playevent.id` primary key. It
inserts the event with `ON CONFLICT DO NOTHING`, increments counters only for
a newly inserted event, and commits both changes together. A reused ID with a
different payload is rejected. `increment_counters()` never commits by itself.

The Kafka handler and database fallback call this same operation. A Kafka
timeout is not proof that the broker rejected the message: if fallback and
consumer both process it, the primary key prevents a second increment.
Redis is not used as the authoritative deduplication store.

Play-event ingestion does not access Redis or schedule chart aggregation.
Daily, weekly, and monthly chart aggregation is handled separately by the
Celery tasks and their Beat schedule.

The consumer acknowledges offsets only after successful persistence (including
an identical duplicate), or after confirmed delivery of a permanent invalid
record to the dead-letter queue. Transient processing failures retry without
advancing past the failed record. Cancellation does not acknowledge unfinished
work. If PostgreSQL commits but the offset commit fails, replay is safe.

The database uses existing timezone-naive timestamp columns; timestamps are
normalized to UTC before persistence. All-time plays increase for every new
valid event. Day/week/month increments apply only when the event belongs to
the corresponding current UTC calendar period. Existing periodic counter
reset/rollover behavior is outside this change; dated chart aggregation uses
`PlayEvent.played_at` and remains the source for historical periods.

Database fallback guarantees this database projection only. It does not
guarantee that additional Kafka consumers see a fallback event. Introduce an
outbox/replay mechanism before requiring delivery to independent consumers.
This change does not add automatic DLQ replay or historical chart backfilling.

## Verification

The focused suite is isolated from the legacy parent fixtures, which clear
Redis and drop database tables:

```text
cd backend
python -m pytest --confcutdir=tests/play_events tests/play_events -q
```

For PostgreSQL tests, set `MUSE_PLAY_TEST_DATABASE_URL` to a disposable test
database. Do not point it at an application database. Tests must not require
the production Redis or Kafka instances. Broker acknowledgement, retries and
consumer offset behavior are exercised with controlled transport doubles;
transactional behavior is exercised against PostgreSQL.
