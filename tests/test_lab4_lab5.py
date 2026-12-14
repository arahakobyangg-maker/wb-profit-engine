import json
from pathlib import Path
from typing import List, Optional
import httpx
import pytest
import yaml
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.application.use_cases import (
    CalculateUnitEconomicsUseCase,
    ProcessCalculationEventUseCase,
)
import app.consumer_main as consumer_main_module
from app.domain.calculator import UnitEconomicsCalculator
from app.domain.entities import ProductDimensions, WBProduct
from app.domain.events import CalculationCompletedEvent, PriceRiskAnalyzer
from app.infrastructure.database import Base, get_db_session
from app.infrastructure.repositories import (
    PriceAlertRepository,
    UserRepository,
    WBTariffRepository,
)
from app.main import app
import app.presentation.api_router as api_router_module

REPO_ROOT = Path(__file__).resolve().parents[1]


class FakeRedisCache:
    def __init__(self) -> None:
        self.products = {}
        self.snapshots = {}

    async def get_product(self, nm_id: int) -> Optional[WBProduct]:
        return self.products.get(nm_id)

    async def set_product(self, product: WBProduct, ttl_seconds: int = 3600) -> None:
        self.products[product.nm_id] = product

    async def record_consumer_snapshot(
        self,
        user_id: int,
        last_event_id: str,
        last_alert_code: str,
        consumer_container: str,
        processed_at: str,
        ttl_seconds: int = 86400,
    ) -> None:
        self.snapshots[user_id] = {
            "last_event_id": last_event_id,
            "last_alert_code": last_alert_code,
            "last_consumer_container": consumer_container,
            "last_processed_at": processed_at,
        }

    async def get_consumer_snapshot(self, user_id: int):
        return self.snapshots.get(user_id)

    async def ping(self) -> bool:
        return True


class FakeWBClient:
    async def fetch_product(self, nm_id: int) -> WBProduct:
        return WBProduct(
            nm_id=nm_id,
            name="Оверсайз худи с начесом Heavy Cotton 420г",
            category="Худи и свитшоты",
            current_price=3490.0,
            weight_kg=0.78,
            dimensions=ProductDimensions(length_cm=36.0, width_cm=28.0, height_cm=8.0),
            source="wb_test_double",
        )


class InMemoryKafkaBus:
    """In-memory Kafka broker test double recording produced events for consumer tests."""

    def __init__(self) -> None:
        self.published_events: List[CalculationCompletedEvent] = []
        self.is_connected: bool = True

    async def publish_calculation_event(self, event: CalculationCompletedEvent) -> bool:
        restored = CalculationCompletedEvent.from_dict(event.to_dict())
        self.published_events.append(restored)
        return True


def test_price_risk_analyzer_all_four_tiers() -> None:
    product = WBProduct(
        nm_id=214859102,
        name="Test SKU",
        category="Худи и свитшоты",
        current_price=3490.0,
        weight_kg=0.75,
        dimensions=ProductDimensions(36.0, 28.0, 8.0),
    )

    # 1. TARGET_ROI_ACHIEVED (High selling price vs low COGS)
    res_optimal = UnitEconomicsCalculator.calculate(product, cogs=600.0, custom_price=3500.0)
    ev_optimal = CalculationCompletedEvent.from_calculation(user_id=1, result=res_optimal)
    dec_optimal = PriceRiskAnalyzer.evaluate(ev_optimal)
    assert dec_optimal.alert_code == "TARGET_ROI_ACHIEVED"
    assert dec_optimal.severity == "OPTIMAL"
    assert dec_optimal.recommended_price_delta_rub == 0.0

    # 2. CRITICAL_LOSS (Price too low to cover COGS + WB deductions at 75% buyout)
    res_loss = UnitEconomicsCalculator.calculate(product, cogs=1000.0, custom_price=1100.0)
    ev_loss = CalculationCompletedEvent.from_calculation(user_id=1, result=res_loss)
    dec_loss = PriceRiskAnalyzer.evaluate(ev_loss)
    assert dec_loss.alert_code == "CRITICAL_LOSS"
    assert dec_loss.severity == "CRITICAL"
    assert dec_loss.recommended_price_delta_rub > 0

    # 3. RETURN_SENSITIVE (Positive at 75%, negative at 50% buyout)
    res_return = UnitEconomicsCalculator.calculate(product, cogs=1000.0, custom_price=1850.0)
    ev_return = CalculationCompletedEvent.from_calculation(user_id=1, result=res_return)
    assert ev_return.realistic_net_profit_rub > 0
    assert ev_return.pessimistic_net_profit_rub <= 0
    dec_return = PriceRiskAnalyzer.evaluate(ev_return)
    assert dec_return.alert_code == "RETURN_SENSITIVE"
    assert dec_return.severity == "WARNING"

    # 4. SUBOPTIMAL_ROI (Positive even at 50%, but realistic ROI < 100%)
    res_sub = UnitEconomicsCalculator.calculate(product, cogs=1000.0, custom_price=2200.0)
    ev_sub = CalculationCompletedEvent.from_calculation(user_id=1, result=res_sub)
    assert ev_sub.pessimistic_net_profit_rub > 0
    assert ev_sub.realistic_roi_percent < 100.0
    dec_sub = PriceRiskAnalyzer.evaluate(ev_sub)
    assert dec_sub.alert_code == "SUBOPTIMAL_ROI"
    assert dec_sub.severity == "INFO"


