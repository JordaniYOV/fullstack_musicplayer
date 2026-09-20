import asyncio
import json
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional
 
from aiokafka import AIOKafkaConsumer, ConsumerRecord
from aiokafka.errors import KafkaConnectionError, KafkaError
 
from app.core.config import settings
from app.core.kafka.topics import (
    TOPIC_PLAY_EVENTS,
    TOPIC_PLAY_EVENTS_DLQ,
    TOPIC_USER_LIKES,
)
from app.core.services.play_event_store import PermanentPlayEventError
from app.logging_config import get_logger

logger = get_logger("app.core.kafka.consumer", service="KafkaConsumerService")


@dataclass
class ConsumerMessage:
    """Normalised view of an AIOKafka ConsumerRecord passed to handlers."""
    topic: str
    partition: int
    offset: int
    key: Optional[bytes]
    value: bytes
    timestamp_ms: int
    headers: list[tuple[str, bytes]]
 
    @classmethod
    def from_record(cls, record: ConsumerRecord) -> "ConsumerMessage":
        return cls(
            topic=record.topic,
            partition=record.partition,
            offset=record.offset,
            key=record.key,
            value=record.value,
            timestamp_ms=record.timestamp,
            headers=list(record.headers or []),
        )
 
 
HandlerFn = Callable[[ConsumerMessage], Awaitable[None]]
 
# Tuning
CONSUMER_GROUP_ID = "muse-backend"
RECONNECT_DELAY_SECONDS = 5.0
MAX_RECONNECT_ATTEMPTS = 10
SESSION_TIMEOUT_MS = 30_000
HEARTBEAT_INTERVAL_MS = 3_000
TRANSIENT_RETRY_BASE_SECONDS = 0.5
TRANSIENT_RETRY_MAX_SECONDS = 30.0
MAX_IN_PLACE_HANDLER_RETRIES = 5
MAX_COMMIT_RETRIES = 3


class MissingKafkaHandlerError(RuntimeError):
    """Raised when a consumed topic has no handler registered."""


class RecordNotCommittedError(RuntimeError):
    """Force reconnect/redelivery when processing was not durably acknowledged."""


def qual_name(handler: HandlerFn) -> str:
    return getattr(handler, "__qualname__", getattr(handler, "__name__", repr(handler)))


def _retry_delay(attempt: int) -> float:
    exponent = min(max(attempt - 1, 0), 10)
    return min(
        TRANSIENT_RETRY_BASE_SECONDS * (2**exponent),
        TRANSIENT_RETRY_MAX_SECONDS,
    )

