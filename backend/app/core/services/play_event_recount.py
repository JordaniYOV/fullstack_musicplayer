"""Best-effort freshness signal for daily play aggregation."""

import asyncio
from datetime import datetime
import uuid

from redis import asyncio as aioredis

from app.core.kafka.schemas import normalize_utc_naive
from app.logging_config import get_logger


logger = get_logger("app.service.play_event_recount", service="PlayEventRecount")

RECOUNT_THRESHOLD = 50
RECOUNT_KEY_TTL_SECONDS = 90_000
RECOUNT_SIGNAL_TIMEOUT_SECONDS = 2.0


async def maybe_trigger_recount(
    redis: aioredis.Redis | None,
    track_id: uuid.UUID,
    played_at: datetime,
) -> None:
    """Increment the daily signal and enqueue aggregation at each threshold.

    This hook runs only after durable play-event persistence. Redis and Celery
    are freshness mechanisms rather than durable storage, so their failures
    are logged and do not fail Kafka handling or the synchronous DB fallback.
    """
    if redis is None:
        return

    day = normalize_utc_naive(played_at).date().isoformat()
    counter_key = f"play_counter:{track_id}:{day}"

    async def signal() -> None:
        count = await redis.incr(counter_key)
        if count == 1:
            await redis.expire(counter_key, RECOUNT_KEY_TTL_SECONDS)

        if count % RECOUNT_THRESHOLD == 0:
            from app.tasks.update_popular_tracks import aggregate_daily_task

            await asyncio.to_thread(
                aggregate_daily_task.apply_async,
                kwargs={"target_date_str": day},
                queue="aggregation",
                countdown=5,
            )
            logger.info(
                "play_event_recount_triggered",
                extra={
                    "track_id": str(track_id),
                    "day": day,
                    "count": count,
                },
            )

    try:
        await asyncio.wait_for(signal(), timeout=RECOUNT_SIGNAL_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning(
            "play_event_recount_signal_failed",
            extra={
                "track_id": str(track_id),
                "day": day,
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            exc_info=True,
        )
