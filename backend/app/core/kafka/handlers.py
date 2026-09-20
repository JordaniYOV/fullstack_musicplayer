import asyncio

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
 
from app.logging_config import get_logger
from app.core.kafka.consumer import ConsumerMessage
from app.core.kafka.schemas import PlayEventMessage
from app.core.db import async_engine
from app.core.redis.redis import get_async_redis
from app.core.services.play_event_recount import maybe_trigger_recount
from app.core.services.play_event_store import (
    PermanentPlayEventError,
    PlayEventStore,
)
 
logger = get_logger("app.core.kafka.handlers")
 
_async_session_factory = async_sessionmaker(
    async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)
 
 
async def handle_play_event(msg: ConsumerMessage) -> None:
    """
    Consume a message from the play-events topic.
 
    Malformed or permanently invalid records raise PermanentPlayEventError so
    the consumer can route them to the DLQ. Database/infrastructure failures
    propagate unchanged and are retried without committing the Kafka offset.
    """
    try:
        event_msg = PlayEventMessage.from_bytes(msg.value)
    except (ValidationError, ValueError, UnicodeDecodeError) as exc:
        logger.error(
            "play_event_deserialise_failed",
            extra={
                "topic": msg.topic,
                "partition": msg.partition,
                "offset": msg.offset,
                "error": str(exc),
                "raw_length": len(msg.value),
            },
        )
        raise PermanentPlayEventError("invalid play event message") from exc
 
    logger.info(
        "play_event_consumed",
        extra={
            "event_id": event_msg.event_id,
            "track_id": event_msg.track_id,
            "user_id": event_msg.user_id,
            "partition": msg.partition,
            "offset": msg.offset,
        },
    )
 
    async with _async_session_factory() as session:
        inserted = await PlayEventStore(session).persist_once(event_msg)
        if inserted:
            logger.info(
                "play_event_persisted",
                extra={
                    "event_id": event_msg.event_id,
                    "track_id": event_msg.track_id,
                },
            )
            try:
                redis = await get_async_redis()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "play_event_recount_redis_unavailable",
                    extra={
                        "event_id": str(event_msg.event_id),
                        "track_id": str(event_msg.track_id),
                        "error": str(exc),
                    },
                )
            else:
                await maybe_trigger_recount(redis, event_msg.track_id, event_msg.played_at)
        else:
            logger.info(
                "play_event_duplicate_skipped",
                extra={"event_id": event_msg.event_id},
            )
