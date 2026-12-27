
import asyncio
import logging
import time
from datetime import timezone, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import Optional

from pybit.unified_trading import HTTP

from tcore.models.enums import (
    KlineInterval, Category, InstrumentStatus, OIInterval,
    OrderSide, PositionIdx, CoinType
)
from tcore.models.market import (
    Instrument, Ticker, Kline, OpenInterest, FundingRate, TradeHistory
)
from tcore.models.position import TradePosition
from tcore.models.trading import (
    OrderReceipt, ExchangePosition, TradeOrder,
    TradeExecution, WalletBalance, ClosedPnL
)

logger = logging.getLogger(__name__)


class ByBitAPI:
    def __init__(self, session: HTTP) -> None:
        self.session = session

    async def close(self) -> None:
        if self.session.client:
            await asyncio.to_thread(self.session.client.close)

    @staticmethod
    async def _fetch_with_retry(fetch_func, error_msg: str, max_retries: int = 3) -> dict:
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")

        for attempt in range(max_retries + 1):
            try:
                resp = await asyncio.to_thread(fetch_func)

                if not isinstance(resp, dict):
                    raise RuntimeError("Invalid API response")

                ret_code = resp.get("retCode")
                if ret_code != 0:
                    raise RuntimeError(f"Bybit API error {ret_code}: {resp.get('retMsg', 'Unknown error')}")

                return resp

            except Exception as e:
                if attempt == max_retries:
                    logger.error("%s after %d retries: %s", error_msg, max_retries, e)
                    raise

                delay = 2 ** attempt
                logger.warning(
                    "%s. Attempt %d/%d failed: %s. Retrying in %ds...",
                    error_msg, attempt + 1, max_retries, e, delay
                )
                await asyncio.sleep(delay)

        raise RuntimeError(error_msg)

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
            params = {"category": category.value, "status": status.value, "limit": 1000}

            if symbol:
                params["symbol"] = symbol
            if cursor:
                params["cursor"] = cursor

            resp = await self._fetch_with_retry(
                partial(self.session.get_instruments_info, **params),
                "Failed to load instruments",
                max_retries
            )

            result = resp["result"]
            batch = [Instrument.from_api(item) for item in result.get("list", [])]
            instruments.extend(batch)

            logger.debug("Loaded %d instruments. Total: %d", len(batch), len(instruments))

            cursor = result.get("nextPageCursor")
            if not cursor:
                break

            await asyncio.sleep(0.1)

        logger.info("Loading instruments completed. Total: %d", len(instruments))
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
            partial(self.session.get_tickers, **params),
            "Failed to load tickers",
            max_retries
        )

        return [Ticker.from_api(item) for item in resp["result"].get("list", [])]

    async def load_klines(
        self,
        symbol: str,
        interval: KlineInterval,
        limit: int = 1000,
        category: Category = Category.LINEAR,
        max_retries: int = 3
    ) -> list[Kline]:
        if limit <= 0:
            raise ValueError("limit must be greater than zero")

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
                partial(self.session.get_kline, **params),
                f"Failed to load klines for {symbol}",
                max_retries
            )

            items = resp["result"].get("list", [])
            if not items:
                break

            all_klines.extend(items)

            if len(items) < batch_size:
                break

            end = int(items[-1][0]) - 1
            await asyncio.sleep(0.1)

        all_klines.sort(key=lambda x: int(x[0]))
        return [Kline.from_api(item) for item in all_klines[-limit:]]

    async def load_open_interest(
        self,
        symbol: str,
        interval: OIInterval,
        limit: int = 200,
        category: Category = Category.LINEAR,
        max_retries: int = 3
    ) -> list[OpenInterest]:
        if limit <= 0:
            raise ValueError("limit must be greater than zero")

        all_items = []
        cursor = None

        while len(all_items) < limit:
            page_limit = min(200, limit - len(all_items))
            params = {
                "category": category.value,
                "symbol": symbol,
                "intervalTime": interval.value,
                "limit": page_limit
            }

            if cursor:
                params["cursor"] = cursor

            resp = await self._fetch_with_retry(
                partial(self.session.get_open_interest, **params),
                f"Failed to load OI for {symbol}",
                max_retries
            )

            result = resp["result"]
            items = result.get("list", [])

            if not items:
                break

            all_items.extend(items)
            cursor = result.get("nextPageCursor")

            if not cursor or len(items) < page_limit:
                break

            await asyncio.sleep(0.1)

        return [OpenInterest.from_api(item) for item in reversed(all_items[-limit:])]

    async def load_funding_rates(
        self,
        symbol: str,
        limit: int = 200,
        category: Category = Category.LINEAR,
        max_retries: int = 3
    ) -> list[FundingRate]:
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        if category not in (Category.LINEAR, Category.INVERSE):
            raise ValueError("Funding rate history supports LINEAR and INVERSE")

        records = {}
        end_time = None
        while len(records) < limit:
            params = {"category": category.value, "symbol": symbol, "limit": min(200, limit - len(records))}
            if end_time is not None:
                params["endTime"] = end_time
            resp = await self._fetch_with_retry(
                partial(self.session.get_funding_rate_history, **params),
                f"Failed to load funding rates for {symbol}",
                max_retries
            )
            items = resp["result"].get("list", [])
            if not items:
                break
            for item in items:
                record = FundingRate.from_api(item)
                records[record.timestamp] = record
            oldest = min(int(item["fundingRateTimestamp"]) for item in items)
            if len(items) < params["limit"] or oldest <= 0:
                break
            next_end = oldest - 1
            if end_time is not None and next_end >= end_time:
                break
            end_time = next_end
            await asyncio.sleep(0.1)

        return [records[key] for key in sorted(records)][-limit:]

    async def load_trade_history(
        self,
        symbol: str,
        limit: int = 1000,
        category: Category = Category.LINEAR,
        max_retries: int = 3
    ) -> list[TradeHistory]:
        if limit <= 0:
            raise ValueError("limit must be greater than zero")

        params = {
            "category": category.value,
            "symbol": symbol,
            "limit": min(limit, 1000)
        }

        resp = await self._fetch_with_retry(
            partial(self.session.get_public_trade_history, **params),
            f"Failed to load trades for {symbol}",
            max_retries
        )

        items = resp["result"].get("list", [])[:limit]
        items.sort(key=lambda x: int(x.get("time", 0)))

        return [TradeHistory.from_api(item) for item in items]

    async def place_market_order(
        self,
        symbol: str,
        side: OrderSide,
        qty: Decimal,
        position_idx: PositionIdx,
        order_link_id: str,
        category: Category = Category.LINEAR,
        reduce_only: bool = False,
        take_profit: Optional[Decimal] = None,
        stop_loss: Optional[Decimal] = None
    ) -> Optional[OrderReceipt]:
        if qty <= 0:
            raise ValueError("Order quantity must be greater than zero")
        if not order_link_id:
            raise ValueError("order_link_id cannot be empty")
        if take_profit is not None and take_profit <= 0:
            raise ValueError("take_profit must be greater than zero")
        if stop_loss is not None and stop_loss <= 0:
            raise ValueError("stop_loss must be greater than zero")

        params = {
            "category": category.value,
            "symbol": symbol,
            "side": side.value,
            "orderType": "Market",
            "qty": format(qty, "f"),
            "positionIdx": position_idx.value,
            "orderLinkId": order_link_id,
            "reduceOnly": reduce_only
        }

        if take_profit is not None:
            params["takeProfit"] = format(take_profit, "f")
        if stop_loss is not None:
            params["stopLoss"] = format(stop_loss, "f")

        resp = await asyncio.to_thread(partial(self.session.place_order, **params))

        if not isinstance(resp, dict):
            raise RuntimeError("Invalid API response when placing order")

        if resp.get("retCode") != 0:
            logger.error("Failed to place order: %s", resp.get("retMsg", "Unknown error"))
            return None

        return OrderReceipt.from_api(resp["result"])

    async def load_positions(
        self,
        category: Category = Category.LINEAR,
        symbol: Optional[str] = None,
        coin_type: CoinType = CoinType.USDT,
        limit: int = 200,
        max_retries: int = 3
    ) -> list[ExchangePosition]:
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        positions = []
        cursor = None

        while True:
            params = {"category": category.value, "limit": min(200, limit)}

            if symbol:
                params["symbol"] = symbol
            elif category == Category.LINEAR:
                params["settleCoin"] = coin_type.value

            if cursor:
                params["cursor"] = cursor

            resp = await self._fetch_with_retry(
                partial(self.session.get_positions, **params),
                "Failed to load positions",
                max_retries
            )

            result = resp["result"]
            items = result.get("list", [])

            positions.extend(
                ExchangePosition.from_api(item)
                for item in items
                if Decimal(item["size"]) > 0
            )

            cursor = result.get("nextPageCursor")
            if not cursor:
                break

            await asyncio.sleep(0.1)

        return positions

    async def load_open_orders(
        self,
        category: Category = Category.LINEAR,
        symbol: Optional[str] = None,
        order_id: Optional[str] = None,
        order_link_id: Optional[str] = None,
        max_retries: int = 3
    ) -> list[TradeOrder]:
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
        max_retries: int = 3
    ) -> list[TradeOrder]:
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
            max_retries
        )

        return [TradeOrder.from_api(item) for item in resp["result"].get("list", [])]

    async def load_executions(
            self,
            order_id: Optional[str] = None,
            order_link_id: Optional[str] = None,
            category: Category = Category.LINEAR,
            max_retries: int = 3,
            limit: int = 100
    ) -> list[TradeExecution]:
        if bool(order_id) == bool(order_link_id):
            raise ValueError("Specify exactly one order identifier")
        if limit <= 0:
            raise ValueError("limit must be greater than zero")

        params = {"category": category.value, "limit": min(100, limit)}

        if order_id:
            params["orderId"] = order_id
        else:
            params["orderLinkId"] = order_link_id

        executions = []

        while True:
            resp = await self._fetch_with_retry(
                partial(self.session.get_executions, **params),
                "Failed to load executions",
                max_retries
            )

            data = resp["result"]
            executions.extend(TradeExecution.from_api(item) for item in data.get("list", []))

            cursor = data.get("nextPageCursor")
            if not cursor:
                break

            params["cursor"] = cursor

        return executions

    async def load_wallet_balance(
        self,
        coin_type: CoinType = CoinType.USDT,
        max_retries: int = 3
    ) -> Optional[WalletBalance]:
        resp = await self._fetch_with_retry(
            partial(
                self.session.get_wallet_balance,
                accountType="UNIFIED",
                coin=coin_type.value
            ),
            "Failed to load wallet balance",
            max_retries
        )

        accounts = resp["result"].get("list", [])
        if not accounts:
            logger.warning("Wallet balance is empty")
            return None

        return WalletBalance.from_api(accounts[0])

    async def load_closed_pnl(
            self,
            category: Category = Category.LINEAR,
            symbol: Optional[str] = None,
            start_time: Optional[int] = None,
            end_time: Optional[int] = None,
            limit: int = 100,
            max_retries: int = 3
    ) -> list[ClosedPnL]:
        if category not in (Category.LINEAR, Category.INVERSE):
            raise ValueError("Closed PnL is supported only for LINEAR and INVERSE")

        if limit <= 0:
            raise ValueError("limit must be greater than zero")

        if start_time is not None and end_time is not None:
            if end_time < start_time:
                raise ValueError("end_time must be greater than or equal to start_time")
            if end_time - start_time > 7 * 24 * 60 * 60 * 1000:
                raise ValueError("Time range must not exceed 7 days")

        params = {
            "category": category.value,
            "limit": min(100, limit)
        }

        if symbol is not None:
            params["symbol"] = symbol
        if start_time is not None:
            params["startTime"] = start_time
        if end_time is not None:
            params["endTime"] = end_time

        records = []

        while True:
            resp = await self._fetch_with_retry(
                partial(self.session.get_closed_pnl, **params),
                "Failed to load closed PnL",
                max_retries
            )

            data = resp["result"]

            records.extend(
                ClosedPnL.from_api(item)
                for item in data.get("list", [])
                if item.get("execType") == "Trade"
            )

            cursor = data.get("nextPageCursor")
            if not cursor:
                break

            params["cursor"] = cursor

        return records

    async def load_position_closed_pnl(self, position: TradePosition) -> list[ClosedPnL]:
        start = position.opened_at or position.created_at

        if start is None:
            logger.error("Cannot load closed PnL: position has no creation time: %s", position.id)
            return []

        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)

        # Используем фактическое время создания входной заявки Bybit.
        orders = await self.load_order_history(
            category=position.category,
            order_link_id=position.id
        )

        entry_order = next(
            (item for item in orders if item.order_link_id == position.id),
            None
        )

        if entry_order is not None:
            start = min(start, entry_order.created_at)

        actual_start = start
        # Допуск используется только для API-запроса, но не для фильтра записей.
        request_start = start - timedelta(seconds=2)
        start_time = max(0, int(request_start.timestamp() * 1000))
        end_time = int(datetime.now(timezone.utc).timestamp() * 1000)
        interval = 7 * 24 * 60 * 60 * 1000

        close_side = OrderSide.SELL if position.side == OrderSide.BUY else OrderSide.BUY
        records = {}

        while start_time <= end_time:
            window_end = min(start_time + interval - 1, end_time)

            items = await self.load_closed_pnl(
                category=position.category,
                symbol=position.symbol,
                start_time=start_time,
                end_time=window_end
            )

            for item in items:
                if item.symbol != position.symbol or item.side != close_side:
                    continue
                if item.closed_size <= 0 or item.created_at < actual_start:
                    continue

                key = (
                    item.order_id, item.created_at, item.updated_at, item.closed_size,
                    item.closed_pnl, item.open_fee, item.close_fee
                )
                records[key] = item

            start_time = window_end + 1

        return sorted(records.values(), key=lambda item: (item.created_at, item.order_id))

