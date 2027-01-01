import asyncio
import logging
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from functools import partial
from typing import Optional, Any

from blinker import Signal
from pybit.exceptions import InvalidRequestError
from pybit.unified_trading import WebSocket

from tcore.models.account import TradeAccount
from tcore.models.coin import Coin, CoinSnapshot
from tcore.models.config import EngineConfig
from tcore.models.enums import (
    EventType,
    EventCode,
    MarketInterval,
    DataType,
    TradingMode,
    OrderSide,
    TradeStatus,
    PositionIdx,
    PrivateEventType,
    KlineInterval
)
from tcore.models.market import Ticker, Trade, Kline
from tcore.models.position import TradePosition
from tcore.models.state import PeriodState
from tcore.service.api import ByBitAPI
from tcore.service.database import MarketDataService, TradeDataService
from tcore.utils.indicator import calculate_stop_loss_take_profit, calculate_qty
from tcore.utils.session import Session
from tcore.utils.strategy import BaseStrategy, Object
from tcore.utils.validator import CoinValidator

logger = logging.getLogger(__name__)


class TradingEngine(object):
    event = Signal("sender: str, event: EventCode, position: TradePosition")

    def __init__(self, config: EngineConfig, coin_validator: CoinValidator, strategies: list[BaseStrategy]) -> None:
        self._config = config
        self._coin_validator = coin_validator
        self._strategies = strategies

        self._coins: dict[str, Coin] = {}

        self._period_states: dict[str, list[PeriodState]] = defaultdict(list)

        self._accounts: dict[int, TradeAccount] = {}
        self._account_connections: dict[int, ByBitAPI] = {}

        self._public_connections: dict[WebSocket, set[str]] = defaultdict(set)
        self._private_connections: dict[int, WebSocket] = {}

        self._market_service = MarketDataService(
            url=self._config.market_url,
            max_records=self._config.max_records,
            buffer_size=self._config.buffer_size,
            flush_interval=self._config.flush_interval
        )

        self._trade_data_service = TradeDataService(
            url=self._config.trading_url
        )

        self._public_api = ByBitAPI(
            Session(
                pool_connections=self._config.pool_connections,
                pool_maxsize=self._config.pool_maxsize,
                max_retries=self._config.max_retries,
                backoff_factor=self._config.backoff_factor,
                testnet=self._config.trading_mode == TradingMode.TESTNET,
                demo=self._config.trading_mode == TradingMode.DEMO
            )
        )

        # Queues
        self._public_queue: asyncio.Queue[Optional[tuple[EventType, dict]]] = asyncio.Queue()
        self._private_queue: asyncio.Queue[Optional[tuple[PrivateEventType, int, dict]]] = asyncio.Queue()
        self._snapshot_queue: asyncio.Queue[Optional[CoinSnapshot]] = asyncio.Queue()

        # Workers
        self._market_data_task: Optional[asyncio.Task] = None
        self._strategy_executor_task: Optional[asyncio.Task] = None
        self._instruments_monitor_task: Optional[asyncio.Task] = None
        self._public_connection_monitor_task: Optional[asyncio.Task] = None
        self._private_connection_monitor_task: Optional[asyncio.Task] = None
        self._position_monitor_task: Optional[asyncio.Task] = None

        # Синхронизация структуры WebSocket-соединений.
        self._connection_lock = asyncio.Lock()

        # Синхронизация операций с конкретными WebSocket.
        self._ws_locks: dict[WebSocket, asyncio.Lock] = {}

        # Не допускаем параллельное создание лишних соединений.
        self._new_connection_lock = asyncio.Lock()

        # Время обнаружения разрыва и следующей попытки восстановления.
        self._public_ws_down_since: dict[WebSocket, float] = {}
        self._public_ws_retry_after: dict[WebSocket, float] = {}
        self._private_ws_down_since: dict[int, float] = {}
        self._private_ws_retry_after: dict[int, float] = {}

        # Event loop
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        # Position close reconciliation
        self._position_close_locks: dict[str, asyncio.Lock] = {}
        self._position_close_tasks: dict[str, asyncio.Task] = {}

        # Flag
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def config(self) -> EngineConfig:
        return self._config

    @property
    def active_types(self) -> set[DataType]:
        types = []
        for strategy in self._strategies:
            for obj in strategy.objects:
                types.append(obj.type)

        return set(types)

    @property
    def active_intervals(self) -> set[MarketInterval]:
        intervals = []
        for strategy in self._strategies:
            for obj in strategy.objects:
                intervals.append(obj.interval)

        return set(intervals)

    @property
    def active_objects(self) -> set[Object]:
        objects = {}

        for strategy in self._strategies:
            for obj in strategy.objects:
                key = (obj.type, obj.interval)
                current = objects.get(key)

                if current is None or (obj.started_count or 0) > (current.started_count or 0):
                    objects[key] = obj

        return set(objects.values())

    @staticmethod
    def get_period(timestamp: datetime, interval: MarketInterval) -> tuple[datetime, datetime]:
        timestamp = timestamp.astimezone(timezone.utc)
        interval_timedelta = timedelta(minutes=interval.value)

        interval_seconds = int(interval_timedelta.total_seconds())
        timestamp_seconds = int(timestamp.timestamp())

        open_seconds = (timestamp_seconds // interval_seconds) * interval_seconds

        open_time = datetime.fromtimestamp(open_seconds, tz=timezone.utc)

        close_time = open_time + interval_timedelta

        return open_time, close_time

    def _enqueue(self, queue: asyncio.Queue, *items: Any) -> None:
        if self._loop is None or self._loop.is_closed():
            return None

        if not items:
            return None

        try:
            self._loop.call_soon_threadsafe(queue.put_nowait, items[0] if len(items) == 1 else items)
        except RuntimeError:
            pass

    def _update_data(self, state: PeriodState) -> None:
        active_types = self.active_types
        if coin := self._coins.get(state.symbol):
            if coin.is_actual:
                if kline := state.kline:
                    if DataType.KLINE in active_types:
                        coin.add_kline(state.interval, kline)

                if open_interest := state.open_interest:
                    if DataType.OPEN_INTEREST in active_types:
                        coin.add_open_interest(state.interval, open_interest)

                if funding_rate := state.funding_rate:
                    if DataType.FUNDING_RATE in active_types:
                        coin.add_funding_rate(state.interval, funding_rate)

                if cvd := state.cvd:
                    if DataType.CVD in active_types:
                        coin.add_cvd(state.interval, cvd)

                if ticker := state.ticker:
                    coin.update_ticker(ticker)

    def _close_period(self, state: PeriodState) -> None:
        active_types = self.active_types

        if kline := state.kline and DataType.KLINE in active_types:
            self._market_service.writer.add(state.symbol, state.interval, kline)

        if open_interest := state.open_interest and DataType.OPEN_INTEREST in active_types:
            self._market_service.writer.add(state.symbol, state.interval, open_interest)

        if funding_rate := state.funding_rate and DataType.FUNDING_RATE in active_types:
            self._market_service.writer.add(state.symbol, state.interval, funding_rate)

        if cvd := state.cvd and DataType.CVD in active_types:
            self._market_service.writer.add(state.symbol, state.interval, cvd)

        new_open_timestamp = state.close_timestamp
        new_close_timestamp = new_open_timestamp + timedelta(minutes=state.interval.value)

        state.close_period(new_open_timestamp, new_close_timestamp)

        if coin := self._coins.get(state.symbol):
            if coin.is_actual:
                self._enqueue(self._snapshot_queue, CoinSnapshot.from_coin(coin))

    def _create_public_connection(self, symbols: list[str]) -> WebSocket:
        ws = WebSocket(
            testnet=self._config.trading_mode == TradingMode.TESTNET,
            channel_type=self._config.category.value
        )

        for interval in self.active_intervals:
            ws.subscribe(
                f"kline.{interval.kline_interval.value}.{{symbol}}",
                self._handle_kline,
                symbols
            )

        ws.subscribe(
            "publicTrade.{symbol}",
            self._handle_trade,
            symbols
        )

        ws.subscribe(
            "tickers.{symbol}",
            self._handle_ticker,
            symbols
        )

        return ws

    def _create_private_connection(self, account_id: int, account: TradeAccount) -> WebSocket:
        ws = WebSocket(
            testnet=account.trading_mode == TradingMode.TESTNET,
            demo=account.trading_mode == TradingMode.DEMO,
            channel_type="private",
            api_key=account.api_key,
            api_secret=account.api_secret
        )

        ws.position_stream(callback=partial(self._handle_position, account_id))
        return ws

    async def _connect_private_account(self, account_id: int) -> None:
        account = self._accounts.get(account_id)
        if account is None:
            raise ValueError(f"Account not found: {account_id}")

        if not account.api_key or not account.api_secret:
            raise ValueError(f"API credentials missing: account={account_id}")

        old_ws = self._private_connections.pop(account_id, None)

        if old_ws is not None:
            try:
                await asyncio.to_thread(old_ws.exit)
            except Exception:  # noqa
                logger.exception("Error closing old private WebSocket: account=%s", account_id)

        self._private_connections[account_id] = await asyncio.to_thread(
            self._create_private_connection,
            account_id,
            account
        )

        logger.info("Private WebSocket created: account=%s", account_id)

    async def _process_position_message(self, account_id: int, msg: dict) -> None:
        if msg.get("topic") != "position":
            return

        for item in msg.get("data", []):
            if item.get("category") != self._config.category.value:
                continue

            symbol = item.get("symbol")
            if not symbol:
                continue

            position_idx = PositionIdx(int(item.get("positionIdx", 0)))
            size = Decimal(item.get("size") or "0")

            positions = await self._trade_data_service.get_positions(account_id, is_active=True)
            position = next(
                (
                    p for p in positions
                    if p.symbol == symbol and p.position_idx == position_idx
                ),
                None
            )

            if position is None:
                continue

            if size <= 0:
                self._schedule_position_close(position)
                continue

            values = {"qty": size}

            if item.get("entryPrice"):
                values["entry_price"] = Decimal(item["entryPrice"])

            if item.get("stopLoss") not in (None, "", "0"):
                values["stop_loss"] = Decimal(item["stopLoss"])

            if item.get("takeProfit") not in (None, "", "0"):
                values["take_profit"] = Decimal(item["takeProfit"])

            if position.status in (TradeStatus.OPENING, TradeStatus.UNKNOWN):
                values["status"] = TradeStatus.OPEN

                open_time = item.get("openTime")
                if open_time and str(open_time) != "0":
                    values["opened_at"] = datetime.fromtimestamp(
                        int(open_time) / 1000,
                        timezone.utc
                    )

            updated = await self._trade_data_service.update_position(
                position.id,
                **values
            )

            if position.status in (TradeStatus.OPENING, TradeStatus.UNKNOWN):
                await self.event.send_async(
                    self.__class__.__name__,
                    event=EventCode.OPEN,
                    position=updated
                )

    def _schedule_position_close(self, position: TradePosition) -> None:
        task = self._position_close_tasks.get(position.id)

        if task is not None and not task.done():
            return

        if not self._running:
            return

        self._position_close_tasks[position.id] = asyncio.create_task(
            self._retry_position_close(position.id, position.account_id),
            name=f"position-close-{position.id}"
        )

    async def _retry_position_close(self, position_id: str, account_id: int, delay: int = 2) -> None:
        try:
            while self._running:
                positions = await self._trade_data_service.get_positions(account_id, is_active=True)
                position = next((p for p in positions if p.id == position_id), None)

                if position is None:
                    return

                try:
                    if await self._mark_position_closed(position):
                        return
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa
                    logger.exception(
                        "Position close reconciliation failed: account=%s position=%s",
                        account_id, position_id
                    )

                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        finally:
            if self._position_close_tasks.get(position_id) is asyncio.current_task():
                self._position_close_tasks.pop(position_id, None)  # noqa

    async def _recover_position(self, position: TradePosition) -> None:
        api = self._account_connections.get(position.account_id)
        if api is None or position.status != TradeStatus.UNKNOWN:
            return

        try:
            exchange_positions = await api.load_positions(
                category=position.category,
                symbol=position.symbol
            )

            exchange_position = next(
                (
                    item for item in exchange_positions
                    if item.symbol == position.symbol and item.position_idx == position.position_idx and item.qty > 0
                ),
                None
            )

            if exchange_position is not None:
                if exchange_position.side != position.side:
                    logger.error(
                        "Position side mismatch: account=%s symbol=%s local=%s exchange=%s",
                        position.account_id, position.symbol,
                        position.side, exchange_position.side
                    )
                    return

                position = await self._trade_data_service.update_position(
                    position.id,
                    status=TradeStatus.OPEN,
                    qty=exchange_position.qty,
                    entry_price=exchange_position.entry_price,
                    stop_loss=exchange_position.stop_loss,
                    take_profit=exchange_position.take_profit
                )

                await self.event.send_async(
                    self.__class__.__name__,
                    event=EventCode.OPEN,
                    position=position
                )

                logger.info(
                    "Unknown position restored as OPEN: account=%s symbol=%s",
                    position.account_id, position.symbol
                )
                return

            orders = await api.load_order_history(
                category=position.category,
                order_link_id=position.id
            )

            order = next(
                (item for item in orders if item.order_link_id == position.id),
                None
            )

            if order is None:
                await self._trade_data_service.delete_position(position.id)

                logger.warning(
                    "Unknown position deleted: account=%s symbol=%s id=%s",
                    position.account_id, position.symbol, position.id
                )
                return

            status = getattr(order.status, "value", order.status)

            if status in ("Rejected", "Cancelled", "Deactivated") and order.executed_qty == 0:
                await self._trade_data_service.update_position(
                    position.id,
                    status=TradeStatus.CLOSED,
                    closed_at=order.updated_at
                )
                return

            if order.executed_qty > 0 and status in (
                    "Filled", "PartiallyFilledCanceled", "Cancelled"
            ):
                if not await self._mark_position_closed(position):
                    self._schedule_position_close(position)
                return

        except asyncio.CancelledError:
            raise
        except Exception:  # noqa
            logger.exception(
                "Failed to recover position: account=%s symbol=%s id=%s",
                position.account_id, position.symbol, position.id
            )

    def _process_trade(self, msg: dict) -> None:
        topic = msg.get("topic", "")
        symbol = topic.removeprefix("publicTrade.")

        if symbol not in self._coins:
            return None

        data = msg.get("data")
        if not data:
            return None

        states = self._period_states.get(symbol, [])
        for trade in data:
            for state in states:
                state.trades.append(Trade.from_api(trade))

    def _process_ticker(self, msg: dict) -> None:
        topic = msg.get("topic", "")
        symbol = topic.removeprefix("tickers.")

        if symbol not in self._coins:
            return None

        data = msg.get("data")
        if not data:
            return None

        ticker = Ticker.from_api(data, datetime.fromtimestamp(int(msg.get("ts")) / 1000, timezone.utc))

        states = self._period_states.get(symbol, [])
        for state in states:
            state.set_ticker(ticker)

    def _process_kline(self, msg: dict) -> None:
        topic = msg.get("topic", "")

        parts = topic.split(".")
        if len(parts) < 3:
            return None

        symbol = parts[-1]
        if symbol not in self._coins:
            return None

        data_list = msg.get("data")
        if not data_list:
            return None

        data = data_list[0]

        interval = MarketInterval.from_kline(KlineInterval(data.get("interval")))

        kline = Kline(
            timestamp=datetime.fromtimestamp(int(data.get("start")) / 1000, timezone.utc),
            open=Decimal(data.get("open")),
            high=Decimal(data.get("high")),
            low=Decimal(data.get("low")),
            close=Decimal(data.get("close")),
            volume=Decimal(data.get("volume")),
            turnover=Decimal(data.get("turnover"))
        )

        states = self._period_states.get(symbol, [])

        current_state = None
        for state in states:
            if state.interval == interval:
                current_state = state
                break

        if not current_state:
            open_timestamp, close_timestamp = self.get_period(datetime.now(tz=timezone.utc), interval)
            current_state = PeriodState(symbol, interval, open_timestamp, close_timestamp)
            self._period_states[symbol].append(current_state)

        current_state.set_kline(kline)

        self._update_data(current_state)

        if data.get("confirm"):
            self._close_period(current_state)

    async def _open_trade(self, strategy: BaseStrategy, symbol: str) -> None:
        coin = self._coins.get(symbol)
        if coin is None or not coin.is_actual:
            return

        last_price = coin.ticker.last_price
        if last_price <= 0:
            logger.warning("[%s] Invalid market price: %s", symbol, last_price)
            return

        side = strategy.side
        sl_percent = Decimal(str(strategy.stop_loss_percent))
        tp_percent = Decimal(str(strategy.take_profit_percent))

        if sl_percent <= 0 or tp_percent <= 0:
            logger.error("[%s] Invalid SL/TP percentages", symbol)
            return

        tick_size = coin.instrument.price_filter.tick_size
        if tick_size <= 0:
            logger.error("[%s] Invalid tick_size: %s", symbol, tick_size)
            return

        levels = calculate_stop_loss_take_profit(
            side=side,
            entry_price=last_price,
            stop_loss_percent=sl_percent,
            take_profit_percent=tp_percent
        )

        if levels is None:
            logger.error("[%s] Failed to calculate SL/TP", symbol)
            return

        stop_loss, take_profit = levels

        if side == OrderSide.BUY:
            stop_loss = (stop_loss / tick_size).to_integral_value(rounding=ROUND_DOWN) * tick_size
            take_profit = (take_profit / tick_size).to_integral_value(rounding=ROUND_UP) * tick_size
            valid_levels = stop_loss < last_price < take_profit
        elif side == OrderSide.SELL:
            stop_loss = (stop_loss / tick_size).to_integral_value(rounding=ROUND_UP) * tick_size
            take_profit = (take_profit / tick_size).to_integral_value(rounding=ROUND_DOWN) * tick_size
            valid_levels = take_profit < last_price < stop_loss
        else:
            logger.error("[%s] Unsupported order side: %s", symbol, side)
            return

        if not valid_levels:
            logger.error("[%s] Invalid SL/TP levels after rounding", symbol)
            return

        for account_id, account in self._accounts.items():
            if not account.is_active:
                continue

            api = self._account_connections.get(account_id)
            if api is None:
                logger.warning("[%s] API connection not found: account=%s", symbol, account_id)
                continue

            active_positions = await self._trade_data_service.get_positions(account_id, is_active=True)

            # Восстановление неопределенных позиций
            unknown_positions = [position for position in active_positions if position.status == TradeStatus.UNKNOWN]
            if unknown_positions:
                for position in unknown_positions:
                    await self._recover_position(position)

                active_positions = await self._trade_data_service.get_positions(account_id, is_active=True)

            if len(active_positions) >= account.max_open_positions:
                continue

            active_position = await self._trade_data_service.get_active_position(
                account_id=account_id,
                symbol=symbol,
                position_idx=strategy.position_idx
            )
            if active_position is not None:
                continue

            balance = await api.load_wallet_balance()
            if balance is None or balance.total_equity <= 0:
                logger.warning("[%s] Invalid account balance: account=%s", symbol, account_id)
                continue

            qty = calculate_qty(
                account=account,
                instrument=coin.instrument,
                balance=balance,
                side=side,
                entry_price=last_price,
                stop_loss=stop_loss
            )

            if qty is None or qty <= 0:
                logger.info("[%s] Position quantity is too small: account=%s", symbol, account_id)
                continue

            position_id = uuid.uuid4().hex

            position = TradePosition(
                id=position_id,
                account_id=account_id,
                symbol=symbol,
                category=self._config.category,
                side=side,
                position_idx=strategy.position_idx,
                status=TradeStatus.OPENING,
                entry_price=last_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                qty=qty
            )

            # Сначала сохраняем позицию, только потом отправляем заявку.
            await self._trade_data_service.add_position(position)

            try:
                receipt = await api.place_market_order(
                    symbol=symbol,
                    side=side,
                    qty=qty,
                    position_idx=strategy.position_idx,
                    order_link_id=position_id,
                    category=self._config.category,
                    reduce_only=False,
                    stop_loss=stop_loss,
                    take_profit=take_profit
                )

            except InvalidRequestError:
                await self._trade_data_service.update_position(
                    position_id,
                    status=TradeStatus.CLOSED
                )

                logger.error(
                    "[%s] Order rejected by exchange: account=%s link_id=%s", symbol, account_id, position_id
                )
                continue

            except Exception:  # noqa
                # Результат отправки неизвестен. Не отправляем заявку повторно.
                await self._trade_data_service.update_position(
                    position_id,
                    status=TradeStatus.UNKNOWN
                )

                logger.error(
                    "[%s] Order submission result is unknown: account=%s link_id=%s", symbol, account_id, position_id
                )
                continue

            if receipt is None:
                # API вернул явный отказ Bybit.
                await self._trade_data_service.update_position(
                    position_id,
                    status=TradeStatus.CLOSED,
                    closed_at=datetime.now(timezone.utc)
                )

                logger.error(
                    "[%s] Order rejected: account=%s link_id=%s",
                    symbol, account_id, position_id
                )
                continue

            logger.info(
                "[%s] Market order submitted: account=%s order_id=%s link_id=%s",
                symbol, account_id, receipt.order_id, position_id
            )

    async def _worker_market_data(self) -> None:
        logger.info("Market values worker started")

        while True:
            event = await self._public_queue.get()

            try:
                # None is our shutdown signal.
                if event is None:
                    return None

                event_type, msg = event

                if event_type == EventType.TRADE:
                    self._process_trade(msg)

                elif event_type == EventType.TICKER:
                    self._process_ticker(msg)

                elif event_type == EventType.KLINE:
                    self._process_kline(msg)

                else:
                    logger.warning(f"Unknown market event: {event_type}")

            except Exception as exception:
                logger.exception(f"Market event processing error: {exception}")

            finally:
                self._public_queue.task_done()

    async def _worker_instruments_updater(self, symbols: Optional[list] = None) -> None:
        logger.info("Instruments updater worker started")

        while self._running:
            try:
                logger.info(
                    f"Next update instruments in {self._config.instruments_monitor_interval}s"
                )

                await asyncio.sleep(self._config.instruments_monitor_interval)

                logger.info("Update instruments ...")

                await self._update_instruments(symbols)

            except asyncio.CancelledError:
                raise

            except Exception as exception:
                logger.exception(f"Failed to update instruments: {exception}")

    async def _worker_strategy_executor(self) -> None:
        logger.info("Strategy executor worker started")

        while True:
            snapshot = await self._snapshot_queue.get()

            try:
                if snapshot is None:
                    return None

                tasks = [asyncio.to_thread(strategy.execute, snapshot) for strategy in self._strategies]

                results = await asyncio.gather(*tasks)

                for strategy, flag in zip(self._strategies, results):
                    if flag:
                        await self._open_trade(strategy, snapshot.symbol)

            except Exception as exception:
                logger.exception(f"Strategy execution error: {exception}")

            finally:
                self._snapshot_queue.task_done()

    async def _worker_public_monitor_connections(self) -> None:
        logger.info("Public WebSocket watchdog started")

        while self._running:
            try:
                async with self._connection_lock:
                    connections = list(self._public_connections)

                for ws in connections:

                    async with self._connection_lock:
                        ws_lock = self._ws_locks.get(ws)

                    if ws_lock is None:
                        continue

                    async with ws_lock:

                        async with self._connection_lock:
                            if not self._running or ws not in self._public_connections:
                                continue

                        try:
                            connected = await asyncio.to_thread(ws.is_connected)
                        except Exception:  # noqa
                            logger.exception("WebSocket connection check failed")
                            connected = False

                        now = time.monotonic()

                        async with self._connection_lock:
                            if not self._running or ws not in self._public_connections:
                                continue

                            if connected:
                                self._public_ws_down_since.pop(ws, None)
                                self._public_ws_retry_after.pop(ws, None)
                                continue

                            down_since = self._public_ws_down_since.setdefault(ws, now)
                            disconnected_for = now - down_since

                            if disconnected_for < self._config.ws_reconnect_timeout:
                                continue

                            retry_after = self._public_ws_retry_after.get(ws, 0)

                            if now < retry_after:
                                continue

                    await self._reconnect_websocket(ws)

                await asyncio.sleep(self._config.ws_monitor_interval)

            except asyncio.CancelledError:
                raise

            except Exception:  # noqa
                logger.exception("WebSocket watchdog error")
                await asyncio.sleep(self._config.ws_monitor_interval)

        logger.info("WebSocket watchdog stopped")

    async def _worker_monitor_private_connections(self) -> None:
        logger.info("Private WebSocket watchdog started")

        while self._running:
            for account_id in list(self._accounts):
                try:
                    now = time.monotonic()
                    ws = self._private_connections.get(account_id)

                    # Первичное подключение не состоялось или сокет отсутствует.
                    if ws is None:
                        if now < self._private_ws_retry_after.get(account_id, 0):
                            continue

                        logger.warning("Private WebSocket connecting: account=%s", account_id)

                        await self._connect_private_account(account_id)
                        await self._sync_account_positions(account_id)

                        self._private_ws_down_since.pop(account_id, None)
                        self._private_ws_retry_after.pop(account_id, None)
                        continue

                    connected = await asyncio.to_thread(ws.is_connected)

                    if connected:
                        # После восстановления соединения обязательно сверяем позиции.
                        if account_id in self._private_ws_down_since:
                            if now < self._private_ws_retry_after.get(account_id, 0):
                                continue

                            await self._sync_account_positions(account_id)

                            self._private_ws_down_since.pop(account_id, None)
                            self._private_ws_retry_after.pop(account_id, None)

                        continue

                    # Соединение потеряно.
                    down_since = self._private_ws_down_since.setdefault(account_id, now)

                    if now - down_since < self._config.ws_reconnect_timeout:
                        continue

                    if now < self._private_ws_retry_after.get(account_id, 0):
                        continue

                    logger.warning("Private WebSocket reconnecting: account=%s", account_id)

                    await self._connect_private_account(account_id)
                    await self._sync_account_positions(account_id)

                    self._private_ws_down_since.pop(account_id, None)
                    self._private_ws_retry_after.pop(account_id, None)

                except asyncio.CancelledError:
                    raise

                except Exception:  # noqa
                    self._private_ws_retry_after[account_id] = time.monotonic() + self._config.ws_retry_delay

                    logger.exception("Private WebSocket error: account=%s", account_id)

            await asyncio.sleep(self._config.ws_monitor_interval)

        logger.info("Private WebSocket watchdog stopped")

    async def _worker_monitor_private_data(self) -> None:
        logger.info("Position event worker started")

        while True:
            event = await self._private_queue.get()

            try:
                if event is None:
                    return None

                private_event_type, account_id, msg = event

                if private_event_type == PrivateEventType.POSITION:
                    await self._process_position_message(account_id, msg)

            except asyncio.CancelledError:
                raise

            except Exception:  # noqa
                logger.exception("Position event processing failed")

            finally:
                self._private_queue.task_done()

    async def _get_coins(self, symbols: Optional[list] = None) -> dict[str, Coin]:
        coins = {}

        if symbols:
            instruments, tickers = await asyncio.gather(
                asyncio.gather(
                    *(self._public_api.load_instruments(self._config.category, symbol) for symbol in symbols)
                ),
                asyncio.gather(
                    *(self._public_api.load_tickers(self._config.category, symbol) for symbol in symbols)
                )
            )

            instruments = [instrument for batch in instruments for instrument in batch]
            tickers = [ticker for batch in tickers for ticker in batch]

        else:
            instruments, tickers = await asyncio.gather(
                self._public_api.load_instruments(self._config.category),
                self._public_api.load_tickers(self._config.category)
            )

        instruments = {instrument.symbol: instrument for instrument in instruments}
        tickers = {ticker.symbol: ticker for ticker in tickers}

        for key, instrument in instruments.items():
            ticker = tickers.get(key)

            if ticker:
                coins[instrument.symbol] = Coin(instrument, ticker, max_len=self._config.memory_length)
                coins[instrument.symbol].is_actual = self._coin_validator.validate(coins[instrument.symbol])
            else:
                logger.warning(f"No ticker (symbol={key}) to subscribe")

        return coins

    async def _update_instruments(self, symbols: Optional[list] = None) -> None:
        if symbols:
            instruments = await asyncio.gather(
                *[self._public_api.load_instruments(self._config.category, symbol) for symbol in symbols]
            )

            instruments = [instrument for batch in instruments for instrument in batch]
        else:
            instruments = await self._public_api.load_instruments(self._config.category)

        # Удаления монет, которых больше нет на бирже
        actual_symbols = set([instrument.symbol for instrument in instruments])
        for symbol in set(self._coins.keys()):
            if symbol not in actual_symbols:
                await self.unsubscribe_symbol(symbol)

                self._coins.pop(symbol, None)
                self._period_states.pop(symbol, None)

        # Обновление инструментов
        for instrument in instruments:
            if coin := self._coins.get(instrument.symbol):
                coin.update_instrument(instrument)
            else:
                # Если новый инструмент - добавляем монету
                tickers = await self._public_api.load_tickers(self._config.category, instrument.symbol)
                if tickers:
                    self._coins[instrument.symbol] = Coin(instrument, *tickers, max_len=self._config.memory_length)

                    await self.subscribe_symbol(instrument.symbol)

                    logger.info(f"New instrument added: {instrument.symbol}")
                else:
                    logger.warning(f"No ticker (symbol={instrument.symbol}) to create Coin")

            # Проверяем актуальность монеты для мониторинга
            if coin := self._coins.get(instrument.symbol):
                is_actual = self._coin_validator.validate(coin)
                if is_actual != coin.is_actual:
                    if coin.is_actual:
                        coin.clear()
                    else:
                        await self._market_service.writer.flush(instrument.symbol)

                        for interval in self.active_intervals:
                            klines, open_interests, funding_rates, cvds = await asyncio.gather(
                                self._market_service.database.klines.get(
                                    instrument.symbol,
                                    interval,
                                    coin.max_len
                                ),
                                self._market_service.database.open_interests.get(
                                    instrument.symbol,
                                    interval,
                                    coin.max_len
                                ),
                                self._market_service.database.funding_rates.get(
                                    instrument.symbol,
                                    interval,
                                    coin.max_len
                                ),
                                self._market_service.database.cvds.get(
                                    instrument.symbol,
                                    interval,
                                    coin.max_len
                                )
                            )

                            coin.extend_klines(interval, klines)
                            coin.extend_open_interests(interval, open_interests)
                            coin.extend_funding_rates(interval, funding_rates)
                            coin.extend_cvds(interval, cvds)

                    coin.is_actual = is_actual

        logger.info("All instruments updated")

    async def _reconnect_websocket(self, ws: WebSocket) -> None:

        async with self._connection_lock:
            ws_lock = self._ws_locks.get(ws)

        if ws_lock is None:
            return None

        async with ws_lock:

            async with self._connection_lock:
                current_symbols = self._public_connections.get(ws)

                if not current_symbols or not self._running:
                    return None

                symbols = set(current_symbols)

                disconnected_for = time.monotonic() - self._public_ws_down_since.get(ws, time.monotonic())

            logger.warning(
                "WebSocket recovery started: symbols=%d, disconnected_for=%.1fs",
                len(symbols),
                disconnected_for
            )

            new_ws = None

            try:
                # Закрываем старое соединение.
                try:
                    await asyncio.to_thread(ws.exit)
                except Exception:  # noqa
                    logger.exception("Error closing dead WebSocket")

                # Создаём новое соединение.
                new_ws = await asyncio.to_thread(self._create_public_connection, sorted(symbols))

                registered = False

                async with self._connection_lock:
                    current_symbols = self._public_connections.get(ws)

                    if self._running and current_symbols is not None:
                        self._public_connections.pop(ws)

                        self._public_connections[new_ws] = current_symbols

                        # Передаём блокировку новому соединению.
                        self._ws_locks.pop(ws, None)
                        self._ws_locks[new_ws] = ws_lock

                        self._public_ws_down_since.pop(ws, None)
                        self._public_ws_retry_after.pop(ws, None)

                        registered = True

                if not registered:
                    await asyncio.to_thread(new_ws.exit)
                    return None

                logger.info(
                    "WebSocket successfully restored: symbols=%d",
                    len(symbols)
                )

            except Exception:  # noqa
                if new_ws is not None:
                    try:
                        await asyncio.to_thread(new_ws.exit)
                    except Exception:  # noqa
                        logger.exception("Error closing failed replacement WebSocket")

                async with self._connection_lock:
                    if ws in self._public_connections:
                        self._public_ws_retry_after[ws] = time.monotonic() + self._config.ws_retry_delay

                logger.exception("WebSocket recovery failed: symbols=%s", sorted(symbols))

    async def _add_account_data(self, account: TradeAccount) -> bool:
        self._accounts[account.id] = account
        self._account_connections[account.id] = ByBitAPI(
            Session(
                pool_connections=self._config.pool_connections,
                pool_maxsize=self._config.pool_maxsize,
                max_retries=self._config.max_retries,
                backoff_factor=self._config.backoff_factor,
                testnet=account.trading_mode == TradingMode.TESTNET,
                demo=account.trading_mode == TradingMode.DEMO,
                api_key=account.api_key,
                api_secret=account.api_secret
            )
        )

        return True

    async def _sync_account_positions(self, account_id: int) -> None:
        api = self._account_connections.get(account_id)
        if api is None:
            logger.error("Cannot sync positions: API connection not found for account %s", account_id)
            return

        exchange_positions = await api.load_positions(category=self._config.category)
        positions = await self._trade_data_service.get_positions(account_id, is_active=True)

        exchange_map = {
            (p.symbol, p.position_idx): p
            for p in exchange_positions
            if p.qty > 0
        }

        local_keys = {(p.symbol, p.position_idx) for p in positions}

        logger.info(
            "Positions sync: account=%s exchange_open=%s local_active=%s",
            account_id, len(exchange_map), len(positions)
        )

        for key, exchange_position in exchange_map.items():
            if key not in local_keys:
                logger.error(
                    "Unknown exchange position: account=%s symbol=%s qty=%s",
                    account_id, exchange_position.symbol, exchange_position.qty
                )

        terminal_statuses = {
            "Filled",
            "PartiallyFilledCanceled",
            "Cancelled",
            "Rejected",
            "Deactivated"
        }

        for position in positions:
            key = (position.symbol, position.position_idx)
            exchange_position = exchange_map.get(key)

            if exchange_position is not None:
                if exchange_position.side != position.side:
                    logger.error(
                        "Position side mismatch: account=%s symbol=%s local=%s exchange=%s",
                        account_id, position.symbol, position.side, exchange_position.side
                    )
                    continue

                became_open = position.status in (TradeStatus.OPENING, TradeStatus.UNKNOWN)

                values = {
                    "qty": exchange_position.qty,
                    "entry_price": exchange_position.entry_price,
                    "stop_loss": exchange_position.stop_loss,
                    "take_profit": exchange_position.take_profit
                }

                if became_open:
                    values["status"] = TradeStatus.OPEN

                changed = any(
                    getattr(position, name) != value
                    for name, value in values.items()
                )

                if changed:
                    position = await self._trade_data_service.update_position(
                        position.id, **values
                    )

                if became_open:
                    logger.info(
                        "Position restored: account=%s symbol=%s qty=%s",
                        account_id, position.symbol, position.qty
                    )

                    await self.event.send_async(
                        self.__class__.__name__,
                        event=EventCode.OPEN,
                        position=position
                    )

                continue

            if position.status in (TradeStatus.OPEN, TradeStatus.CLOSING):
                if not await self._mark_position_closed(position):
                    self._schedule_position_close(position)
                continue

            try:
                orders = await api.load_order_history(
                    category=position.category,
                    order_link_id=position.id
                )
            except Exception:  # noqa
                logger.exception(
                    "Failed to load entry order: account=%s position=%s",
                    account_id, position.id
                )
                continue

            order = next(
                (item for item in orders if item.order_link_id == position.id),
                None
            )

            if order is None:
                logger.warning(
                    "Entry order not found, keeping position UNKNOWN: account=%s symbol=%s id=%s",
                    account_id, position.symbol, position.id
                )

                await self._recover_position(position)

                continue

            if order.status not in terminal_statuses:
                continue

            if order.executed_qty > 0:
                if not await self._mark_position_closed(position):
                    self._schedule_position_close(position)

                logger.info(
                    "Entry order finished with execution, checking closure: "
                    "account=%s symbol=%s status=%s executed_qty=%s",
                    account_id, position.symbol, order.status, order.executed_qty
                )
            else:
                await self._trade_data_service.update_position(
                    position.id,
                    status=TradeStatus.CLOSED,
                    closed_at=order.updated_at
                )

                logger.info(
                    "Entry order rejected/cancelled without execution: account=%s symbol=%s status=%s",
                    account_id, position.symbol, order.status
                )

        logger.info("Account positions synchronized: account=%s", account_id)

    async def _mark_position_closed(self, position: TradePosition) -> bool:
        lock = self._position_close_locks.setdefault(position.id, asyncio.Lock())

        async with lock:
            positions = await self._trade_data_service.get_positions(position.account_id, is_active=True)
            current = next((p for p in positions if p.id == position.id), None)

            if current is None:
                return True

            position = current

            if position.status not in (
                    TradeStatus.OPENING,
                    TradeStatus.OPEN,
                    TradeStatus.CLOSING,
                    TradeStatus.UNKNOWN
            ):
                return position.status == TradeStatus.CLOSED

            api = self._account_connections.get(position.account_id)
            if api is None:
                logger.error("Cannot finalize position: API connection not found: %s", position.id)
                return False

            exchange_positions = await api.load_positions(category=position.category)

            exchange_position = next(
                (
                    p for p in exchange_positions
                    if p.symbol == position.symbol and p.position_idx == position.position_idx and p.qty > 0
                ),
                None
            )

            if exchange_position is not None:
                return False

            records = await api.load_position_closed_pnl(position)

            records_by_order = {}
            close_side = OrderSide.SELL if position.side == OrderSide.BUY else OrderSide.BUY

            for item in records:
                if item.symbol != position.symbol or item.side != close_side:
                    continue
                if item.closed_size <= 0:
                    continue

                records_by_order[item.order_id] = item

            if not records_by_order:
                return False

            expected_qty = sum(
                (item.closed_size for item in records_by_order.values()),
                Decimal("0")
            )

            entry_fee = sum(
                (item.open_fee for item in records_by_order.values()),
                Decimal("0")
            )

            exit_fee = sum(
                (item.close_fee for item in records_by_order.values()),
                Decimal("0")
            )

            net_pnl = sum(
                (item.closed_pnl for item in records_by_order.values()),
                Decimal("0")
            )

            executions = {}

            for order_id in records_by_order:
                items = await api.load_executions(
                    order_id=order_id,
                    category=position.category
                )

                for execution in items:
                    if execution.execution_id in executions:
                        continue
                    if execution.symbol != position.symbol or execution.side != close_side:
                        continue
                    if execution.closed_size <= 0:
                        continue

                    executions[execution.execution_id] = execution

            if not executions:
                return False

            closed_qty = sum(
                (item.closed_size for item in executions.values()),
                Decimal("0")
            )

            if closed_qty != expected_qty:
                logger.warning(
                    "Incomplete closing executions: position=%s executions=%s closed_pnl=%s",
                    position.id, closed_qty, expected_qty
                )
                return False

            exit_value = sum(
                (item.price * item.closed_size for item in executions.values()),
                Decimal("0")
            )

            realized_pnl = sum(
                (item.realized_pnl for item in executions.values()),
                Decimal("0")
            )

            exit_price = exit_value / closed_qty
            closed_at = max(item.timestamp for item in executions.values())

            updated_position = await self._trade_data_service.update_position(
                position.id,
                status=TradeStatus.CLOSED,
                qty=closed_qty,
                exit_price=exit_price,
                realized_pnl=realized_pnl,
                entry_fee=entry_fee,
                exit_fee=exit_fee,
                net_pnl=net_pnl,
                closed_at=closed_at
            )

            logger.info(
                "Position closed: account=%s symbol=%s side=%s qty=%s "
                "exit_price=%s realized_pnl=%s net_pnl=%s",
                updated_position.account_id,
                updated_position.symbol,
                updated_position.side.value,
                closed_qty,
                exit_price,
                realized_pnl,
                net_pnl
            )

            try:
                await self.event.send_async(
                    self.__class__.__name__,
                    event=EventCode.CLOSE,
                    position=updated_position
                )
            except Exception:  # noqa
                logger.exception("CLOSE event failed: position=%s", position.id)

            return True

    def _handle_trade(self, msg: dict) -> None:
        self._enqueue(self._public_queue, EventType.TRADE, msg)

    def _handle_ticker(self, msg: dict) -> None:
        self._enqueue(self._public_queue, EventType.TICKER, msg)

    def _handle_kline(self, msg: dict) -> None:
        self._enqueue(self._public_queue, EventType.KLINE, msg)

    def _handle_position(self, account_id: int, msg: dict) -> None:
        self._enqueue(self._private_queue, PrivateEventType.POSITION, account_id, msg)

    def _handle_execution(self, account_id: int, msg: dict) -> None:
        self._enqueue(self._private_queue, PrivateEventType.EXECUTION, account_id, msg)

    async def subscribe_symbol(self, symbol: str) -> None:
        while self._running:

            # Проверяем наличие символа и выбираем подходящий сокет.
            async with self._connection_lock:
                if any(symbol in symbols for symbols in self._public_connections.values()):
                    return None

                ws = next(
                    (
                        ws for ws, symbols in self._public_connections.items()
                        if len(symbols) < self._config.max_subscribe_size
                    ),
                    None
                )

                ws_lock = self._ws_locks.setdefault(ws, asyncio.Lock()) if ws else None

            # Нет свободного соединения — создаём новое.
            if ws is None:
                async with self._new_connection_lock:

                    # Повторно проверяем: другой вызов мог уже создать сокет.
                    async with self._connection_lock:
                        if not self._running:
                            return None

                        if any(symbol in symbols for symbols in self._public_connections.values()):
                            return None

                        ws = next(
                            (
                                ws for ws, symbols in self._public_connections.items()
                                if len(symbols) < self._config.max_subscribe_size
                            ),
                            None
                        )

                    # Если появилось свободное соединение, повторяем цикл.
                    if ws is not None:
                        continue

                    new_ws = await asyncio.to_thread(self._create_public_connection, [symbol])

                    registered = False

                    async with self._connection_lock:
                        if self._running:
                            if not any(symbol in symbols for symbols in self._public_connections.values()):
                                self._public_connections[new_ws] = {symbol}
                                self._ws_locks[new_ws] = asyncio.Lock()
                                registered = True

                    if not registered:
                        await asyncio.to_thread(new_ws.exit)
                        return

                    logger.info(f"New WebSocket #{len(self._public_connections)} created for {symbol}")
                    return None

            # Работаем с выбранным соединением независимо от остальных.
            async with ws_lock:

                async with self._connection_lock:
                    if not self._running:
                        return None

                    symbols = self._public_connections.get(ws)

                    # Сокет мог быть заменён во время ожидания блокировки.
                    if symbols is None:
                        continue

                    if symbol in symbols:
                        return

                    if len(symbols) >= self._config.max_subscribe_size:
                        continue

                # Глобальная блокировка здесь уже не удерживается.
                ws.subscribe("tickers.{symbol}", self._handle_ticker, [symbol])
                ws.subscribe("publicTrade.{symbol}", self._handle_trade, [symbol])

                for interval in self.active_intervals:
                    ws.subscribe(f"kline.{interval.kline_interval.value}.{{symbol}}", self._handle_kline, [symbol])

                async with self._connection_lock:
                    self._public_connections[ws].add(symbol)

                logger.info(
                    f"WebSocket #{len(self._public_connections)} - Symbol added: {symbol}, "
                    f"symbols={len(self._public_connections[ws])}",
                )

                return None

    async def unsubscribe_symbol(self, symbol: str) -> None:
        while True:

            async with self._connection_lock:
                ws = next(
                    (
                        ws for ws, symbols in self._public_connections.items()
                        if symbol in symbols
                    ),
                    None
                )

                if ws is None:
                    return None

                ws_lock = self._ws_locks.setdefault(ws, asyncio.Lock())

            async with ws_lock:

                async with self._connection_lock:
                    symbols = self._public_connections.get(ws)

                    # Соединение могло быть заменено при восстановлении.
                    if symbols is None:
                        continue

                    if symbol not in symbols:
                        return None

                # Отписываемся без глобальной блокировки.
                ws.unsubscribe(f"tickers.{symbol}")
                ws.unsubscribe(f"publicTrade.{symbol}")

                for interval in self.active_intervals:
                    ws.unsubscribe(f"kline.{interval.kline_interval.value}.{symbol}")

                async with self._connection_lock:
                    symbols = self._public_connections.get(ws)

                    if symbols is None:
                        continue

                    symbols.discard(symbol)

                    remaining = len(symbols)
                    empty = not symbols

                    if empty:
                        self._public_connections.pop(ws, None)
                        self._ws_locks.pop(ws, None)
                        self._public_ws_down_since.pop(ws, None)
                        self._public_ws_retry_after.pop(ws, None)

                logger.info("Symbol removed: %s, socket_symbols=%d", symbol, remaining)

                if empty:
                    await asyncio.to_thread(ws.exit)
                    logger.info("Empty WebSocket closed")

                return None

    async def create_account(self, account: TradeAccount) -> bool:
        if await self._trade_data_service.get_account(account.id):
            return False

        account = await self._trade_data_service.add_account(account)

        if not self._running:
            return True

        await self._add_account_data(account)

        if not account.api_key or not account.api_secret:
            return True

        try:
            await self._connect_private_account(account.id)
            await self._sync_account_positions(account.id)

        except Exception:  # noqa
            self._private_ws_down_since.setdefault(account.id, time.monotonic())
            self._private_ws_retry_after[account.id] = time.monotonic() + self._config.ws_retry_delay

            logger.exception("Failed to connect new account: account=%s", account.id)

        return True

    async def update_account(self, account: TradeAccount) -> bool:
        accounts = await self._trade_data_service.get_accounts()
        current = next((item for item in accounts if item.id == account.id), None)

        if current is None:
            return False

        positions = await self._trade_data_service.get_positions(account.id, is_active=True)

        credentials_changed = current.api_key != account.api_key or current.api_secret != account.api_secret

        mode_changed = current.trading_mode != account.trading_mode

        if positions and (credentials_changed or mode_changed):
            return False

        await self._trade_data_service.update_account(account)

        if not self._running:
            return True

        if not credentials_changed:
            self._accounts[account.id] = account
            return True

        old_ws = self._private_connections.pop(account.id, None)
        if old_ws is not None:
            try:
                await asyncio.to_thread(old_ws.exit)
            except Exception:  # noqa
                logger.exception("Error closing private WebSocket: account=%s", account.id)

        self._private_ws_down_since.pop(account.id, None)
        self._private_ws_retry_after.pop(account.id, None)

        await self._add_account_data(account)

        if account.api_key and account.api_secret:
            try:
                await self._connect_private_account(account.id)
                await self._sync_account_positions(account.id)
            except Exception:  # noqa
                self._private_ws_down_since.setdefault(account.id, time.monotonic())
                self._private_ws_retry_after[account.id] = time.monotonic() + self._config.ws_retry_delay
                logger.exception("Failed to update private connection: account=%s", account.id)

        return True

    async def delete_account(self, account: TradeAccount) -> bool:
        accounts = await self._trade_data_service.get_accounts()
        current = next((item for item in accounts if item.id == account.id), None)

        if current is None or current.is_active:
            return False

        if await self._trade_data_service.get_positions(account.id, is_active=True):
            return False

        ws = self._private_connections.pop(account.id, None)

        if ws is not None:
            try:
                await asyncio.to_thread(ws.exit)
            except Exception:  # noqa
                logger.exception("Error closing private WebSocket: account=%s", account.id)

        self._private_ws_down_since.pop(account.id, None)
        self._private_ws_retry_after.pop(account.id, None)

        self._private_connections.pop(account.id, None)
        self._account_connections.pop(account.id, None)
        self._accounts.pop(account.id, None)

        await self._trade_data_service.delete_account(account.id)

        return True

    async def start(self, symbols: Optional[list] = None, restore: bool = False) -> None:
        if self._running:
            logger.warning("Market data stream already running")
            return None

        if not self._strategies:
            logger.error("Cannot start market data stream: no strategies registered")
            return None

        self._running = True

        await self._market_service.start()

        await self._trade_data_service.start()

        self._coins = await self._get_coins(symbols)

        symbols_to_subscribe = list(self._coins)
        if not symbols_to_subscribe:
            logger.warning("No symbols to subscribe")

            await self._market_service.stop()
            await self._trade_data_service.stop()

            self._running = False

            return None

        self._loop = asyncio.get_running_loop()

        logger.info(
            f"Starting market stream: "
            f"{len(symbols_to_subscribe)} symbols, "
            f"{sum([coin.is_actual for coin in self._coins.values()])} actual symbols, "
            f"market interval={self._config.interval.value}m, "
            f"chunk={self._config.max_subscribe_size}"
        )

        self._market_data_task = asyncio.create_task(
            self._worker_market_data(),
            name="market-data-worker"
        )

        self._instruments_monitor_task = asyncio.create_task(
            self._worker_instruments_updater(symbols),
            name="instruments-monitor-worker"
        )

        self._position_monitor_task = asyncio.create_task(
            self._worker_monitor_private_data(),
            name="position-monitor-worker"
        )

        self._strategy_executor_task = asyncio.create_task(
            self._worker_strategy_executor(),
            name="strategy-executor-worker"
        )

        self._private_connection_monitor_task = asyncio.create_task(
            self._worker_monitor_private_connections(),
            name="private-connection-watchdog"
        )

        self._public_connection_monitor_task = asyncio.create_task(
            self._worker_public_monitor_connections(),
            name="public-connection-watchdog"
        )

        # Получение аккаунтов для торговли
        accounts = await self._trade_data_service.get_accounts()

        for account in accounts:
            await self._add_account_data(account)

        for account_id, account in self._accounts.items():
            if not account.api_key or not account.api_secret:
                logger.warning("Private WebSocket credentials missing: account=%s", account_id)
                continue

            try:
                await self._connect_private_account(account_id)
                await self._sync_account_positions(account_id)

                self._private_ws_down_since.pop(account_id, None)
                self._private_ws_retry_after.pop(account_id, None)

            except Exception:  # noqa
                self._private_ws_down_since.setdefault(account_id, time.monotonic())
                self._private_ws_retry_after[account_id] = time.monotonic() + self._config.ws_retry_delay

                logger.exception("Failed to initialize private connection: account=%s", account_id)
        try:
            active_objects = self.active_objects

            actual_symbols = set([coin.instrument.symbol for coin in self._coins.values() if coin.is_actual])
            for start in range(0, len(symbols_to_subscribe), self._config.max_subscribe_size):
                chunk = symbols_to_subscribe[start:start + self._config.max_subscribe_size]

                if active_objects and not restore:
                    for symbol in chunk:
                        if symbol not in actual_symbols:
                            # Подписываемся на рыночные данные
                            await self.subscribe_symbol(symbol)
                        else:
                            tasks = {}

                            for active_object in active_objects:
                                if active_object.started_count:
                                    if active_object.type == DataType.KLINE:
                                        if active_object.interval.kline_interval:
                                            tasks[(active_object.type, active_object.interval.kline_interval)] = (
                                                self._public_api.load_klines(
                                                    symbol,
                                                    active_object.interval.kline_interval,
                                                    active_object.started_count
                                                )
                                            )

                                    elif active_object.type == DataType.OPEN_INTEREST:
                                        if active_object.interval.oi_interval:
                                            tasks[(active_object.type, active_object.interval.kline_interval)] = (
                                                self._public_api.load_open_interest(
                                                    symbol,
                                                    active_object.interval.oi_interval,
                                                    active_object.started_count
                                                )
                                            )

                            objects = await asyncio.gather(*tasks.values())

                            coin = self._coins.get(symbol)
                            for (obj_type, obj_interval), values in zip(tasks, objects):
                                if coin.is_actual:
                                    if obj_type == DataType.KLINE:
                                        coin.extend_klines(obj_interval, values)

                                    if obj_type == DataType.OPEN_INTEREST:
                                        coin.extend_open_interests(obj_interval, values)

                                self._market_service.writer.add_many(symbol, obj_interval, values)

                            # Подписываемся на рыночные данные
                            await self.subscribe_symbol(symbol)

                else:
                    if restore:
                        for symbol in chunk:
                            coin = self._coins.get(symbol)
                            if coin.is_actual:
                                tasks = {}
                                for interval in self.active_intervals:
                                    for active_type in self.active_types:
                                        if active_type == DataType.KLINE:
                                            call = self._market_service.database.klines.get
                                        elif active_type == DataType.OPEN_INTEREST:
                                            call = self._market_service.database.open_interests
                                        elif active_type == DataType.CVD:
                                            call = self._market_service.database.cvds
                                        else:
                                            call = self._market_service.database.funding_rates

                                        tasks[active_type, interval] = call(symbol, interval, coin.max_len)

                                objects = await asyncio.gather(*tasks.values())

                                for (obj_type, obj_interval), values in zip(tasks, objects):
                                    if obj_type == DataType.KLINE:
                                        call = coin.extend_klines
                                    elif obj_type == DataType.OPEN_INTEREST:
                                        call = coin.extend_open_interests
                                    elif obj_type == DataType.CVD:
                                        call = coin.extend_cvds
                                    else:
                                        call = coin.extend_funding_rates

                                    call(obj_interval, values)

                    ws = await asyncio.to_thread(self._create_public_connection, chunk)

                    async with self._connection_lock:
                        self._public_connections[ws] = set(chunk)
                        self._ws_locks[ws] = asyncio.Lock()

                    logger.info(f"WebSocket #{len(self._public_connections)}: {len(chunk)} symbols")
        except Exception:  # noqa:
            logger.exception(f"Market stream stopped ...")

            return None

        logger.info(f"Market stream started: {len(self._public_connections)} WebSockets")

    async def stop(self) -> None:
        if not self._running:
            return None

        logger.info("Stopping market data stream...")

        self._running = False

        close_tasks = list(self._position_close_tasks.values())
        for task in close_tasks:
            task.cancel()
        if close_tasks:
            await asyncio.gather(*close_tasks, return_exceptions=True)
        self._position_close_tasks.clear()

        # Останавливаем приватный watchdog.
        if self._private_connection_monitor_task is not None:
            self._private_connection_monitor_task.cancel()

            try:
                await self._private_connection_monitor_task
            except asyncio.CancelledError:
                pass

            self._private_connection_monitor_task = None

        # Закрываем приватные WebSocket.
        for account_id, ws in list(self._private_connections.items()):
            try:
                await asyncio.to_thread(ws.exit)
            except Exception:  # noqa
                logger.exception("Error closing private WebSocket: account=%s", account_id)

        self._private_connections.clear()
        self._private_ws_down_since.clear()
        self._private_ws_retry_after.clear()

        # Дожидаемся обработки уже полученных приватных событий.
        if self._position_monitor_task is not None:
            await self._private_queue.join()
            await self._private_queue.put(None)
            await self._position_monitor_task
            self._position_monitor_task = None

        # Останавливаем обновление инструментов.
        if self._instruments_monitor_task is not None:
            self._instruments_monitor_task.cancel()

            try:
                await self._instruments_monitor_task
            except asyncio.CancelledError:
                pass

            self._instruments_monitor_task = None

        # Останавливаем публичный watchdog.
        if self._public_connection_monitor_task is not None:
            await self._public_connection_monitor_task
            self._public_connection_monitor_task = None

        # Закрываем публичные WebSocket.
        async with self._connection_lock:
            connections = [(ws, self._ws_locks.get(ws)) for ws in self._public_connections]

        for ws, ws_lock in connections:
            if ws_lock is None:
                continue

            async with ws_lock:
                try:
                    await asyncio.to_thread(ws.exit)
                except Exception:  # noqa
                    logger.exception("Error closing public WebSocket")

        async with self._connection_lock:
            self._public_connections.clear()
            self._ws_locks.clear()
            self._public_ws_down_since.clear()
            self._public_ws_retry_after.clear()

        # Завершаем обработку рыночных событий.
        await self._public_queue.join()

        if self._market_data_task is not None:
            await self._public_queue.put(None)
            await self._market_data_task
            self._market_data_task = None

        # Завершаем обработку стратегий.
        await self._snapshot_queue.join()

        if self._strategy_executor_task is not None:
            await self._snapshot_queue.put(None)
            await self._strategy_executor_task
            self._strategy_executor_task = None

        self._coins.clear()
        self._period_states.clear()
        self._accounts.clear()
        self._account_connections.clear()

        await self._market_service.stop()
        await self._trade_data_service.stop()

        self._loop = None

        logger.info("Market data stream stopped")

    async def restore(self) -> None:
        if self._running:
            logger.warning("Cannot restore: engine is running")
            return None

        logger.info("Restore trading engine...")

        await self.start(restore=True)

    async def close_active_positions(self, account: TradeAccount) -> bool:
        api = self._account_connections.get(account.id)

        if api is None:
            logger.error("API connection not found: account=%s", account.id)
            return False

        try:
            await self._sync_account_positions(account.id)
        except Exception:  # noqa
            logger.exception("Failed to synchronize positions: account=%s", account.id)
            return False

        positions = await self._trade_data_service.get_positions(account.id, is_active=True)
        success = True

        for position in positions:
            if position.status == TradeStatus.CLOSING:
                continue

            if position.status != TradeStatus.OPEN:
                success = False
                logger.warning(
                    "Cannot close position with status: account=%s symbol=%s status=%s",
                    account.id, position.symbol, position.status
                )
                continue

            close_side = OrderSide.SELL if position.side == OrderSide.BUY else OrderSide.BUY

            await self._trade_data_service.update_position(
                position.id,
                status=TradeStatus.CLOSING
            )

            try:
                receipt = await api.place_market_order(
                    symbol=position.symbol,
                    side=close_side,
                    qty=position.qty,
                    position_idx=position.position_idx,
                    order_link_id=uuid.uuid4().hex,
                    category=position.category,
                    reduce_only=True
                )

                if receipt is None:
                    await self._trade_data_service.update_position(
                        position.id,
                        status=TradeStatus.UNKNOWN
                    )
                    success = False
                    continue

                logger.info(
                    "Position close order submitted: account=%s symbol=%s order_id=%s",
                    account.id, position.symbol, receipt.order_id
                )

            except Exception:  # noqa
                logger.exception(
                    "Failed to submit position close order: account=%s symbol=%s",
                    account.id, position.symbol
                )

                await self._trade_data_service.update_position(
                    position.id,
                    status=TradeStatus.UNKNOWN
                )
                success = False

        return success
