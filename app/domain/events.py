from __future__ import annotations
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict
import uuid
from app.domain.entities import UnitEconomicsResult


@dataclass(frozen=True)
class CalculationCompletedEvent:
    """
    Domain event emitted by the Producer service (`wb-api`) to Apache Kafka
    (`wb.calculations.events`) after a unit-economics calculation completes.
    Zero framework dependencies.
    """

    event_id: str
    event_type: str
    occurred_at: str
    user_id: int
    nm_id: int
    product_name: str
    category: str
    selling_price_rub: float
    cogs_rub: float
    volume_liters: float
    optimistic_net_profit_rub: float
    realistic_net_profit_rub: float
    pessimistic_net_profit_rub: float
    realistic_roi_percent: float
    realistic_margin_percent: float
    target_price_100_roi_rub: float
    producer_container: str

    @classmethod
    def from_calculation(
        cls,
        user_id: int,
        result: UnitEconomicsResult,
        event_id: str | None = None,
    ) -> "CalculationCompletedEvent":
        optimistic = result.scenarios["optimistic_90"]
        realistic = result.scenarios["realistic_75"]
        pessimistic = result.scenarios["pessimistic_50"]
        return cls(
            event_id=event_id or str(uuid.uuid4()),
            event_type="wb.unit_economics.calculated",
            occurred_at=datetime.now(timezone.utc).isoformat(),
            user_id=user_id,
            nm_id=result.nm_id,
            product_name=result.product_name,
            category=result.category,
            selling_price_rub=result.selling_price_rub,
            cogs_rub=result.cogs_rub,
            volume_liters=result.volume_liters,
            optimistic_net_profit_rub=optimistic.seller_net_metrics.net_profit_rub,
            realistic_net_profit_rub=realistic.seller_net_metrics.net_profit_rub,
            pessimistic_net_profit_rub=pessimistic.seller_net_metrics.net_profit_rub,
            realistic_roi_percent=realistic.seller_net_metrics.roi_percent,
            realistic_margin_percent=realistic.seller_net_metrics.profit_margin_percent,
            target_price_100_roi_rub=realistic.target_price_for_100_roi,
            producer_container=result.served_by_container,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "CalculationCompletedEvent":
        return cls(
            event_id=str(payload["event_id"]),
            event_type=str(payload.get("event_type", "wb.unit_economics.calculated")),
            occurred_at=str(payload["occurred_at"]),
            user_id=int(payload["user_id"]),
            nm_id=int(payload["nm_id"]),
            product_name=str(payload["product_name"]),
            category=str(payload["category"]),
            selling_price_rub=float(payload["selling_price_rub"]),
            cogs_rub=float(payload["cogs_rub"]),
            volume_liters=float(payload["volume_liters"]),
            optimistic_net_profit_rub=float(payload["optimistic_net_profit_rub"]),
            realistic_net_profit_rub=float(payload["realistic_net_profit_rub"]),
            pessimistic_net_profit_rub=float(payload["pessimistic_net_profit_rub"]),
            realistic_roi_percent=float(payload["realistic_roi_percent"]),
            realistic_margin_percent=float(payload["realistic_margin_percent"]),
            target_price_100_roi_rub=float(payload["target_price_100_roi_rub"]),
            producer_container=str(payload.get("producer_container", "wb-api")),
        )


@dataclass(frozen=True)
class PriceAlertDecision:
    """
    Deterministic business decision computed by the Consumer service (`wb-consumer`)
    upon reading a `CalculationCompletedEvent` from Kafka.
    """

    alert_code: str
    severity: str
    recommended_price_delta_rub: float
    recommendation: str


class PriceRiskAnalyzer:
    """
    Pure Domain Analyzer executed by the Kafka Consumer microservice to classify
    SKU margin health, reverse-logistics exposure, and pricing adjustments.
    """

    @staticmethod
    def evaluate(event: CalculationCompletedEvent) -> PriceAlertDecision:
        delta_to_100_roi = round(
            max(0.0, event.target_price_100_roi_rub - event.selling_price_rub),
            2,
        )

        if event.realistic_net_profit_rub <= 0:
            return PriceAlertDecision(
                alert_code="CRITICAL_LOSS",
                severity="CRITICAL",
                recommended_price_delta_rub=delta_to_100_roi,
                recommendation=(
                    f"Unprofitable at 75% buyout (net {event.realistic_net_profit_rub:.2f} RUB). "
                    f"Raise selling price by +{delta_to_100_roi:.2f} RUB to "
                    f"{event.target_price_100_roi_rub:.2f} RUB for 100% ROI."
                ),
            )

        if event.pessimistic_net_profit_rub <= 0:
            return PriceAlertDecision(
                alert_code="RETURN_SENSITIVE",
                severity="WARNING",
                recommended_price_delta_rub=delta_to_100_roi,
                recommendation=(
                    f"Profitable at 75% buyout (+{event.realistic_net_profit_rub:.2f} RUB), "
                    f"but loses {event.pessimistic_net_profit_rub:.2f} RUB if buyout drops to 50%. "
                    f"Add +{delta_to_100_roi:.2f} RUB buffer to absorb return logistics."
                ),
            )

        if event.realistic_roi_percent < 100.0:
            return PriceAlertDecision(
                alert_code="SUBOPTIMAL_ROI",
                severity="INFO",
                recommended_price_delta_rub=delta_to_100_roi,
                recommendation=(
                    f"Profitable across all buyout tiers (ROI {event.realistic_roi_percent:.1f}%), "
                    f"below 100% ROI target. Increase by +{delta_to_100_roi:.2f} RUB to reach "
                    f"{event.target_price_100_roi_rub:.2f} RUB."
                ),
            )

        return PriceAlertDecision(
            alert_code="TARGET_ROI_ACHIEVED",
            severity="OPTIMAL",
            recommended_price_delta_rub=0.0,
            recommendation=(
                f"Optimal unit-economics achieved: realistic ROI is "
                f"{event.realistic_roi_percent:.1f}% (+{event.realistic_net_profit_rub:.2f} RUB net profit)."
            ),
        )
