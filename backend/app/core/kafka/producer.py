import asyncio
import time
from dataclasses import dataclass
from typing import Sequence

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaConnectionError, KafkaTimeoutError

from app.core.config import settings
from app.logging_config import get_logger

logger = get_logger("app.core.kafka.producer", service="KafkaProducerService")

MAX_RETRIES: int = 3
BASE_RETRY_DELAY: float = 0.2
CIRCUIT_OPEN_THRESHOLD: int = 10
CIRCUIT_RESET_SECONDS: float = 30.0
SEND_ATTEMPT_TIMEOUT_SECONDS: float = 12.0
SEND_RECORD_DEADLINE_SECONDS: float = 10.0
PRODUCER_START_TIMEOUT_SECONDS: float = 5.0
PRODUCER_RESTART_COOLDOWN_SECONDS: float = 5.0
PRODUCER_STOP_TIMEOUT_SECONDS: float = 10.0
PRODUCER_CLEANUP_TIMEOUT_SECONDS: float = 2.0

@dataclass(frozen=True, slots=True)
class KafkaRecord:
    value: bytes
    key: bytes | None = None
    headers: list[tuple[str, bytes]] | None = None

class KafkaProducerService:
    """
    Async Kafka producer with retry, circuit breaker, and DLQ support.
     Usage (in lifespan):
        producer = KafkaProducerService()
        await producer.start()
        app.state.kafka_producer = producer
        yield
        await producer.stop()
 
    Usage (in a service):
        await producer.send(topic="play-events", value=msg.to_bytes(), key=b"track-id")
    """

    def __init__(
            self,
            bootstrap_servers: str | None = None,
    ):
        self._servers = bootstrap_servers or settings.kafka_bootstrap_servers
        self._producer: AIOKafkaProducer | None = None

        self._consecutive_failures: int = 0
        self._circuit_opened_at: float | None = None
        self._start_lock = asyncio.Lock()
        self._next_start_attempt_at: float = 0.0
        self._stopping = False

    async def start(self) -> None:
        async with self._start_lock:
            self._stopping = False
            await self._start_locked()

    async def _start_locked(self) -> bool:
        if self._producer is not None:
            return True

        candidate: AIOKafkaProducer | None = None
        try:
            candidate = AIOKafkaProducer(
                bootstrap_servers=self._servers,
                acks="all",
                enable_idempotence=True,
                linger_ms=5,
                request_timeout_ms=10_000,
                max_batch_size=32768,
                compression_type="gzip",
                value_serializer=None,
                key_serializer=None,
            )
            await asyncio.wait_for(
                candidate.start(),
                timeout=PRODUCER_START_TIMEOUT_SECONDS,
            )
            self._producer = candidate
            self._next_start_attempt_at = 0.0
            logger.info(
                "kafka_producer_started",
                extra={"bootstrap_servers": self._servers},
            )
            return True
        except asyncio.CancelledError:
            if candidate is not None:
                await self._close_candidate(candidate)
            raise
        except Exception as exc:
            self._producer = None
            self._next_start_attempt_at = (
                time.monotonic() + PRODUCER_RESTART_COOLDOWN_SECONDS
            )
            logger.error(
                "kafka_producer_start_failed",
                exc_info=True,
                extra={"error": str(exc)},
            )
            if candidate is not None:
                await self._close_candidate(candidate)
            return False

    async def _ensure_started(self) -> bool:
        if self._producer is not None:
            return True
        if self._stopping or time.monotonic() < self._next_start_attempt_at:
            return False

        async with self._start_lock:
            if self._producer is not None:
                return True
            if self._stopping or time.monotonic() < self._next_start_attempt_at:
                return False
            return await self._start_locked()

    @staticmethod
    async def _close_candidate(candidate: AIOKafkaProducer) -> None:
        try:
            await asyncio.wait_for(
                candidate.stop(),
                timeout=PRODUCER_CLEANUP_TIMEOUT_SECONDS,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "kafka_producer_cleanup_error",
                extra={"error": str(exc)},
            )

    async def stop(self) -> None:
        """Flush pending messages and close the producer."""
        async with self._start_lock:
            self._stopping = True
            producer = self._producer
            self._producer = None
            if producer is None:
                return
            try:
                await asyncio.wait_for(
                    producer.stop(),
                    timeout=PRODUCER_STOP_TIMEOUT_SECONDS,
                )
                logger.info("kafka_producer_stopped")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "kafka_producer_stop_error",
                    extra={"error": str(exc)},
                )
 
    # Public send API
    async def send(
        self,
        topic: str,
        value: bytes,
        key: bytes | None = None,
        headers: list[tuple[str, bytes]] | None = None,
    ) -> bool:
        """
        Send a message to a Kafka topic.
 
        Returns True if the primary-topic acknowledgement was received; False
        means the caller must treat delivery as unconfirmed.  A producer cannot
        classify a temporary broker failure as poison data, so it never sends a
        failed primary record to a DLQ.  Permanent consumer failures own DLQ
        forwarding and the associated offset decision.
        """
        if self._producer is None and not await self._ensure_started():
            logger.warning(
                "kafka_send_skipped_no_producer",
                extra={"topic": topic},
            )
            return False
 
        # Circuit breaker: open?
        if self.is_circuit_open():
            logger.warning(
                "kafka_circuit_open_drop",
                extra={"topic": topic},
            )
            return False
 
        #Retry loop
        last_exc: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            t0 = time.monotonic()
            try:
                record_metadata = await asyncio.wait_for(
                    self._producer.send_and_wait(
                        topic,
                        value=value,
                        key=key,
                        headers=headers or [],
                    ),
                    timeout=SEND_ATTEMPT_TIMEOUT_SECONDS,
                )
                latency_ms = (time.monotonic() - t0) * 1000
                self.reset_circuit()
                logger.info(
                    "kafka_message_produced",
                    extra={
                        "topic": topic,
                        "partition": record_metadata.partition,
                        "offset": record_metadata.offset,
                        "latency_ms": round(latency_ms, 2),
                        "attempt": attempt,
                        "key": key.decode() if key else None,
                    },
                )
                return True
 
            except asyncio.CancelledError:
                raise

            except (KafkaConnectionError, KafkaTimeoutError, TimeoutError) as exc:
                last_exc = exc
                latency_ms = (time.monotonic() - t0) * 1000
                logger.warning(
                    "kafka_send_retryable_error",
                    extra={
                        "topic": topic,
                        "attempt": attempt,
                        "max_retries": MAX_RETRIES,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "latency_ms": round(latency_ms, 2),
                    },
                )
                if attempt < MAX_RETRIES:
                    delay = BASE_RETRY_DELAY * (2 ** (attempt - 1))
                    await asyncio.sleep(delay)
 
            except Exception as exc:
               
                last_exc = exc
                logger.error(
                    "kafka_send_fatal_error",
                    extra={
                        "topic": topic,
                        "attempt": attempt,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    },
                    exc_info=True,
                )
                break   
 
        # All retries exhausted
        self.record_failure()
        logger.error(
            "kafka_send_failed_all_retries",
            extra={
                "topic": topic,
                "max_retries": MAX_RETRIES,
                "error": str(last_exc),
                "circuit_failures": self._consecutive_failures,
            },
        )
        return False

    async def send_many(
        self,
        topic: str,
        messages: Sequence[KafkaRecord],
        *,
        max_concurrency: int = 8,
    ) -> list[bool]:
        """Send records with bounded concurrency and ordered results.

        A result is ``True`` only when the corresponding primary-topic send
        was acknowledged. Any producer-side DLQ attempt remains best-effort
        and never turns a failed primary send into success.
        """
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")

        records = list(messages)
        if not records:
            return []

        semaphore = asyncio.Semaphore(max_concurrency)

        async def send_one(record: KafkaRecord) -> bool:
            async with semaphore:
                try:
                    return await asyncio.wait_for(
                        self.send(
                            topic,
                            value=record.value,
                            key=record.key,
                            headers=record.headers,
                        ),
                        timeout=SEND_RECORD_DEADLINE_SECONDS,
                    )
                except asyncio.CancelledError:
                    raise
                except TimeoutError:
                    logger.error(
                        "kafka_record_deadline_exceeded",
                        extra={
                            "topic": topic,
                            "deadline_seconds": SEND_RECORD_DEADLINE_SECONDS,
                        },
                    )
                    return False

        tasks = [asyncio.create_task(send_one(record)) for record in records]
        try:
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

        results: list[bool] = []
        for index, outcome in enumerate(outcomes):
            if isinstance(outcome, asyncio.CancelledError):
                # A cancelled record means the batch operation was cancelled;
                # never misreport it as an ordinary delivery failure.
                raise outcome
            if isinstance(outcome, BaseException):
                logger.error(
                    "kafka_batch_record_unexpected_error",
                    extra={
                        "topic": topic,
                        "record_index": index,
                        "error_type": type(outcome).__name__,
                        "error": str(outcome),
                    },
                    exc_info=(type(outcome), outcome, outcome.__traceback__),
                )
                results.append(False)
            else:
                results.append(outcome is True)
        return results
 
    # Circuit breaker helpers
    def is_circuit_open(self) -> bool:
        if self._circuit_opened_at is None:
            return False
        elapsed = time.monotonic() - self._circuit_opened_at
        if elapsed >= CIRCUIT_RESET_SECONDS:
            logger.info("kafka_circuit_half_open")
            self._circuit_opened_at = None
            return False
        return True
 
    def record_failure(self) -> None:
        self._consecutive_failures += 1
        if (
            self._consecutive_failures >= CIRCUIT_OPEN_THRESHOLD
            and self._circuit_opened_at is None
        ):
            self._circuit_opened_at = time.monotonic()
            logger.error(
                "kafka_circuit_opened",
                extra={
                    "consecutive_failures": self._consecutive_failures,
                    "reset_in_seconds": CIRCUIT_RESET_SECONDS,
                },
            )
 
    def reset_circuit(self) -> None:
        if self._consecutive_failures > 0:
            logger.info(
                "kafka_circuit_reset",
                extra={"previous_failures": self._consecutive_failures},
            )
        self._consecutive_failures = 0
        self._circuit_opened_at = None

    # Health
    @property
    def is_healthy(self) -> bool:
        """True if the producer is running and the circuit is closed."""
        return self._producer is not None and not self.is_circuit_open()
 
kafka_producer: KafkaProducerService = None
