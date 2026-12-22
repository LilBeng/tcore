import asyncio
import logging
import time
from decimal import Decimal
from functools import partial
from typing import Optional

from pybit.unified_trading import HTTP

from tcore.models.enums import KlineInterval, Category, InstrumentStatus, OIInterval, OrderSide, PositionIdx
from tcore.models.market import Instrument, Ticker, Kline, OpenInterest, FundingRate, TradeHistory
from tcore.models.trading import OrderReceipt, ExchangePosition, TradeOrder, TradeExecution, WalletBalance

logger = logging.getLogger(__name__)

_coin = "USDT"


class ByBitAPI(object):
    def __init__(self, session: HTTP) -> None:
        self.session = session

    @staticmethod
    async def _fetch_with_retry(fetch_func, error_msg: str, max_retries: int = 3) -> dict:
        for attempt in range(max_retries + 1):
            try:
                resp = await asyncio.to_thread(fetch_func)
                if resp['retCode'] != 0:
                    logger.error(resp.get('retMsg', 'Unknown API error'))
                    raise

            except (ValueError, Exception) as e:
                if attempt == max_retries:
                    logger.error(f"{error_msg} after {max_retries} attempts: {e}")
                    raise

                delay = 2 ** attempt
                logger.warning(
                    f"Attempt {attempt + 1}/{max_retries} failed: {e}. "
                    f"Retrying in {delay}s..."
                )
                await asyncio.sleep(delay)

        return {}

    async def load_instruments(
            self,
            category: Category = Category.LINEAR,
            symbol: Optional[str] = None,
            status: InstrumentStatus = InstrumentStatus.TRADING,
            max_retries: int = 3
    ) -> list[Instrument]:
        instruments = []
        cursor = None

        while True:
            params = {
                "category": category.value,
                "status": status.value,
                "limit": 1000
            }
            if symbol:
                params["symbol"] = symbol
            if cursor:
                params["cursor"] = cursor

            resp = await self._fetch_with_retry(
                fetch_func=partial(self.session.get_instruments_info, **params),
                error_msg="Failed to load instruments",
                max_retries=max_retries
            )

            if not resp:
                break

            batch = [Instrument.from_api(item) for item in resp['result']['list']]
            instruments.extend(batch)

            logger.debug(
                f"Loaded batch of {len(batch)} instruments. "
                f"Total: {len(instruments)}"
            )

            cursor = resp['result'].get('nextPageCursor')
            if not cursor:
                logger.info(f"Loading completed. Total instruments: {len(instruments)}")
                break

            await asyncio.sleep(0.1)

        return instruments

    async def load_tickers(
            self,
            category: Category = Category.LINEAR,
            symbol: Optional[str] = None,
            max_retries: int = 3
    ) -> list[Ticker]:
        params = {"category": category.value}
        if symbol:
            params["symbol"] = symbol

        resp = await self._fetch_with_retry(
            fetch_func=partial(self.session.get_tickers, **params),
            error_msg="Failed to load ticks",
            max_retries=max_retries
        )

        if not resp:
            return []

        return [Ticker.from_api(item) for item in resp['result']['list']]

    async def load_klines(
            self,
            symbol: str,
            interval: KlineInterval,
            limit: int = 1000,
            category: Category = Category.LINEAR,
            max_retries: int = 3
    ) -> list[Kline]:
        all_klines = []
        end = int(time.time() * 1000)

        while len(all_klines) < limit:
            batch_size = min(1000, limit - len(all_klines))

            params = {
                "category": category.value,
                "symbol": symbol,
                "interval": interval.value,
                "limit": batch_size,
                "end": end
            }

            resp = await self._fetch_with_retry(
                fetch_func=partial(self.session.get_kline, **params),
                error_msg=f"Failed to load klines for {symbol}",
                max_retries=max_retries
            )

            if not resp:
                break

            items = resp['result']['list']
            all_klines.extend(items)

            logger.debug(
                f"Loaded {len(items)} klines for {symbol}. "
                f"Total: {len(all_klines)}/{limit}"
            )

            if len(items) < batch_size:
                # API вернул меньше чем просили — данные закончились
                break

            # Берём timestamp самой старой свечи для следующей страницы
            end = int(items[-1][0]) - 1

            await asyncio.sleep(0.1)

        # Сортировка от старых к новым
        all_klines.sort(key=lambda x: int(x[0]))

        # Обрезаем до лимита (если вдруг загрузили больше)
        all_klines = all_klines[-limit:]

        return [Kline.from_api(k) for k in all_klines]

    async def load_open_interest(
            self,
            symbol: str,
            interval: OIInterval,
            limit: int = 200,
            category: Category = Category.LINEAR,
            max_retries: int = 3
    ) -> list[OpenInterest]:
        all_items = []
        cursor = None

        async def fetch_page(page_cursor: Optional[str], _page_limit: int) -> dict:
            params = {
                "category": category.value,
                "symbol": symbol,
                "intervalTime": interval.value,
                "limit": _page_limit
            }
            if page_cursor:
                params["cursor"] = page_cursor

            return await self._fetch_with_retry(
                fetch_func=partial(self.session.get_open_interest, **params),
                error_msg=f"Failed to load OI for {symbol}",
                max_retries=max_retries
            )

        while len(all_items) < limit:
            remaining = limit - len(all_items)
            page_limit = min(200, remaining)

            resp = await fetch_page(cursor, page_limit)
            if not resp:
                break

            items = resp['result'].get('list', [])
            if not items:
                break
            all_items.extend(items)

            logger.debug(
                f"Loaded {len(items)} OI records for {symbol}. "
                f"Total: {len(all_items)}/{limit}"
            )

            cursor = resp['result'].get('nextPageCursor')
            if not cursor or len(items) < page_limit:
                break

            await asyncio.sleep(0.1)

        # Берём последние limit записей и разворачиваем (старые → новые)
        selected_items = all_items[-limit:] if len(all_items) > limit else all_items

        return [OpenInterest.from_api(item) for item in reversed(selected_items)]

    async def load_funding_rates(
            self,
            symbol: str,
            limit: int = 200,
            category: Category = Category.LINEAR,
            max_retries: int = 3
    ) -> list[FundingRate]:
        params = {
            "category": category.value,
            "symbol": symbol,
            "limit": min(limit, 200)
        }

        resp = await self._fetch_with_retry(
            fetch_func=partial(self.session.get_funding_rate_history, **params),
            error_msg=f"Failed to load funding rate for {symbol}",
            max_retries=max_retries
        )

        if not resp:
            return []

        # API возвращает от новых к старым, разворачиваем
        items = resp['result']['list']

        logger.debug(f"Loaded {len(items)} OI records for {symbol}")

        return [FundingRate.from_api(item) for item in reversed(items)]

    async def load_trade_history(
            self,
            symbol: str,
            limit: int = 1000,
            category: Category = Category.LINEAR,
            max_retries: int = 3
    ) -> list[TradeHistory]:
        params = {
            "category": category.value,
            "symbol": symbol,
            "limit": min(limit, 1000)
        }

        resp = await self._fetch_with_retry(
            fetch_func=partial(self.session.get_public_trade_history, **params),
            error_msg=f"Failed to load trades for {symbol}",
            max_retries=max_retries
        )

        if not resp:
            return []

        items = resp['result']['list'][:limit]

        logger.debug(f"Loaded {len(items)} trades for {symbol}")

        # Сортировка от старых к новым
        sorted_items = sorted(items, key=lambda x: int(x.get('time', 0)))

        return [TradeHistory.from_api(item) for item in sorted_items]

    async def place_market_order(
            self,
            symbol: str,
            side: OrderSide,
            qty: Decimal,
            position_idx: PositionIdx,
            order_link_id: str,
            category: Category = Category.LINEAR,
            reduce_only: bool = False,
    ) -> Optional[OrderReceipt]:
        if qty <= 0:
            raise ValueError("Order quantity must be greater than zero")

        if not order_link_id:
            raise ValueError("order_link_id cannot be empty")

        params = {
            "category": category.value,
            "symbol": symbol,
            "side": side.value,
            "orderType": "Market",
            "qty": format(qty, "f"),
            "positionIdx": position_idx.value,
            "orderLinkId": order_link_id,
            "reduceOnly": reduce_only,
        }

        resp = await asyncio.to_thread(
            partial(self.session.place_order, **params)
        )

        if resp["retCode"] != 0:
            logger.error("Failed to place order: %s", resp.get("retMsg"))
            return None

        return OrderReceipt.from_api(resp["result"])

    async def load_positions(
            self,
            category: Category = Category.LINEAR,
            symbol: Optional[str] = None,
            max_retries: int = 3
    ) -> list[ExchangePosition]:
        params = {"category": category.value}

        if symbol:
            params["symbol"] = symbol
        else:
            params["settleCoin"] = _coin

        resp = await self._fetch_with_retry(
            partial(self.session.get_positions, **params),
            "Failed to load positions",
            max_retries,
        )

        return [ExchangePosition.from_api(item) for item in resp["result"].get("list", []) if Decimal(item["size"]) > 0]

    async def load_open_orders(
            self,
            category: Category = Category.LINEAR,
            symbol: Optional[str] = None,
            order_id: Optional[str] = None,
            order_link_id: Optional[str] = None,
            max_retries: int = 3
    ) -> list[TradeOrder]:
        """Получает активные заявки."""

        if order_id and order_link_id:
            raise ValueError("Specify only one order identifier")

        params = {"category": category.value}

        if symbol:
            params["symbol"] = symbol
        if order_id:
            params["orderId"] = order_id
        if order_link_id:
            params["orderLinkId"] = order_link_id

        resp = await self._fetch_with_retry(
            partial(self.session.get_open_orders, **params),
            "Failed to load open orders",
            max_retries
        )

        return [TradeOrder.from_api(item) for item in resp["result"].get("list", [])]

    async def load_order_history(
            self,
            order_id: Optional[str] = None,
            order_link_id: Optional[str] = None,
            category: Category = Category.LINEAR,
            max_retries: int = 3,
    ) -> list[TradeOrder]:
        """Ищет заявку в истории по её идентификатору."""

        if bool(order_id) == bool(order_link_id):
            raise ValueError("Specify exactly one order identifier")

        params = {"category": category.value}

        if order_id:
            params["orderId"] = order_id
        else:
            params["orderLinkId"] = order_link_id

        resp = await self._fetch_with_retry(
            partial(self.session.get_order_history, **params),
            "Failed to load order history",
            max_retries,
        )

        return [TradeOrder.from_api(item) for item in resp["result"].get("list", [])]

    async def load_executions(
            self,
            order_id: Optional[str] = None,
            order_link_id: Optional[str] = None,
            category: Category = Category.LINEAR,
            max_retries: int = 3
    ) -> list[TradeExecution]:
        if bool(order_id) == bool(order_link_id):
            raise ValueError("Specify exactly one order identifier")

        params = {
            "category": category.value,
            "limit": 100
        }

        if order_id:
            params["orderId"] = order_id
        else:
            params["orderLinkId"] = order_link_id

        resp = await self._fetch_with_retry(
            partial(self.session.get_executions, **params),
            "Failed to load executions",
            max_retries
        )

        return [TradeExecution.from_api(item) for item in resp["result"].get("list", [])]

    async def load_wallet_balance(self, max_retries: int = 3) -> WalletBalance:
        resp = await self._fetch_with_retry(
            partial(
                self.session.get_wallet_balance,
                accountType="UNIFIED",
                coin=_coin
            ),
            "Failed to load wallet balance",
            max_retries
        )

        accounts = resp["result"].get("list", [])

        if not accounts:
            raise ValueError("Wallet balance is empty")

        return WalletBalance.from_api(accounts[0])
