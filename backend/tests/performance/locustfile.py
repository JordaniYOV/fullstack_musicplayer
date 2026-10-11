"""Run from backend: locust -f tests/performance/locustfile.py --host http://localhost:8000"""

import sys
import logging
import random
from pathlib import Path

from locust import HttpUser, between, events, task
from locust.exception import StopUser
from locust.runners import MasterRunner

# Locust loads this file as a standalone module, not as a package.
BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from tests.performance.db import load_creators, load_tracks, production_db_session
from tests.performance.utils import generate_play_batch_payload, generate_user_profile  


@events.init_command_line_parser.add_listener
def add_options(parser, **kwargs):
    parser.add_argument(
        "--play-batch-size",
        type=int,
        choices=range(1, 101),
        default=10,
        help="Play events per request (1-100)",
    )
    parser.add_argument(
        "--track-limit",
        type=int,
        default=10_000,
        help="Maximum tracks loaded from the configured database",
    )
    parser.add_argument(
        "--creator-limit",
        type=int,
        default=10_000,
        help="Maximum creators loaded for follow/unfollow tasks",
    )
    parser.add_argument(
        "--api-prefix", default="", help="Optional reverse-proxy prefix, e.g. /api"
    )


@events.test_start.add_listener
def prepare_tracks(environment, **kwargs):
    if isinstance(environment.runner, MasterRunner):
        return
    # Once per worker/run, never once per user/request.
    environment.performance_tracks = ()
    environment.performance_creators = ()
    try:
        with production_db_session() as session:
            environment.performance_tracks = load_tracks(
                session, environment.parsed_options.track_limit
            )
            environment.performance_creators = load_creators(
                session, environment.parsed_options.creator_limit
            )
        if not environment.performance_creators:
            logging.getLogger(__name__).warning("No creators found; follow/unfollow tasks will be skipped")
    except Exception:
        environment.performance_tracks = ()
        environment.performance_creators = ()
        logging.getLogger(__name__).exception("Cannot prepare the performance catalogs")
        environment.process_exit_code = 1
        environment.runner.quit()


class TestUser(HttpUser):
    wait_time = between(1, 3)

    def endpoint(self, path):
        return self.environment.parsed_options.api_prefix.rstrip("/") + path

    def on_start(self):
        self.tracks = getattr(self.environment, "performance_tracks", ())
        self.creators = getattr(self.environment, "performance_creators", ())
        self.followed_creators = set()
        if not self.tracks:
            raise StopUser("Track catalog was not loaded")
        self.payload = generate_user_profile()
        with self.client.post(
            self.endpoint("/signup"), json=self.payload, catch_response=True
        ) as response:
            if response.status_code != 201:
                response.failure(f"Signup failed: HTTP {response.status_code}")
                raise StopUser()
        self.login()

    def login(self):
        with self.client.post(
            self.endpoint("/auth/login/access-token"),
            data={
                "username": self.payload["email"],
                "password": self.payload["password"],
            },
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure(f"Login failed: HTTP {response.status_code}")
                raise StopUser()
            try:
                token = response.json()["access_token"]
                if not isinstance(token, str) or not token:
                    raise ValueError("Empty access token")
            except (ValueError, KeyError, TypeError):
                response.failure("Login response has no valid access_token")
                raise StopUser()
            self.client.headers["Authorization"] = f"Bearer {token}"

    @task(3)
    def send_play_batch(self):
        payload = generate_play_batch_payload(
            self.tracks, self.environment.parsed_options.play_batch_size
        )
        expired_token = False
        with self.client.put(
            self.endpoint("/auth/charts/playevent"),
            json=payload,
            catch_response=True,
            name=self.endpoint("/auth/charts/playevent"),
        ) as response:
            if response.status_code != 202:
                response.failure(f"Play batch failed: HTTP {response.status_code}")
                expired_token = response.status_code in (401, 403)
            else:
                try:
                    results = response.json()["results"]
                    expected = {
                        (event["event_id"], event["track_id"])
                        for event in payload["events"]
                    }
                    actual = {
                        (result["event_id"], result["track_id"]) for result in results
                    }
                    if len(results) != len(payload["events"]) or actual != expected:
                        response.failure(
                            "Batch response does not match submitted events"
                        )
                    elif any(
                        result["status"] not in {"queued", "persisted", "duplicate"}
                        for result in results
                    ):
                        response.failure("Batch contains failed or rejected events")
                except (ValueError, KeyError, TypeError):
                    response.failure("Invalid batch response")
        if expired_token:
            self.login()

    @task
    def follow_creator(self):
        available = [creator for creator in self.creators if creator not in self.followed_creators]
        if available:
            self._change_follow(random.choice(available), follow=True)

    @task
    def unfollow_creator(self):
        if self.followed_creators:
            self._change_follow(random.choice(tuple(self.followed_creators)), follow=False)

    def _change_follow(self, creator_id, *, follow):
        path = f"/auth/me/creators/{creator_id}/follow"
        method = self.client.post if follow else self.client.delete
        action = "Follow" if follow else "Unfollow"
        expired_token = False
        with method(
            self.endpoint(path),
            catch_response=True,
            name=self.endpoint("/auth/me/creators/[creator_id]/follow"),
        ) as response:
            # Resynchronize after a previous request committed but its response was lost.
            expected = (200, 409) if follow else (200, 404)
            if response.status_code in expected:
                response.success()
                if follow:
                    self.followed_creators.add(creator_id)
                else:
                    self.followed_creators.discard(creator_id)
            else:
                response.failure(f"{action} failed: HTTP {response.status_code}")
                expired_token = response.status_code in (401, 403)
        if expired_token:
            self.login()
