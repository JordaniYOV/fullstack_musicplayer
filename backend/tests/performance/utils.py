from dataclasses import dataclass
from datetime import datetime, timezone
import random
from collections.abc import Sequence
from uuid import UUID, uuid4


@dataclass(frozen=True)
class TrackData:
    id: UUID
    duration_sec: int


def generate_user_profile():
    number = uuid4().hex

    user_payload = {
        "email": f"test{number}@gmail.com",
        "password": "12341234",
        "username": f"user{number}",
    }

    return user_payload


def generate_play_event_payload(tracks: Sequence[TrackData]) -> dict:
    """Generate a JSON-ready event for a random track from the real catalog."""
    if not tracks:
        raise ValueError("No tracks available for play events")
    track = random.choice(tracks)
    if track.duration_sec < 1:
        raise ValueError("Track duration must be positive")
    duration = random.randint(1, min(track.duration_sec, 14_400))
    return {
        "event_id": str(uuid4()),
        "track_id": str(track.id),
        "duration_listened": duration,
        "completed": duration == track.duration_sec,
        "played_at": datetime.now(timezone.utc).isoformat(),
    }


def generate_play_batch_payload(
    tracks: Sequence[TrackData], batch_size: int = 10
) -> dict:
    if not 1 <= batch_size <= 100:
        raise ValueError("Batch size must be between 1 and 100")
    return {"events": [generate_play_event_payload(tracks) for _ in range(batch_size)]}