@pytest.mark.asyncio
async def test_producer_to_consumer_end_to_end_pipeline() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    fake_cache = FakeRedisCache()
    fake_wb = FakeWBClient()
    kafka_bus = InMemoryKafkaBus()

    async with session_factory() as session:
        await WBTariffRepository(session).seed_defaults_if_empty()
        user = await UserRepository(session).create_user(
            email="ara@wb-test.am",
            hashed_password="hashed_pw_placeholder",
            seller_name="Ara WB Store",
        )

        producer_uc = CalculateUnitEconomicsUseCase(
            db_session=session,
            cache=fake_cache,
            wb_api=fake_wb,
            event_producer=kafka_bus,
        )
        res1 = await producer_uc.execute(user_id=user.id, nm_id=214859102, cogs=700.0, custom_price=3600.0)
        res2 = await producer_uc.execute(user_id=user.id, nm_id=214859102, cogs=1400.0, custom_price=1500.0)

        assert res1.kafka_published is True
        assert res1.event_id is not None
        assert res2.kafka_published is True
        assert len(kafka_bus.published_events) == 2

        consumer_uc = ProcessCalculationEventUseCase(
            db_session=session,
            cache=fake_cache,
            consumer_container="wb-consumer-pod-01",
        )
        for ev in kafka_bus.published_events:
            await consumer_uc.execute(ev)
        await consumer_uc.execute(kafka_bus.published_events[0])

        alert_repo = PriceAlertRepository(session)
        alerts = await alert_repo.list_by_user(user_id=user.id)
        assert len(alerts) == 2
        summary = await alert_repo.get_user_summary(user_id=user.id)
        assert summary["total_events_processed"] == 2
        assert summary["target_roi_achieved_count"] == 1
        assert summary["critical_loss_count"] == 1

        snapshot = await fake_cache.get_consumer_snapshot(user.id)
        assert snapshot is not None
        assert snapshot["last_consumer_container"] == "wb-consumer-pod-01"

    await engine.dispose()


