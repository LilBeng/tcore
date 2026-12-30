from typing import Optional

from pybit.unified_trading import HTTP

from tcore.database.database import TradeDataDB
from tcore.models.account import TradeAccount
from tcore.models.enums import TradingMode
from tcore.models.position import TradePosition
from tcore.models.trading import WalletBalance
from tcore.service.api import ByBitAPI
from tcore.service.engine import TradingEngine


class BotController:
    def __init__(self, engine: TradingEngine, trading_database_url: str, admin_id: int) -> None:
        self.engine = engine
        self.admin_id = admin_id
        self._db = TradeDataDB(trading_database_url)

    async def start(self) -> None:
        await self._db.initialize()

    async def close(self) -> None:
        await self._db.close()

    async def account(self, user_id: int) -> Optional[TradeAccount]:
        return await self._db.accounts.get(user_id)

    async def register(self, user_id: int) -> TradeAccount:
        account = TradeAccount(id=user_id)
        return await self._db.accounts.add(account)

    async def update_account(self, account: TradeAccount) -> bool:
        return await self.engine.update_account(account)

    async def positions(self, user_id: int, active: bool, limit: Optional[int] = None) -> list[TradePosition]:
        return await self._db.positions.get_positions(user_id, active, limit)

    async def balance(self, user_id: int) -> Optional[WalletBalance]:
        account = await self.account(user_id)
        if account:
            if account.api_key and account.api_secret:
                api = ByBitAPI(
                    HTTP(
                        testnet=account.trading_mode == TradingMode.TESTNET,
                        demo=account.trading_mode == TradingMode.DEMO,
                        api_key=account.api_key,
                        api_secret=account.api_secret
                    )
                )

                return await api.load_wallet_balance()

    async def close_positions(self, user_id: int) -> bool:
        account = await self.account(user_id)
        if account is None:
            return False
        return await self.engine.close_active_positions(account)

    async def set_trading(self, user_id: int, enabled: bool) -> bool:
        account = await self.account(user_id)
        if account is None:
            return False
        account.is_active = enabled
        return await self.update_account(account)

    async def engine_action(self, action: str) -> None:
        if action == "start":
            await self.engine.start()
        elif action == "stop":
            await self.engine.stop()
        elif action == "restore":
            await self.engine.start(restore=True)
        else:
            raise ValueError(f"Unknown engine action: {action}")
