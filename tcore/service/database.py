from typing import Optional, Any

from tcore.database.database import MarketDataDB, TradeDataDB
from tcore.database.writer import MarketDataDBWriter
from tcore.models.account import TradeAccount
from tcore.models.enums import PositionIdx
from tcore.models.position import TradePosition


class MarketDataService(object):
    def __init__(self, url: str, max_records: int, buffer_size: int, flush_interval: int) -> None:
        self.database = MarketDataDB(url, max_records)
        self.writer = MarketDataDBWriter(
            self.database.klines,
            self.database.open_interests,
            self.database.funding_rates,
            self.database.cvds,
            buffer_size,
            flush_interval
        )

    async def start(self) -> None:
        await self.database.initialize()
        await self.writer.start()

    async def stop(self) -> None:
        await self.writer.stop()
        await self.database.close()


class TradeDataService(object):
    def __init__(self, url: str) -> None:
        self.database = TradeDataDB(url)

    async def start(self) -> None:
        await self.database.initialize()

    async def stop(self) -> None:
        await self.database.close()

    async def add_account(self, account: TradeAccount) -> TradeAccount:
        return await self.database.accounts.add(account)

    async def get_account(self, account_id: int) -> Optional[TradeAccount]:
        return await self.database.accounts.get(account_id)

    async def get_accounts(self, is_active: Optional[bool] = None) -> list[TradeAccount]:
        return await self.database.accounts.get_accounts(is_active)

    async def update_account(self, account: TradeAccount) -> None:
        await self.database.accounts.update(account)

    async def delete_account(self, account_id: int) -> None:
        await self.database.accounts.delete(account_id)

    async def add_position(self, position: TradePosition) -> TradePosition:
        return await self.database.positions.add(position)

    async def get_position(self, position_id: str) -> Optional[TradePosition]:
        return await self.database.positions.get(position_id)

    async def get_positions(
            self,
            account_id: Optional[int] = None,
            is_active: Optional[bool] = None,
            limit: Optional[int] = None
    ) -> list[TradePosition]:
        return await self.database.positions.get_positions(account_id, is_active, limit)

    async def get_active_positions(self, account_id: Optional[int] = None) -> list[TradePosition]:
        return await self.database.positions.get_active_positions(account_id)

    async def get_active_position(
            self,
            account_id: int,
            symbol: str,
            position_idx: PositionIdx
    ) -> Optional[TradePosition]:
        return await self.database.positions.get_active_position(account_id, symbol, position_idx)

    async def update_position(self, position_id: str, **values: Any) -> TradePosition:
        return await self.database.positions.update(position_id, **values)

    async def delete_position(self, position_id: str) -> None:
        await self.database.positions.delete(position_id)
