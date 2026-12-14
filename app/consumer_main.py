"""
Dedicated Apache Kafka Consumer Microservice (`wb-consumer` — Lab 5).

Responsibilities:
1. Subscribes to Kafka topic `wb.calculations.events` in consumer group `wb-profit-analytics-group`.
2. Deserializes `CalculationCompletedEvent` messages emitted by `wb-api` Producer replicas.
3. Executes `ProcessCalculationEventUseCase` (`PriceRiskAnalyzer` + PostgreSQL `wb_price_alerts` + Redis snapshot).
4. Commits Kafka offsets manually only after successful idempotent persistence.
5. Exposes lightweight `/health` and `/metrics` HTTP endpoints on port 8001 for Kubernetes/Docker probes.
"""

import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import json
import logging
import os
from typing import Any, AsyncGenerator, Optional
from aiokafka import AIOKafkaConsumer
from fastapi import FastAPI
import uvicorn
from app.application.use_cases import ProcessCalculationEventUseCase
from app.core.config import get_settings
from app.domain.events import CalculationCompletedEvent
from app.infrastructure.database import AsyncSessionLocal, Base, engine
from app.infrastructure.redis_cache import redis_cache

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("wb.kafka.consumer")
settings = get_settings()


class ConsumerRuntimeState:
    def __init__(self) -> None:
        self.kafka_connected: bool = False
        self.messages_processed: int = 0
        self.messages_failed: int = 0
        self.last_event_id: Optional[str] = None
        self.last_alert_code: Optional[str] = None
        self.last_processed_at: Optional[str] = None
        self.started_at: str = datetime.now(timezone.utc).isoformat()
        self.container_id: str = os.getenv("HOSTNAME", "wb-consumer-local")


runtime_state = ConsumerRuntimeState()


async def handle_raw_kafka_message(raw_value: bytes) -> None:
    payload: dict[str, Any] = json.loads(raw_value.decode("utf-8"))
    event = CalculationCompletedEvent.from_dict(payload)
    async with AsyncSessionLocal() as session:
        use_case = ProcessCalculationEventUseCase(
            db_session=session,
            cache=redis_cache,
            consumer_container=runtime_state.container_id,
        )
        alert = await use_case.execute(event)
        runtime_state.messages_processed += 1
        runtime_state.last_event_id = alert.event_id
        runtime_state.last_alert_code = alert.alert_code
        runtime_state.last_processed_at = datetime.now(timezone.utc).isoformat()
        logger.info(
            "Processed event_id=%s | nm_id=%s | alert=%s (%s) | delta=+%.2f RUB",
            alert.event_id,
            alert.nm_id,
            alert.alert_code,
            alert.severity,
            alert.recommended_price_delta_rub,
        )


async def consume_loop(stop_event: asyncio.Event) -> None:
    backoff_seconds = 2.0
    while not stop_event.is_set():
        consumer = AIOKafkaConsumer(
            settings.KAFKA_TOPIC_CALCULATIONS,
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            group_id=settings.KAFKA_CONSUMER_GROUP,
            client_id=f"wb-consumer-{runtime_state.container_id}",
            auto_offset_reset="earliest",
            enable_auto_commit=False,
        )
        try:
            logger.info(
                "Connecting Kafka consumer to %s (topic=%s, group=%s) ...",
                settings.KAFKA_BOOTSTRAP_SERVERS,
                settings.KAFKA_TOPIC_CALCULATIONS,
                settings.KAFKA_CONSUMER_GROUP,
            )
            await consumer.start()
            runtime_state.kafka_connected = True
            backoff_seconds = 2.0
            logger.info("Kafka consumer subscribed and ready for messages.")

            async for msg in consumer:
                if stop_event.is_set():
                    break
                try:
                    await handle_raw_kafka_message(msg.value)
                    await consumer.commit()
                except Exception as proc_exc:
                    runtime_state.messages_failed += 1
                    logger.exception(
                        "Error processing Kafka message at offset=%s: %s",
                        msg.offset,
                        proc_exc,
                    )
        except asyncio.CancelledError:
            break
        except Exception as conn_exc:
            runtime_state.kafka_connected = False
            logger.warning(
                "Kafka consumer connection interrupted (%s); retrying in %.1fs ...",
                conn_exc,
                backoff_seconds,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=backoff_seconds)
            except asyncio.TimeoutError:
                backoff_seconds = min(backoff_seconds * 1.5, 15.0)
        finally:
            runtime_state.kafka_connected = False
            with suppress(Exception):
                await consumer.stop()


@asynccontextmanager
async def consumer_lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    stop_event = asyncio.Event()
    worker_task: Optional[asyncio.Task[None]] = None
    if settings.KAFKA_ENABLED:
        worker_task = asyncio.create_task(consume_loop(stop_event))

    yield

    stop_event.set()
    if worker_task is not None:
        worker_task.cancel()
        with suppress(asyncio.CancelledError):
            await worker_task
    await redis_cache.close()
    await engine.dispose()


consumer_app = FastAPI(
    title="WB-Profit-Engine Kafka Consumer Service",
    version="2.0.0",
    lifespan=consumer_lifespan,
)


@consumer_app.get("/health", tags=["Consumer Health"])
async def consumer_health() -> dict[str, Any]:
    redis_ok = await redis_cache.ping()
    return {
        "status": "healthy",
        "service": "wb-analytics-consumer",
        "kafka_connected": runtime_state.kafka_connected,
        "redis_connected": redis_ok,
        "topic": settings.KAFKA_TOPIC_CALCULATIONS,
        "consumer_group": settings.KAFKA_CONSUMER_GROUP,
        "messages_processed": runtime_state.messages_processed,
        "consumer_container": runtime_state.container_id,
    }


@consumer_app.get("/metrics", tags=["Consumer Telemetry"])
async def consumer_metrics() -> dict[str, Any]:
    return {
        "service": "wb-analytics-consumer",
        "started_at": runtime_state.started_at,
        "kafka_connected": runtime_state.kafka_connected,
        "messages_processed": runtime_state.messages_processed,
        "messages_failed": runtime_state.messages_failed,
        "last_event_id": runtime_state.last_event_id,
        "last_alert_code": runtime_state.last_alert_code,
        "last_processed_at": runtime_state.last_processed_at,
        "consumer_container": runtime_state.container_id,
    }


def main() -> None:
    uvicorn.run(
        "app.consumer_main:consumer_app",
        host="0.0.0.0",
        port=settings.CONSUMER_HTTP_PORT,
        log_level="info",
    )


if __name__ == "__main__":
    main()
