# Admin creator applications

All endpoints require a bearer token for an active user with the `admin` role
and an admin profile. Applications are stored in PostgreSQL; listing them does
not require Kafka or Redis.

| Method | Endpoint | Result |
| --- | --- | --- |
| GET | `/admin/creators/requests?status=pending&limit=50&offset=0` | JSON array of applications, oldest first |
| GET | `/admin/creators/requests/{request_id}` | Application details |
| POST | `/admin/creators/approve/{request_id}` | Created creator profile |
| POST | `/admin/creators/reject/{request_id}?rejection_reason=Incomplete%20bio` | Rejected application details |

`status` accepts `pending` (default), `approved`, or `rejected`. `limit` must be
1–100 and `offset` nonnegative. IDs must be UUIDs. The list and detail responses
contain `id`, `name`, `email`, `bio`, `type`, `status`, `created_at`, `processed_at`,
`processed_by`, and `rejection_reason`. Passwords and password hashes are excluded.
The rejection reason must contain 1–2000 non-whitespace characters after trimming.

Missing applications return 404. Processing an already approved/rejected
application returns 409. Invalid parameters return 422, missing credentials 401,
and non-admin users 403. Decisions lock the application row and commit the
decision and profile/account changes in one transaction.

On submission the existing producer publishes JSON bytes to
`creator-profile.requests` and `admin.notifications`, keyed by the application
UUID. A notification includes `type: new_creator_request`, `request_id`, `email`,
and `message`, plus the common event envelope. No credentials are included.
Publishing is best effort: failures are logged, but the saved application is
still accepted and visible in the admin list. There is no outbox/replay guarantee
or push delivery to browser clients. The frontend can refresh the list to see
new applications; Kafka topics are not the durable admin inbox.

Run the isolated regression tests from `backend`:

```sh
python -m pytest tests/admin_creator --confcutdir=tests/admin_creator -q
```

These use an in-memory SQLite database and a mocked producer. They do not connect
to the application's PostgreSQL database, Redis, or Kafka. PostgreSQL row-lock
semantics and delivery to a real broker require integration testing separately.
