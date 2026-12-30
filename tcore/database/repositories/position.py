from datetime import datetime, timezone
from typing import Optional, Any

from sqlalchemy import select, delete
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
            qty=model.qty,
            stop_loss=model.stop_loss,
            take_profit=model.take_profit,
            entry_price=model.entry_price,
            exit_price=model.exit_price,
            realized_pnl=model.realized_pnl,
            entry_fee=model.entry_fee,
            exit_fee=model.exit_fee,
            net_pnl=model.net_pnl,
            created_at=model.created_at,
            opened_at=model.opened_at,
            closed_at=model.closed_at,
            updated_at=model.updated_at
        )

    async def add(self, position: TradePosition) -> TradePosition:
        async with self._session_factory() as session:
            async with session.begin():
                model = TradePositionDAO(
                    id=position.id,
                    account_id=position.account_id,
                    symbol=position.symbol,
                    category=position.category,
                    side=position.side,
                    position_idx=position.position_idx,
                    status=position.status,
                    qty=position.qty,
                    stop_loss=position.stop_loss,
                    take_profit=position.take_profit,
                    entry_price=position.entry_price,
                    exit_price=position.exit_price,
                    realized_pnl=position.realized_pnl,
                    entry_fee=position.entry_fee,
                    net_pnl=position.net_pnl
                )

                session.add(model)
                await session.flush()
                await session.refresh(model)

                result = self._to_entity(model)

            return result

    async def get(self, position_id: str) -> Optional[TradePosition]:
        async with self._session_factory() as session:
            model = await session.get(TradePositionDAO, position_id)

            if model is None:
                return None

            return self._to_entity(model)  # noqa

    async def delete(self, position_id: str) -> None:
        async with self._session_factory() as session:
            await session.execute(delete(TradePositionDAO).where(TradePositionDAO.id == position_id))
            await session.commit()

    async def get_positions(
            self,
            account_id: Optional[int] = None,
            is_active: Optional[bool] = None,
            limit: Optional[int] = None
    ) -> list[TradePosition]:
        async with self._session_factory() as session:
            query = select(TradePositionDAO)

            if account_id is not None:
                query = query.where(TradePositionDAO.account_id == account_id)

            if is_active is not None:
                statuses = (
                    (
                        TradeStatus.OPENING,
                        TradeStatus.OPEN,
                        TradeStatus.CLOSING,
                        TradeStatus.UNKNOWN
                    )
                    if is_active else (TradeStatus.CLOSED,)
                )
                query = query.where(TradePositionDAO.status.in_(statuses))

            order_column = TradePositionDAO.created_at if is_active else TradePositionDAO.closed_at
            query = query.order_by(order_column.desc())

            if limit is not None:
                query = query.limit(limit)

            result = await session.scalars(query)
            return [self._to_entity(model) for model in result.all()]

    async def get_active_positions(self, account_id: Optional[int] = None) -> list[TradePosition]:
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

    async def update(self, position_id: str, **values: Any) -> TradePosition:
        allowed_fields = {
            "status", "qty", "stop_loss", "take_profit",
            "entry_price", "exit_price", "realized_pnl",
            "entry_fee", "exit_fee", "net_pnl",
            "opened_at", "closed_at"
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

                result = self._to_entity(model)  # noqa

            return result
