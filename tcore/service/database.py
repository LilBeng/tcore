from typing import Optional

from tcore.database.database import MarketDataDB, TradeAccountDB
from tcore.database.writer import MarketDataDBWriter
from tcore.models.user import TradeAccount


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


class TradeAccountService(object):
    def __init__(self, url: str) -> None:
        self.database = TradeAccountDB(url)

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