@pytest.mark.asyncio
async def test_fastapi_http_endpoints_with_kafka_alerts(monkeypatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as seed_session:
        await WBTariffRepository(seed_session).seed_defaults_if_empty()

    async def override_get_db():
        async with session_factory() as s:
            yield s

    fake_cache = FakeRedisCache()
    fake_wb = FakeWBClient()
    kafka_bus = InMemoryKafkaBus()

    app.dependency_overrides[get_db_session] = override_get_db
    monkeypatch.setattr(api_router_module, "redis_cache", fake_cache)
    monkeypatch.setattr(api_router_module, "wb_client", fake_wb)
    monkeypatch.setattr(api_router_module, "kafka_producer", kafka_bus)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        reg_res = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "seller_http@wb.am",
                "password": "SecurePassword123!",
                "seller_name": "Dedo WB Store",
            },
        )
        assert reg_res.status_code == 201
        token = reg_res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        calc_res = await client.post(
            "/api/v1/wb/calculate",
            headers=headers,
            json={
                "nm_id": 214859102,
                "cogs": 1200.0,
                "custom_price": 1350.0,
                "length_cm": 36.0,
                "width_cm": 28.0,
                "height_cm": 8.0,
            },
        )
        assert calc_res.status_code == 200
        calc_body = calc_res.json()
        assert calc_body["kafka_published"] is True
        assert calc_body["event_id"] is not None

        # Exercise consumer microservice raw Kafka bytes handler + health/metrics endpoints
        monkeypatch.setattr(consumer_main_module, "AsyncSessionLocal", session_factory)
        monkeypatch.setattr(consumer_main_module, "redis_cache", fake_cache)
        raw_bytes = json.dumps(kafka_bus.published_events[0].to_dict()).encode("utf-8")
        await consumer_main_module.handle_raw_kafka_message(raw_bytes)

        consumer_transport = httpx.ASGITransport(app=consumer_main_module.consumer_app)
        async with httpx.AsyncClient(
            transport=consumer_transport, base_url="http://consumer"
        ) as c_client:
            c_health = await c_client.get("/health")
            assert c_health.status_code == 200
            assert c_health.json()["messages_processed"] >= 1
            c_metrics = await c_client.get("/metrics")
            assert c_metrics.status_code == 200
            assert c_metrics.json()["last_alert_code"] == "CRITICAL_LOSS"

        alerts_res = await client.get("/api/v1/wb/alerts", headers=headers)
        assert alerts_res.status_code == 200
        alerts_data = alerts_res.json()
        assert len(alerts_data) == 1
        assert alerts_data[0]["alert_code"] == "CRITICAL_LOSS"

        summary_res = await client.get("/api/v1/wb/analytics/summary", headers=headers)
        assert summary_res.status_code == 200
        summary_data = summary_res.json()
        assert summary_data["total_events_processed"] == 1
        assert summary_data["critical_loss_count"] == 1

        health_res = await client.get("/api/v1/health")
        assert health_res.status_code == 200
        assert health_res.json()["kafka_producer_connected"] is True

    app.dependency_overrides.clear()
    await engine.dispose()


def test_kubernetes_and_compose_manifests_validity() -> None:
    k8s_dir = REPO_ROOT / "k8s"
    manifest_files = sorted(k8s_dir.glob("*.yaml"))
    assert len(manifest_files) == 10, f"Expected 10 Kubernetes manifest files, got {len(manifest_files)}"

    kinds_found = set()
    deployments_found = set()
    services_found = set()

    for mf in manifest_files:
        docs = list(yaml.safe_load_all(mf.read_text(encoding="utf-8")))
        assert len(docs) >= 1
        for doc in docs:
            assert doc is not None
            assert "apiVersion" in doc and "kind" in doc and "metadata" in doc
            kind = doc["kind"]
            kinds_found.add(kind)
            if kind != "Namespace":
                assert doc["metadata"].get("namespace") == "wb-profit-engine"
            if kind == "Deployment":
                deployments_found.add(doc["metadata"]["name"])
            elif kind == "Service":
                services_found.add(doc["metadata"]["name"])

    expected_kinds = {
        "Namespace",
        "ConfigMap",
        "Secret",
        "PersistentVolumeClaim",
        "Deployment",
        "Service",
        "Ingress",
        "NetworkPolicy",
        "HorizontalPodAutoscaler",
    }
    assert expected_kinds.issubset(kinds_found)
    assert {"postgres-db", "redis-cache", "kafka-broker", "wb-api", "wb-consumer"} == deployments_found
    assert {
        "postgres-db",
        "redis-cache",
        "kafka-broker",
        "wb-api-service",
        "wb-consumer-service",
    } == services_found

    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert {
        "nginx-lb",
        "wb-api-1",
        "wb-api-2",
        "wb-consumer",
        "kafka-broker",
        "postgres-db",
        "redis-cache",
    } == set(compose["services"].keys())