class KafkaConsumerService:
    """
    Manages an AIOKafkaConsumer and dispatches messages to registered handlers.
    """
 
    def __init__(
        self,
        bootstrap_servers: str | None = None,
        group_id: str = CONSUMER_GROUP_ID,
    ) -> None:
        self._servers = bootstrap_servers or settings.kafka_bootstrap_servers
        self._group_id = group_id
        self._consumer: AIOKafkaConsumer | None = None
        self._handlers: dict[str, HandlerFn] = {}
        self._running = False
 
    def register_handler(self, topic: str, handler: HandlerFn) -> None:
        """Register an async handler for messages from a specific topic."""
        self._handlers[topic] = handler
        logger.info(
            "kafka_handler_registered",
            extra={"topic": topic, "handler": qual_name(handler)},
        )
 
    @property
    def subscribed_topics(self) -> list[str]:
        return list(self._handlers.keys())
 
    async def start(self) -> None:
        """Create and start the AIOKafkaConsumer."""
        if not self._handlers:
            logger.warning("kafka_consumer_no_handlers — not starting consumer")
            return

        self._running = True
        if self._consumer is not None:
            return

        await asyncio.sleep(2)

        try:
            self._consumer = AIOKafkaConsumer(
                *self.subscribed_topics,
                bootstrap_servers=self._servers,
                group_id=self._group_id,
                enable_auto_commit=False,
                auto_offset_reset="earliest",
                session_timeout_ms=SESSION_TIMEOUT_MS,
                heartbeat_interval_ms=HEARTBEAT_INTERVAL_MS,
                fetch_max_bytes=1_048_576,   # 1 MB
                max_poll_records=100,
            )
            await self._consumer.start()
            logger.info(
                "kafka_consumer_started",
                extra={
                    "group_id": self._group_id,
                    "topics": self.subscribed_topics,
                    "bootstrap_servers": self._servers,
                },
            )
        except Exception as exc:
            logger.error(
                "kafka_consumer_start_failed",
                extra={"error": str(exc)},
                exc_info=True,
            )
            self._consumer = None
 
    async def stop(self) -> None:
        """Stop the consumer and release resources."""
        self._running = False
        await self._close_consumer()

    async def _close_consumer(self) -> None:
        """Close the broker connection without changing desired run state."""
        if self._consumer is not None:
            try:
                await self._consumer.stop()
                logger.info("kafka_consumer_stopped")
            except Exception as exc:
                logger.warning(
                    "kafka_consumer_stop_error",
                    extra={"error": str(exc)},
                )
            finally:
                self._consumer = None
 
    async def consume_loop(self) -> None:
        """
        Main consumption loop.  Run as an asyncio.Task.
 
        Polls messages, dispatches to handlers, commits offsets.
        On KafkaConnectionError it sleeps and retries up to MAX_RECONNECT_ATTEMPTS
        before giving up (the application will restart from supervisor/k8s).
        """
        reconnect_attempts = 0
 
        while self._running:
            if self._consumer is None:
                if reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
                    logger.critical(
                        "kafka_consumer_gave_up",
                        extra={"max_attempts": MAX_RECONNECT_ATTEMPTS},
                    )
                    return
                reconnect_attempts += 1
                logger.warning(
                    "kafka_consumer_reconnecting",
                    extra={
                        "attempt": reconnect_attempts,
                        "delay_s": RECONNECT_DELAY_SECONDS,
                    },
                )
                await asyncio.sleep(RECONNECT_DELAY_SECONDS)
                await self.start()
                continue
 
            try:
                async for record in self._consumer:
                    if not self._running:
                        break
                    await self._dispatch(record)
                    reconnect_attempts = 0  # reset on successful poll
 
            except asyncio.CancelledError:
                logger.info("kafka_consumer_loop_cancelled")
                raise
 
            except KafkaConnectionError as exc:
                logger.error(
                    "kafka_consumer_connection_lost",
                    extra={"error": str(exc), "reconnect_attempt": reconnect_attempts},
                )
                await self._close_consumer()

            except MissingKafkaHandlerError as exc:
                logger.critical(
                    "kafka_consumer_missing_handler",
                    extra={"error": str(exc)},
                )
                return

            except RecordNotCommittedError as exc:
                logger.warning(
                    "kafka_record_will_be_redelivered",
                    extra={"error": str(exc)},
                )
                await self._close_consumer()
 
            except KafkaError as exc:
                logger.error(
                    "kafka_consumer_kafka_error",
                    extra={"error_type": type(exc).__name__, "error": str(exc)},
                    exc_info=True,
                )
                await asyncio.sleep(1.0)
 
            except Exception as exc:
                logger.critical(
                    "kafka_consumer_unexpected_error",
                    extra={"error_type": type(exc).__name__, "error": str(exc)},
                    exc_info=True,
                )
                # Rejoin from the last confirmed group offset. Continuing this
                # iterator could let a later commit skip the failed record.
                await self._close_consumer()
                await asyncio.sleep(1.0)
 
    # Internal dispatch
    async def _dispatch(self, record: ConsumerRecord) -> None:
        """
        Process one record without allowing a later offset to skip over it.

        Transient failures retry this same record with bounded exponential
        backoff. Permanent failures are committed only after the DLQ publish is
        acknowledged. Cancellation always propagates without a commit.
        """
        msg = ConsumerMessage.from_record(record)
        handler = self._handlers.get(msg.topic)
 
        if handler is None:
            logger.error(
                "kafka_no_handler_for_topic",
                extra={"topic": msg.topic, "partition": msg.partition, "offset": msg.offset},
            )
            raise MissingKafkaHandlerError(
                f"no handler registered for consumed topic {msg.topic}"
            )

        attempt = 0
        while True:
            t0 = time.monotonic()
            try:
                await handler(msg)
            except asyncio.CancelledError:
                raise
            except PermanentPlayEventError as exc:
                latency_ms = (time.monotonic() - t0) * 1000
                logger.error(
                    "kafka_handler_permanent_failure",
                    extra={
                        "topic": msg.topic,
                        "partition": msg.partition,
                        "offset": msg.offset,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "latency_ms": round(latency_ms, 2),
                        "handler": qual_name(handler),
                    },
                )
                await self._forward_to_dlq_until_confirmed(msg, exc)
                await self._commit_until_confirmed(record)
                return
            except Exception as exc:
                attempt += 1
                latency_ms = (time.monotonic() - t0) * 1000
                delay = _retry_delay(attempt)
                logger.error(
                    "kafka_handler_transient_failure",
                    extra={
                        "topic": msg.topic,
                        "partition": msg.partition,
                        "offset": msg.offset,
                        "attempt": attempt,
                        "retry_in_seconds": delay,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "latency_ms": round(latency_ms, 2),
                        "handler": qual_name(handler),
                    },
                    exc_info=True,
                )
                if attempt >= MAX_IN_PLACE_HANDLER_RETRIES:
                    raise RecordNotCommittedError(
                        "transient handler failure exhausted in-place retries"
                    ) from exc
                await asyncio.sleep(delay)
                continue

            latency_ms = (time.monotonic() - t0) * 1000
            logger.info(
                "kafka_message_handled",
                extra={
                    "topic": msg.topic,
                    "partition": msg.partition,
                    "offset": msg.offset,
                    "latency_ms": round(latency_ms, 2),
                    "handler": qual_name(handler),
                },
            )
            await self._commit_until_confirmed(record)
            return

    async def _commit_until_confirmed(self, record: ConsumerRecord) -> None:
        attempt = 0
        while True:
            try:
                await self._commit(record)
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                attempt += 1
                delay = _retry_delay(attempt)
                logger.warning(
                    "kafka_commit_retry",
                    extra={
                        "topic": record.topic,
                        "partition": record.partition,
                        "offset": record.offset,
                        "attempt": attempt,
                        "retry_in_seconds": delay,
                        "error": str(exc),
                    },
                )
                if attempt >= MAX_COMMIT_RETRIES:
                    raise RecordNotCommittedError(
                        "offset commit was not confirmed; reconnect required"
                    ) from exc
                await asyncio.sleep(delay)
 
    async def _commit(self, record: ConsumerRecord) -> None:
        """Commit offset for a single record."""
        if self._consumer is None:
            raise RecordNotCommittedError(
                "cannot confirm offset commit without an active consumer"
            )
        try:
            from aiokafka import TopicPartition
            tp = TopicPartition(record.topic, record.partition)
            await self._consumer.commit({tp: record.offset + 1})
        except Exception as exc:
            logger.warning(
                "kafka_commit_failed",
                extra={
                    "topic": record.topic,
                    "partition": record.partition,
                    "offset": record.offset,
                    "error": str(exc),
                },
            )
            raise
 
    async def _forward_to_dlq_until_confirmed(
        self,
        msg: ConsumerMessage,
        error: Exception,
    ) -> None:
        attempt = 0
        while True:
            try:
                delivered = await self._forward_to_dlq(msg, error)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "kafka_dlq_unexpected_error",
                    extra={
                        "topic": msg.topic,
                        "partition": msg.partition,
                        "offset": msg.offset,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    },
                    exc_info=True,
                )
                delivered = False

            if delivered:
                return
            attempt += 1
            delay = _retry_delay(attempt)
            logger.warning(
                "kafka_dlq_retry",
                extra={
                    "topic": msg.topic,
                    "partition": msg.partition,
                    "offset": msg.offset,
                    "attempt": attempt,
                    "retry_in_seconds": delay,
                },
            )
            await asyncio.sleep(delay)

    async def _forward_to_dlq(self, msg: ConsumerMessage, error: Exception) -> bool:
        """Return True only when the failed record is confirmed in the DLQ."""
        # Import here to avoid circular: consumer → producer
        from app.core.kafka.producer import kafka_producer
 
        dlq_topic_map = {
            TOPIC_PLAY_EVENTS: TOPIC_PLAY_EVENTS_DLQ,
            TOPIC_USER_LIKES: f"{TOPIC_USER_LIKES}.dlq",
        }
        dlq_topic = dlq_topic_map.get(msg.topic)
        if dlq_topic is None or kafka_producer is None:
            logger.warning(
                "kafka_dlq_skip",
                extra={"topic": msg.topic, "has_producer": kafka_producer is not None},
            )
            return False
 
        dlq_payload = json.dumps({
            "original_topic": msg.topic,
            "original_partition": msg.partition,
            "original_offset": msg.offset,
            "original_key": msg.key.decode(errors="replace") if msg.key else None,
            "raw_value": msg.value.hex(),
            "error_type": type(error).__name__,
            "error_message": str(error),
            "failed_at": time.time(),
        }).encode()
 
        delivered = await kafka_producer.send(
            topic=dlq_topic,
            value=dlq_payload,
            key=msg.key,
        )
        if not delivered:
            logger.error(
                "kafka_message_dlq_failed",
                extra={
                    "original_topic": msg.topic,
                    "dlq_topic": dlq_topic,
                    "partition": msg.partition,
                    "offset": msg.offset,
                },
            )
            return False

        logger.info(
            "kafka_message_dlq_forwarded",
            extra={
                "original_topic": msg.topic,
                "dlq_topic": dlq_topic,
                "partition": msg.partition,
                "offset": msg.offset,
            },
        )
        return True
 
    # Health
    @property
    def is_healthy(self) -> bool:
        return self._consumer is not None and self._running
 
 
#Module-level singleton
kafka_consumer_service: Optional[KafkaConsumerService] = None
