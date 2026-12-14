import asyncio
import json
import logging
from typing import Optional
from aiokafka import AIOKafkaProducer
from app.core.config import get_settings
from app.domain.events import CalculationCompletedEvent

logger = logging.getLogger("wb.kafka.producer")
settings = get_settings()


class KafkaEventProducer:
    """
    Async Apache Kafka Producer adapter (Lab 5 — Producer Service).
    Publishes `CalculationCompletedEvent` JSON messages to `wb.calculations.events`
    partitioned by `nm_id`, with resilient non-blocking fallback if the broker
    is temporarily unavailable.
    """

    def __init__(self) -> None:
        self._producer: Optional[AIOKafkaProducer] = None
        self._lock = asyncio.Lock()
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected and self._producer is not None

    async def start(self) -> bool:
        if not settings.KAFKA_ENABLED:
            logger.info("Kafka producer disabled via KAFKA_ENABLED=false")
            return False

        async with self._lock:
            if self._connected and self._producer is not None:
                return True

            try:
                producer = AIOKafkaProducer(
                    bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                    client_id="wb-profit-api-producer",
                    acks="all",
                    request_timeout_ms=4000,
                    retry_backoff_ms=250,
                )
                await asyncio.wait_for(producer.start(), timeout=4.5)
                self._producer = producer
                self._connected = True
                logger.info(
                    "Connected Kafka producer to %s (topic=%s)",
                    settings.KAFKA_BOOTSTRAP_SERVERS,
                    settings.KAFKA_TOPIC_CALCULATIONS,
                )
                return True
            except Exception as exc:
                logger.warning(
                    "Kafka broker unreachable at %s (%s); producer running in resilient fallback mode",
                    settings.KAFKA_BOOTSTRAP_SERVERS,
                    exc,
                )
                self._producer = None
                self._connected = False
                return False

    async def publish_calculation_event(
        self,
        event: CalculationCompletedEvent,
    ) -> bool:
        if not settings.KAFKA_ENABLED:
            return False

        if not self.is_connected:
            started = await self.start()
            if not started:
                return False

        assert self._producer is not None
        try:
            key_bytes = str(event.nm_id).encode("utf-8")
            value_bytes = json.dumps(event.to_dict(), ensure_ascii=False).encode("utf-8")
            await asyncio.wait_for(
                self._producer.send_and_wait(
                    settings.KAFKA_TOPIC_CALCULATIONS,
                    value=value_bytes,
                    key=key_bytes,
                ),
                timeout=4.0,
            )
            logger.info(
                "Published event_id=%s for nm_id=%s to topic=%s",
                event.event_id,
                event.nm_id,
                settings.KAFKA_TOPIC_CALCULATIONS,
            )
            return True
        except Exception as exc:
            logger.warning(
                "Failed to publish event_id=%s to Kafka (%s); resetting connection",
                event.event_id,
                exc,
            )
            await self.stop()
            return False

    async def stop(self) -> None:
        async with self._lock:
            if self._producer is not None:
                try:
                    await self._producer.stop()
                except Exception:
                    pass
            self._producer = None
            self._connected = False


kafka_producer = KafkaEventProducer()
