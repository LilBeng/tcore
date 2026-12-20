from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from tcore.database.models import TradeAccountDAO
from tcore.models.account import TradeAccount


class TradeAccountRepository(object):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _to_entity(model: TradeAccountDAO) -> TradeAccount:
        return TradeAccount(
            id=model.id,
            is_active=model.is_active,
            trading_mode=model.trading_mode,
            api_key=model.api_key,
            api_secret_key=model.api_secret_key,
            risk_percent=model.risk_percent,
            max_position_percent=model.max_position_percent,
            max_daily_loss_percent=model.max_daily_loss_percent,
            max_open_positions=model.max_open_positions,
            created_at=model.created_at,
            updated_at=model.updated_at
        )

    async def add(self, trade_account: TradeAccount) -> TradeAccount:
        model = TradeAccountDAO(
            id=trade_account.id,
            is_active=trade_account.is_active,
            trading_mode=trade_account.trading_mode,
            api_key=trade_account.api_key,
            api_secret_key=trade_account.api_secret_key,
            risk_percent=trade_account.risk_percent,
            max_position_percent=trade_account.max_position_percent,
            max_daily_loss_percent=trade_account.max_daily_loss_percent,
            max_open_positions=trade_account.max_open_positions
        )

        async with self._session_factory() as session:
            session.add(model)
            await session.commit()
            await session.refresh(model)

        return self._to_entity(model)

    async def get(self, account_id: int) -> Optional[TradeAccount]:
        async with self._session_factory() as session:
            model = await session.get(TradeAccountDAO, account_id)

        return self._to_entity(model) if model else None # noqa

    async def update(self, account: TradeAccount) -> None:
        if account.id is None:
            return None

        async with self._session_factory() as session:
            model = await session.get(TradeAccountDAO, account.id)

            if model is None:
                return None

            model.is_active = account.is_active
            model.trading_mode = account.trading_mode
            model.api_key = account.api_key
            model.api_secret_key = account.api_secret_key
            model.risk_percent = account.risk_percent
            model.max_position_percent = account.max_position_percent
            model.max_daily_loss_percent = account.max_daily_loss_percent
            model.max_open_positions = account.max_open_positions

            await session.commit()

    async def delete(self, account_id: int) -> None:
        async with self._session_factory() as session:
            await session.execute(delete(TradeAccountDAO).where(TradeAccountDAO.id == account_id))
            await session.commit()

    async def get_accounts(self, is_active: Optional[bool] = None) -> list[TradeAccount]:
        async with self._session_factory() as session:
            query = select(TradeAccountDAO)

            if is_active is not None:
                query = query.where(TradeAccountDAO.is_active.is_(is_active))

            result = await session.scalars(
                query.order_by(TradeAccountDAO.id)
            )
            models = result.all()

        return [self._to_entity(model) for model in models]
