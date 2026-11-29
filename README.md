# Muse Music Streaming

Muse is a web app for discovering and streaming music. Listeners can search for
tracks, albums, and artists, build playlists, like tracks, save albums, and
follow artists. Artists can upload releases and view their listening statistics
in the creator dashboard. Charts rank tracks, albums, and artists by day, week,
or month.

## Run with Docker

Install Docker with Compose v2.20 or later for support of `include`. To clone
the project with its frontend submodule, run:

```sh
git clone --recurse-submodules https://github.com/JordaniYOV/fullstack_musicplayer.git
cd fullstack_musicplayer
```

If you already have a clone and `frontend/` is empty, run
`git submodule update --init --recursive`. The pinned frontend commit must be
available from the frontend repository's remote.

From the project root, run:

```sh
docker compose up -d --build --wait
docker compose ps -a
```

| Service | Default address |
| --- | --- |
| Web app | [localhost:3000](http://localhost:3000/) |
| Swagger UI through Nginx | [localhost:3000/docs](http://localhost:3000/docs) |
| Swagger UI on the API port | [localhost:8000/docs](http://localhost:8000/docs) |
| PostgreSQL, Redis, and Kafka health | [localhost:8000/admin/health](http://localhost:8000/admin/health) |
| Kafka UI with the `dev` profile | [localhost:8080](http://localhost:8080/) |

Compose builds two local images. `muse-backend:local` includes Python, FastAPI,
Celery, Alembic, and FFmpeg for audio processing. The API, the migration
container, Celery Worker, and Celery Beat share this image.
`muse-frontend:local` builds the React app with Vite and serves it through
Nginx. Nginx also proxies API requests under the same origin as the app.

The API and Celery wait for Alembic to finish migrating PostgreSQL.
`Exited (0)` for the `migrate` service means the migration succeeded. A fresh
database starts with an empty catalog. Once you register, you can create
playlists. Uploading releases requires a creator profile. Users can apply from
the creator dashboard, and an administrator can approve applications through
the admin API. The first administrator account requires separate setup. Charts
populate as users listen, save albums, and follow artists.

The defaults are intended for local development. To change ports, the database
name, the PostgreSQL password, or the JWT signing key, copy `.env.example` to
`.env` in the project root and edit the values. To connect to an existing
database, set `ASYNC_DB_URL` to a URL such as
`postgresql+psycopg://user:password@host:5432/db`. The API, Celery, and Alembic
use the same URL. Compose binds published ports to `127.0.0.1`. Before exposing
the stack beyond localhost, configure TLS, secrets, and access to admin routes.

```sh
docker compose logs -f api celery-worker celery-beat
docker compose --profile dev up -d kafka-ui
docker compose --profile test up -d postgres_test
docker compose down
```

`docker compose down` stops the containers and keeps their volumes. Compose
uses different project names by default when run from the root or from
`backend/`, so the two commands use separate volumes. To reuse data from an
earlier Compose project, pass its name with `docker compose -p <project-name>`.

## How it works

```mermaid
flowchart LR
    Browser["React in the browser"] --> Nginx
    Nginx --> API["FastAPI"]
    API --> PG["PostgreSQL"]
    API --> Redis
    API --> Kafka
    Kafka --> Consumer["Kafka consumer in the API process"]
    Consumer --> PG
    Beat["Celery Beat"] --> Redis
    Redis --> Worker["Celery Worker"]
    Worker --> PG
    Worker --> Redis
```

- The browser fetches catalog data and audio over HTTP. React renders the
  interface, TanStack Query caches metadata, IndexedDB stores local data and
  queues play events, and a service worker caches media.
- FastAPI validates JWTs and serves the catalog, library, playlists, creator
  dashboard, and charts. PostgreSQL stores users, catalog metadata, audio
  variants, library relationships, activity events, and chart snapshots.
  Playlist listings and track lists use cursor pagination.
- The client submits play events in batches to `PUT /auth/charts/playevent`.
  The API normally publishes events to Kafka, and the consumer saves them to
  PostgreSQL. A unique event ID prevents duplicate inserts. If publishing fails,
  the API can save the event directly.
- Track likes, album saves, and artist follows update the user's library in
  PostgreSQL. Changes that feed the charts are recorded in the activity log.
  Track charts use plays, album charts rank saves minus removals, and artist
  charts rank follows minus unfollows.
- Celery Beat schedules chart refreshes. Redis serves as the Celery broker and
  caches chart results. Celery Worker calculates chart periods in UTC and
  saves the results to PostgreSQL. Charts for the current periods refresh
  hourly, and completed periods are recalculated after they close.

## Development

| Path | Contents |
| --- | --- |
| [backend/app](backend/app) | API routes, services, models, Kafka, and Celery |
| [backend/alembic](backend/alembic) | PostgreSQL migrations |
| `frontend/` | React, TypeScript, Vite, the music player, and browser storage |
| [backend/tests](backend/tests) | API, service, and load tests |

For frontend development, run the API in Docker and start Vite locally. Vite
uses `http://localhost:8000` for API requests by default. Set `VITE_API_BASE`
before starting Vite if you use a different API address or port.

```sh
docker compose up -d --build api celery-worker celery-beat
cd frontend
npm ci
npm run dev
npm test
```

To develop the API outside Docker, run `docker compose up -d postgres redis kafka`
from the project root. Then, from `backend/` with Python 3.11 and FFmpeg
installed, run:

```sh
python -m pip install -r requirements/app.txt
alembic upgrade head
uvicorn app.main:app --reload
```

The API and migrations read `ASYNC_DB_URL` from the environment or
`backend/.env`. See the [playlist tests](backend/tests/playlists/README.md)
and [Locust scenarios](backend/tests/performance/README.md) for instructions on
running them in isolation.
