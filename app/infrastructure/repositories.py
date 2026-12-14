from typing import Any, Optional, Sequence
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.infrastructure.models import (
    CalculationModel,
    UserModel,
    WBPriceAlertModel,
    WBTariffModel,
)


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_email(self, email: str) -> Optional[UserModel]:
        stmt = select(UserModel).where(UserModel.email == email.lower().strip())
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: int) -> Optional[UserModel]:
        stmt = select(UserModel).where(UserModel.id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user(
        self,
        email: str,
        hashed_password: str,
        seller_name: str = "WB Seller",
    ) -> UserModel:
        user = UserModel(
            email=email.lower().strip(),
            seller_name=seller_name.strip(),
            hashed_password=hashed_password,
        )
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user


class WBTariffRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_category(self, category_name: str) -> Optional[WBTariffModel]:
        stmt = select(WBTariffModel).where(
            WBTariffModel.category_name.ilike(category_name.strip())
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_all(self) -> Sequence[WBTariffModel]:
        stmt = select(WBTariffModel).order_by(WBTariffModel.category_name.asc())
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def seed_defaults_if_empty(self) -> None:
        existing = await self.list_all()
        if existing:
            return
        defaults = [
            WBTariffModel(
                category_name="Худи и свитшоты",
                commission_rate=0.245,
                warehouse_coefficient=1.7,
            ),
            WBTariffModel(
                category_name="Футболки",
                commission_rate=0.23,
                warehouse_coefficient=1.7,
            ),
            WBTariffModel(
                category_name="Кроссовки и кеды",
                commission_rate=0.225,
                warehouse_coefficient=1.7,
            ),
            WBTariffModel(
                category_name="Наушники и гарнитуры",
                commission_rate=0.15,
                warehouse_coefficient=1.7,
            ),
            WBTariffModel(
                category_name="Увлажнители воздуха",
                commission_rate=0.17,
                warehouse_coefficient=1.7,
            ),
            WBTariffModel(
                category_name="Кремы для лица",
                commission_rate=0.21,
                warehouse_coefficient=1.7,
            ),
            WBTariffModel(
                category_name="Термокружки и термосы",
                commission_rate=0.19,
                warehouse_coefficient=1.7,
            ),
            WBTariffModel(
                category_name="Default",
                commission_rate=0.19,
                warehouse_coefficient=1.7,
            ),
        ]
        self.session.add_all(defaults)
        await self.session.commit()


class CalculationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save_calculation(
        self,
        user_id: int,
        nm_id: int,
        product_name: str,
        category: str,
        selling_price_rub: float,
        cogs_rub: float,
        volume_liters: float,
        realistic_net_profit_rub: float,
        realistic_target_price_100_roi: float,
        full_payload: dict[str, Any],
        served_by_container: str,
    ) -> CalculationModel:
        record = CalculationModel(
            user_id=user_id,
            nm_id=nm_id,
            product_name=product_name,
            category=category,
            selling_price_rub=selling_price_rub,
            cogs_rub=cogs_rub,
            volume_liters=volume_liters,
            realistic_net_profit_rub=realistic_net_profit_rub,
            realistic_target_price_100_roi=realistic_target_price_100_roi,
            full_payload=full_payload,
            served_by_container=served_by_container,
        )
        self.session.add(record)
        await self.session.commit()
        await self.session.refresh(record)
        return record

    async def list_by_user(self, user_id: int, limit: int = 25) -> Sequence[CalculationModel]:
        stmt = (
            select(CalculationModel)
            .where(CalculationModel.user_id == user_id)
            .order_by(CalculationModel.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()


class PriceAlertRepository:
    """
    Persistence adapter for asynchronous alerts produced by `wb-consumer`.
    Enforces idempotency on `event_id` for reliable Kafka message processing.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_event_id(self, event_id: str) -> Optional[WBPriceAlertModel]:
        stmt = select(WBPriceAlertModel).where(WBPriceAlertModel.event_id == event_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def save_alert_idempotent(
        self,
        *,
        event_id: str,
        user_id: int,
        nm_id: int,
        product_name: str,
        category: str,
        selling_price_rub: float,
        cogs_rub: float,
        realistic_net_profit_rub: float,
        pessimistic_net_profit_rub: float,
        realistic_roi_percent: float,
        target_price_100_roi_rub: float,
        recommended_price_delta_rub: float,
        alert_code: str,
        severity: str,
        recommendation: str,
        producer_container: str,
        consumer_container: str,
    ) -> WBPriceAlertModel:
        existing = await self.get_by_event_id(event_id)
        if existing is not None:
            return existing

        alert = WBPriceAlertModel(
            event_id=event_id,
            user_id=user_id,
            nm_id=nm_id,
            product_name=product_name,
            category=category,
            selling_price_rub=selling_price_rub,
            cogs_rub=cogs_rub,
            realistic_net_profit_rub=realistic_net_profit_rub,
            pessimistic_net_profit_rub=pessimistic_net_profit_rub,
            realistic_roi_percent=realistic_roi_percent,
            target_price_100_roi_rub=target_price_100_roi_rub,
            recommended_price_delta_rub=recommended_price_delta_rub,
            alert_code=alert_code,
            severity=severity,
            recommendation=recommendation,
            producer_container=producer_container,
            consumer_container=consumer_container,
        )
        self.session.add(alert)
        await self.session.commit()
        await self.session.refresh(alert)
        return alert

    async def list_by_user(
        self,
        user_id: int,
        limit: int = 25,
    ) -> Sequence[WBPriceAlertModel]:
        stmt = (
            select(WBPriceAlertModel)
            .where(WBPriceAlertModel.user_id == user_id)
            .order_by(WBPriceAlertModel.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_user_summary(self, user_id: int) -> dict[str, Any]:
        stmt = select(
            func.count(WBPriceAlertModel.id),
            func.avg(WBPriceAlertModel.realistic_roi_percent),
            func.avg(WBPriceAlertModel.realistic_net_profit_rub),
        ).where(WBPriceAlertModel.user_id == user_id)
        res = await self.session.execute(stmt)
        total_count, avg_roi, avg_profit = res.one()

        severity_stmt = (
            select(WBPriceAlertModel.alert_code, func.count(WBPriceAlertModel.id))
            .where(WBPriceAlertModel.user_id == user_id)
            .group_by(WBPriceAlertModel.alert_code)
        )
        sev_res = await self.session.execute(severity_stmt)
        counts_by_code = {code: int(cnt) for code, cnt in sev_res.all()}

        return {
            "total_events_processed": int(total_count or 0),
            "average_realistic_roi_percent": round(float(avg_roi or 0.0), 2),
            "average_realistic_net_profit_rub": round(float(avg_profit or 0.0), 2),
            "critical_loss_count": counts_by_code.get("CRITICAL_LOSS", 0),
            "return_sensitive_count": counts_by_code.get("RETURN_SENSITIVE", 0),
            "suboptimal_roi_count": counts_by_code.get("SUBOPTIMAL_ROI", 0),
            "target_roi_achieved_count": counts_by_code.get("TARGET_ROI_ACHIEVED", 0),
        }
