
from datetime import datetime, timezone
from typing import Optional, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tcore.database.models import TradePositionDAO
from tcore.models.enums import TradeStatus, PositionIdx
from tcore.models.position import TradePosition


class TradePositionRepository(object):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _to_entity(model: TradePositionDAO) -> TradePosition:
        return TradePosition(
            id=model.id,
            account_id=model.account_id,
            symbol=model.symbol,
            category=model.category,
            side=model.side,
            position_idx=model.position_idx,
            status=model.status,
            initial_qty=model.initial_qty,
            qty=model.qty,
            entry_price=model.entry_price,
            stop_loss=model.stop_loss,
            take_profit=model.take_profit,
            exit_price=model.exit_price,
            entry_order_id=model.entry_order_id,
            exit_order_id=model.exit_order_id,
            entry_order_link_id=model.entry_order_link_id,
            exit_order_link_id=model.exit_order_link_id,
            created_at=model.created_at,
            opened_at=model.opened_at,
            closed_at=model.closed_at,
            updated_at=model.updated_at,
        )

    async def add(self, position: TradePosition) -> TradePosition:
        async with self._session_factory() as session:
            async with session.begin():
                model = TradePositionDAO(
                    account_id=position.account_id,
                    symbol=position.symbol,
                    category=position.category,
                    side=position.side,
                    position_idx=position.position_idx,
                    status=position.status,
                    initial_qty=position.initial_qty,
                    qty=position.qty,
                    entry_price=position.entry_price,
                    stop_loss=position.stop_loss,
                    take_profit=position.take_profit,
                    exit_price=position.exit_price,
                    entry_order_id=position.entry_order_id,
                    exit_order_id=position.exit_order_id,
                    entry_order_link_id=position.entry_order_link_id,
                    exit_order_link_id=position.exit_order_link_id,
                )

                session.add(model)
                await session.flush()
                await session.refresh(model)

                result = self._to_entity(model)

            return result

    async def get(self, position_id: int) -> TradePosition | None:
        async with self._session_factory() as session:
            model = await session.get(TradePositionDAO, position_id)

            if model is None:
                return None

            return self._to_entity(model) # noqa

    async def get_active(self, account_id: Optional[int] = None) -> list[TradePosition]:
        active_statuses = (
            TradeStatus.OPENING,
            TradeStatus.OPEN,
            TradeStatus.CLOSING,
            TradeStatus.UNKNOWN
        )

        async with self._session_factory() as session:
            query = select(TradePositionDAO).where(TradePositionDAO.status.in_(active_statuses))

            if account_id is not None:
                query = query.where(TradePositionDAO.account_id == account_id)

            query = query.order_by(TradePositionDAO.created_at)

            result = await session.scalars(query)

            return [self._to_entity(model) for model in result.all()]

    async def get_active_position(
            self,
            account_id: int,
            symbol: str,
            position_idx: PositionIdx
    ) -> Optional[TradePosition]:
        active_statuses = (
            TradeStatus.OPENING,
            TradeStatus.OPEN,
            TradeStatus.CLOSING,
            TradeStatus.UNKNOWN,
        )

        async with self._session_factory() as session:
            query = select(TradePositionDAO).where(
                TradePositionDAO.account_id == account_id,
                TradePositionDAO.symbol == symbol,
                TradePositionDAO.position_idx == position_idx,
                TradePositionDAO.status.in_(active_statuses),
            )

            model = await session.scalar(query)
            if model is None:
                return None

            return self._to_entity(model)

    async def update(self, position_id: int, **values: Any) -> TradePosition:
        allowed_fields = {
            "status",
            "qty",
            "entry_price",
            "stop_loss",
            "take_profit",
            "exit_price",
            "entry_order_id",
            "exit_order_id",
            "entry_order_link_id",
            "exit_order_link_id",
            "opened_at",
            "closed_at"
        }

        invalid_fields = set(values) - allowed_fields

        if invalid_fields:
            raise ValueError(f"Invalid position fields: {invalid_fields}")

        values["updated_at"] = datetime.now(timezone.utc)

        async with self._session_factory() as session:
            async with session.begin():
                model = await session.get(TradePositionDAO, position_id)

                if model is None:
                    raise LookupError(f"Position {position_id} not found")

                for field, value in values.items():
                    setattr(model, field, value)

                await session.flush()
                await session.refresh(model)

                result = self._to_entity(model) # noqa

            return result
