import asyncio
import logging
import time
from collections import defaultdict
from concurrent.futures.thread import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Optional, Any

from blinker import Signal
from pybit.unified_trading import WebSocket

from tcore.models.account import TradeAccount
from tcore.models.coin import Coin, CoinSnapshot
from tcore.models.config import EngineConfig
from tcore.models.cvd import CVD
from tcore.models.enums import EventType, EventCode, MarketInterval, DataType, TradingMode
from tcore.models.funding import FundingRate
from tcore.models.kline import Kline
from tcore.models.oi import OpenInterest
from tcore.models.state import PeriodState
from tcore.models.tick import Ticker
from tcore.models.trade import Trade
from tcore.service.database import MarketDataService, TradeDataService
from tcore.service.loader import HistoryDataLoader
from tcore.utils.session import Session
from tcore.utils.strategy import BaseStrategy
from tcore.utils.validator import CoinValidator

logger = logging.getLogger(__name__)


class TradingEngine(object):
    event = Signal("sender: str, event: EventCode, data: StrategyData")

    def __init__(self, config: EngineConfig, coin_validator: CoinValidator, strategies: list[BaseStrategy]) -> None:
        self._config = config
        self._coin_validator = coin_validator
        self._strategies = strategies

        for strategy in strategies:
            assert config.interval <= strategy.interval

        self._coins: dict[str, Coin] = {}
        self._states: dict[str, PeriodState] = {}
        self._accounts: dict[int, TradeAccount] = {}

        self._ws_connections: dict[WebSocket, set[str]] = defaultdict(set)

        self._market_service = MarketDataService(
            url=self._config.market_url,
            max_records=self._config.max_records,
            buffer_size=self._config.buffer_size,
            flush_interval=self._config.flush_interval
        )

        self._trade_data_service = TradeDataService(
            url=self._config.trading_url
        )

        self._history_data_loader = HistoryDataLoader(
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
        self._market_queue: asyncio.Queue[Optional[tuple[EventType, dict]]] = asyncio.Queue()
        self._snapshot_queue: asyncio.Queue[Optional[CoinSnapshot]] = asyncio.Queue()

        # Workers
        self._market_data_task: Optional[asyncio.Task] = None
        self._strategy_executor_task: Optional[asyncio.Task] = None
        self._instruments_updater_task: Optional[asyncio.Task] = None
        self._connection_monitor_task: Optional[asyncio.Task] = None

        # Синхронизация структуры WebSocket-соединений.
        self._connection_lock = asyncio.Lock()

        # Синхронизация операций с конкретными WebSocket.
        self._ws_locks: dict[WebSocket, asyncio.Lock] = {}

        # Не допускаем параллельное создание лишних соединений.
        self._new_connection_lock = asyncio.Lock()

        # Время обнаружения разрыва и следующей попытки восстановления.
        self._ws_down_since: dict[WebSocket, float] = {}
        self._ws_retry_after: dict[WebSocket, float] = {}

        # Executor
        self._strategy_executor: Optional[ThreadPoolExecutor] = None

        # Event loop
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        # Flag
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def _execute_strategy(
            strategy: BaseStrategy,
            snapshot: CoinSnapshot
    ) -> tuple[BaseStrategy, CoinSnapshot, EventCode]:
        return strategy, snapshot, strategy.execute(snapshot)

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

    @staticmethod
    def merge_requirements(*dicts: dict) -> dict:
        result = defaultdict(int)

        for data in dicts:
            for key, value in data.items():
                result[key] = max(result[key], value)

        return dict(result)

    def _enqueue(self, queue: asyncio.Queue, *items: Any) -> None:
        if self._loop is None or self._loop.is_closed():
            return None

        if not items:
            return None

        try:
            self._loop.call_soon_threadsafe(queue.put_nowait, items[0] if len(items) == 1 else items)
        except RuntimeError:
            pass

    def _open_trade(self, symbol: str) -> None:
        if coin := self._coins.get(symbol):
            coin.is_trade = True

    def _close_trade(self, symbol: str) -> None:
        if coin := self._coins.get(symbol):
            coin.is_trade = False

    def _create_state(self, symbol: str) -> PeriodState:
        if symbol in self._states:
            logger.warning(f"State for {symbol} already exists")

        open_timestamp, close_timestamp = self.get_period(datetime.now(tz=timezone.utc), self._config.interval)
        self._states[symbol] = PeriodState(open_timestamp, close_timestamp)

        return self._states[symbol]

    def _update_data(self, symbol: str) -> None:
        state = self._states.get(symbol)
        if state is None:
            return None

        if coin := self._coins.get(symbol):
            if coin.is_actual:
                if kline := state.kline:
                    coin.add_kline(kline)

                if open_interest := state.open_interest:
                    coin.add_open_interest(open_interest)

                if funding_rate := state.funding_rate:
                    coin.add_funding_rate(funding_rate)

                if cvd := state.cvd:
                    coin.add_cvd(cvd)

    def _close_period(self, symbol: str) -> None:
        state = self._states.get(symbol)
        if state is None:
            return None

        self._update_data(symbol)

        if kline := state.kline:
            self._market_service.writer.add(symbol, kline)

        if open_interest := state.open_interest:
            self._market_service.writer.add(symbol, open_interest)

            self._store_open_interest(symbol, open_interest)

        if funding_rate := state.funding_rate:
            self._market_service.writer.add(symbol, funding_rate)

            self._store_funding_rate(symbol, funding_rate)

        if cvd := state.cvd:
            self._market_service.writer.add(symbol, cvd)

            self._store_cvd(symbol, cvd)

        new_open_timestamp = state.close_timestamp
        new_close_timestamp = new_open_timestamp + timedelta(minutes=self._config.interval.value)

        state.close_period(new_open_timestamp, new_close_timestamp)

        if coin := self._coins.get(symbol):
            if coin.is_actual:
                self._enqueue(self._snapshot_queue, CoinSnapshot.from_coin(coin))

    def _store_cvd(self, symbol: str, cvd: CVD) -> None:
        self._market_service.writer.add(symbol, cvd)

        if coin := self._coins.get(symbol):
            if coin.is_actual:
                coin.add_cvd(cvd)

    def _store_open_interest(self, symbol: str, open_interest: OpenInterest) -> None:
        self._market_service.writer.add(symbol, open_interest)

        if coin := self._coins.get(symbol):
            if coin.is_actual:
                coin.add_open_interest(open_interest)

    def _store_funding_rate(self, symbol: str, funding_rate: FundingRate) -> None:
        self._market_service.writer.add(symbol, funding_rate)

        if coin := self._coins.get(symbol):
            if coin.is_actual:
                coin.add_funding_rate(funding_rate)

    async def _worker_market_data(self) -> None:
        logger.info("Market values worker started")

        while True:
            event = await self._market_queue.get()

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
                self._market_queue.task_done()

    async def _worker_instruments_updater(self, symbols: Optional[list] = None) -> None:
        logger.info("Instruments updater worker started")

        while self._running:
            try:
                logger.info(
                    f"Next update instruments in {int(self._config.instruments_update_timedelta.total_seconds())}s"
                )

                await asyncio.sleep(self._config.instruments_update_timedelta.total_seconds())

                logger.info("Update instruments ...")

                await self._update_instruments(symbols)

            except asyncio.CancelledError:
                raise

            except Exception as exception:
                logger.exception(f"Failed to update instruments: {exception}")

    async def _worker_strategy_executor(self) -> None:
        logger.info("Strategy executor worker started")

        loop = asyncio.get_running_loop()

        while True:
            snapshot = await self._snapshot_queue.get()

            try:
                if snapshot is None:
                    return None

                futures = [
                    loop.run_in_executor(self._strategy_executor, self._execute_strategy, strategy, snapshot)
                    for strategy in self._strategies
                ]

                results = await asyncio.gather(*futures)

                for strategy, snapshot, event in results:
                    logger.info(f"[{snapshot.symbol}] Event: {event.name}")

                    if event == EventCode.ENTRY:
                        self._open_trade(snapshot.symbol)

                    if event == EventCode.CLOSE:
                        self._close_trade(snapshot.symbol)

            except Exception as exception:
                logger.exception(f"Strategy execution error: {exception}")

            finally:
                self._snapshot_queue.task_done()

    async def _get_coins(self, symbols: Optional[list] = None) -> dict[str, Coin]:
        coins = {}

        if symbols:
            instruments, tickers = await asyncio.gather(
                asyncio.gather(
                    *(self._history_data_loader.load_instruments(self._config.category, symbol) for symbol in symbols)
                ),
                asyncio.gather(
                    *(self._history_data_loader.load_tickers(self._config.category, symbol) for symbol in symbols)
                )
            )

            instruments = [instrument for batch in instruments for instrument in batch]
            tickers = [ticker for batch in tickers for ticker in batch]

        else:
            instruments, tickers = await asyncio.gather(
                self._history_data_loader.load_instruments(self._config.category),
                self._history_data_loader.load_tickers(self._config.category)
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
                *[self._history_data_loader.load_instruments(self._config.category, symbol) for symbol in symbols]
            )

            instruments = [instrument for batch in instruments for instrument in batch]
        else:
            instruments = await self._history_data_loader.load_instruments(self._config.category)

        # Удаления монет, которых больше нет на бирже
        actual_symbols = set([instrument.symbol for instrument in instruments])
        for symbol in set(self._coins.keys()):
            if symbol not in actual_symbols:
                await self.unsubscribe_symbol(symbol)

                self._coins.pop(symbol, None)
                self._states.pop(symbol, None)

        # Обновление инструментов
        for instrument in instruments:
            if coin := self._coins.get(instrument.symbol):
                coin.update_instrument(instrument)
            else:
                # Если новый инструмент - добавляем монету
                tickers = await self._history_data_loader.load_tickers(self._config.category, instrument.symbol)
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

                        klines, open_interests, funding_rates, cvds = await asyncio.gather(
                            self._market_service.database.klines.get(
                                instrument.symbol,
                                self._config.memory_length
                            ),
                            self._market_service.database.open_interests.get(
                                instrument.symbol,
                                self._config.memory_length
                            ),
                            self._market_service.database.funding_rates.get(
                                instrument.symbol,
                                self._config.memory_length
                            ),
                            self._market_service.database.cvds.get(
                                instrument.symbol,
                                self._config.memory_length
                            )
                        )

                        coin.extend_klines(klines)
                        coin.extend_open_interests(open_interests)
                        coin.extend_funding_rates(funding_rates)
                        coin.extend_cvds(cvds)

                    coin.is_actual = is_actual

        logger.info("All instruments updated")

    async def _worker_monitor_connections(self) -> None:
        logger.info("WebSocket watchdog started")

        while self._running:
            try:
                async with self._connection_lock:
                    connections = list(self._ws_connections)

                for ws in connections:

                    async with self._connection_lock:
                        ws_lock = self._ws_locks.get(ws)

                    if ws_lock is None:
                        continue

                    async with ws_lock:

                        async with self._connection_lock:
                            if not self._running or ws not in self._ws_connections:
                                continue

                        try:
                            connected = await asyncio.to_thread(ws.is_connected)
                        except Exception: # noqa
                            logger.exception("WebSocket connection check failed")
                            connected = False

                        now = time.monotonic()

                        async with self._connection_lock:
                            if not self._running or ws not in self._ws_connections:
                                continue

                            if connected:
                                self._ws_down_since.pop(ws, None)
                                self._ws_retry_after.pop(ws, None)
                                continue

                            down_since = self._ws_down_since.setdefault(ws, now)
                            disconnected_for = now - down_since

                            if disconnected_for < self._config.ws_reconnect_timeout:
                                continue

                            retry_after = self._ws_retry_after.get(ws, 0)

                            if now < retry_after:
                                continue

                    await self._reconnect_websocket(ws)

                await asyncio.sleep(self._config.ws_monitor_interval)

            except asyncio.CancelledError:
                raise

            except Exception: # noqa
                logger.exception("WebSocket watchdog error")
                await asyncio.sleep(self._config.ws_monitor_interval)

        logger.info("WebSocket watchdog stopped")

    async def _reconnect_websocket(self, ws: WebSocket) -> None:

        async with self._connection_lock:
            ws_lock = self._ws_locks.get(ws)

        if ws_lock is None:
            return None

        async with ws_lock:

            async with self._connection_lock:
                current_symbols = self._ws_connections.get(ws)

                if not current_symbols or not self._running:
                    return None

                symbols = set(current_symbols)

                disconnected_for = time.monotonic() - self._ws_down_since.get(ws, time.monotonic())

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
                except Exception: # noqa
                    logger.exception("Error closing dead WebSocket")

                # Создаём новое соединение.
                new_ws = await asyncio.to_thread(self._create_connection, sorted(symbols))

                registered = False

                async with self._connection_lock:
                    current_symbols = self._ws_connections.get(ws)

                    if self._running and current_symbols is not None:
                        self._ws_connections.pop(ws)

                        self._ws_connections[new_ws] = current_symbols

                        # Передаём блокировку новому соединению.
                        self._ws_locks.pop(ws, None)
                        self._ws_locks[new_ws] = ws_lock

                        self._ws_down_since.pop(ws, None)
                        self._ws_retry_after.pop(ws, None)

                        registered = True

                if not registered:
                    await asyncio.to_thread(new_ws.exit)
                    return None

                logger.info(
                    "WebSocket successfully restored: symbols=%d",
                    len(symbols)
                )

            except Exception: # noqa
                if new_ws is not None:
                    try:
                        await asyncio.to_thread(new_ws.exit)
                    except Exception: # noqa
                        logger.exception("Error closing failed replacement WebSocket")

                async with self._connection_lock:
                    if ws in self._ws_connections:
                        self._ws_retry_after[ws] = time.monotonic() + self._config.ws_retry_delay

                logger.exception("WebSocket recovery failed: symbols=%s", sorted(symbols))

    def _create_connection(self, symbols: list[str]) -> WebSocket:
        ws = WebSocket(
            testnet=self._config.trading_mode == TradingMode.TESTNET,
            demo=self._config.trading_mode == TradingMode.DEMO,
            channel_type=self._config.category.value
        )

        ws.subscribe(
            f"kline.{self._config.interval.value}.{{symbol}}",
            self.handle_kline,
            symbols
        )

        ws.subscribe(
            "publicTrade.{symbol}",
            self.handle_trade,
            symbols
        )

        ws.subscribe(
            "tickers.{symbol}",
            self.handle_ticker,
            symbols
        )

        return ws

    def _process_trade(self, msg: dict) -> None:
        topic = msg.get("topic", "")
        symbol = topic.removeprefix("publicTrade.")

        if symbol not in self._coins:
            return None

        data = msg.get("data")
        if not data:
            return None

        state = self._states.get(symbol)
        if not state:
            state = self._create_state(symbol)

        for trade in data:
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

        state = self._states.get(symbol)
        if not state:
            state = self._create_state(symbol)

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

        kline = Kline(
            timestamp=datetime.fromtimestamp(int(data.get("start")) / 1000, timezone.utc),
            open=Decimal(data.get("open")),
            high=Decimal(data.get("high")),
            low=Decimal(data.get("low")),
            close=Decimal(data.get("close")),
            volume=Decimal(data.get("volume")),
            turnover=Decimal(data.get("turnover"))
        )

        state = self._states.get(symbol)
        if not state:
            state = self._create_state(symbol)

        state.set_kline(kline)

        self._update_data(symbol)

        if data.get("confirm"):
            self._close_period(symbol)

    def handle_trade(self, msg: dict) -> None:
        self._enqueue(self._market_queue, EventType.TRADE, msg)

    def handle_ticker(self, msg: dict) -> None:
        self._enqueue(self._market_queue, EventType.TICKER, msg)

    def handle_kline(self, msg: dict) -> None:
        self._enqueue(self._market_queue, EventType.KLINE, msg)

    async def subscribe_symbol(self, symbol: str) -> None:
        while self._running:

            # Проверяем наличие символа и выбираем подходящий сокет.
            async with self._connection_lock:
                if any(symbol in symbols for symbols in self._ws_connections.values()):
                    return None

                ws = next(
                    (
                        ws for ws, symbols in self._ws_connections.items()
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

                        if any(symbol in symbols for symbols in self._ws_connections.values()):
                            return None

                        ws = next(
                            (
                                ws for ws, symbols in self._ws_connections.items()
                                if len(symbols) < self._config.max_subscribe_size
                            ),
                            None
                        )

                    # Если появилось свободное соединение, повторяем цикл.
                    if ws is not None:
                        continue

                    new_ws = await asyncio.to_thread(
                        self._create_connection,
                        [symbol]
                    )

                    registered = False

                    async with self._connection_lock:
                        if self._running:
                            if not any(
                                    symbol in symbols
                                    for symbols in self._ws_connections.values()
                            ):
                                self._ws_connections[new_ws] = {symbol}
                                self._ws_locks[new_ws] = asyncio.Lock()
                                registered = True

                    if not registered:
                        await asyncio.to_thread(new_ws.exit)
                        return

                    logger.info(f"New WebSocket #{len(self._ws_connections)} created for {symbol}")
                    return None

            # Работаем с выбранным соединением независимо от остальных.
            async with ws_lock:

                async with self._connection_lock:
                    if not self._running:
                        return None

                    symbols = self._ws_connections.get(ws)

                    # Сокет мог быть заменён во время ожидания блокировки.
                    if symbols is None:
                        continue

                    if symbol in symbols:
                        return

                    if len(symbols) >= self._config.max_subscribe_size:
                        continue

                # Глобальная блокировка здесь уже не удерживается.
                ws.subscribe("tickers.{symbol}", self.handle_ticker, [symbol])
                ws.subscribe("publicTrade.{symbol}", self.handle_trade, [symbol])
                ws.subscribe(f"kline.{self._config.interval.value}.{{symbol}}", self.handle_kline, [symbol])

                async with self._connection_lock:
                    self._ws_connections[ws].add(symbol)

                logger.info(
                    f"WebSocket #{len(self._ws_connections)} - Symbol added: {symbol}, "
                    f"symbols={len(self._ws_connections[ws])}",
                )

                return None

    async def unsubscribe_symbol(self, symbol: str) -> None:
        while True:

            async with self._connection_lock:
                ws = next(
                    (
                        ws for ws, symbols in self._ws_connections.items()
                        if symbol in symbols
                    ),
                    None
                )

                if ws is None:
                    return None

                ws_lock = self._ws_locks.setdefault(ws, asyncio.Lock())

            async with ws_lock:

                async with self._connection_lock:
                    symbols = self._ws_connections.get(ws)

                    # Соединение могло быть заменено при восстановлении.
                    if symbols is None:
                        continue

                    if symbol not in symbols:
                        return None

                # Отписываемся без глобальной блокировки.
                ws.unsubscribe(f"tickers.{symbol}")
                ws.unsubscribe(f"publicTrade.{symbol}")
                ws.unsubscribe(f"kline.{self._config.interval.value}.{symbol}")

                async with self._connection_lock:
                    symbols = self._ws_connections.get(ws)

                    if symbols is None:
                        continue

                    symbols.discard(symbol)

                    remaining = len(symbols)
                    empty = not symbols

                    if empty:
                        self._ws_connections.pop(ws, None)
                        self._ws_locks.pop(ws, None)
                        self._ws_down_since.pop(ws, None)
                        self._ws_retry_after.pop(ws, None)

                logger.info("Symbol removed: %s, socket_symbols=%d", symbol, remaining)

                if empty:
                    await asyncio.to_thread(ws.exit)
                    logger.info("Empty WebSocket closed")

                return None

    async def start(self, symbols: Optional[list] = None) -> None:
        if self._running:
            logger.warning("Market data stream already running")
            return None

        await self._market_service.start()

        await self._trade_data_service.start()

        self._coins = await self._get_coins(symbols)

        symbols_to_subscribe = list(self._coins)
        if not symbols_to_subscribe:
            logger.warning("No symbols to subscribe")

            await self._market_service.stop()
            await self._trade_data_service.stop()

            return None

        self._loop = asyncio.get_running_loop()
        self._running = True

        logger.info(
            f"Starting market stream: "
            f"{len(symbols_to_subscribe)} symbols, "
            f"{sum([coin.is_actual for coin in self._coins.values()])} actual symbols, "
            f"interval={self._config.interval.value}m, "
            f"chunk={self._config.max_subscribe_size}"
        )

        self._market_data_task = asyncio.create_task(
            self._worker_market_data(),
            name="market-data-worker"
        )

        self._strategy_executor_task = asyncio.create_task(
            self._worker_strategy_executor(),
            name="strategy-executor-worker"
        )

        self._instruments_updater_task = asyncio.create_task(
            self._worker_instruments_updater(symbols),
            name="instruments-updater-worker"
        )

        self._connection_monitor_task = asyncio.create_task(
            self._worker_monitor_connections(),
            name="websocket-watchdog-worker"
        )

        self._strategy_executor = ThreadPoolExecutor(
            max_workers=self._config.strategy_workers,
            thread_name_prefix="strategy-executor"
        )

        downloads = self.merge_requirements(*[strategy.downloads for strategy in self._strategies])

        actual_symbols = set([coin.instrument.symbol for coin in self._coins.values() if coin.is_actual])
        for start in range(0, len(symbols_to_subscribe), self._config.max_subscribe_size):
            chunk = symbols_to_subscribe[start:start + self._config.max_subscribe_size]

            if downloads:
                for symbol in chunk:
                    if symbol not in actual_symbols:
                        # Подписываемся на рыночные данные
                        await self.subscribe_symbol(symbol)
                    else:
                        tasks = {}
                        if DataType.KLINE in downloads:
                            tasks[DataType.KLINE] = self._history_data_loader.load_klines(
                                symbol,
                                self._config.interval.kline_interval,
                                downloads.get(DataType.KLINE)
                            )

                        if DataType.OPEN_INTEREST in downloads:
                            if self._config.interval.oi_interval:
                                tasks[DataType.KLINE] = self._history_data_loader.load_open_interest(
                                    symbol,
                                    self._config.interval.oi_interval,
                                    downloads.get(DataType.KLINE)
                                )

                        objects = await asyncio.gather(*tasks.values())

                        coin = self._coins.get(symbol)
                        for task, values in zip(tasks, objects):
                            if coin.is_actual:
                                if task == DataType.KLINE:
                                    coin.extend_klines(values)

                                if task == DataType.OPEN_INTEREST:
                                    coin.extend_open_interests(values)

                            open_timestamp, close_timestamp = self.get_period(
                                datetime.now(tz=timezone.utc),
                                self._config.interval
                            )

                            if values[-1].timestamp == open_timestamp:
                                self._market_service.writer.add_many(symbol, values[:-1])
                            else:
                                self._market_service.writer.add_many(symbol, values)

                        # Подписываемся на рыночные данные
                        await self.subscribe_symbol(symbol)

            else:
                ws = await asyncio.to_thread(self._create_connection, chunk)

                async with self._connection_lock:
                    self._ws_connections[ws] = set(chunk)
                    self._ws_locks[ws] = asyncio.Lock()

                logger.info(f"WebSocket #{len(self._ws_connections)}: {len(chunk)} symbols")

        logger.info(f"Market stream started: {len(self._ws_connections)} WebSockets")

    async def stop(self) -> None:
        if not self._running:
            return None

        logger.info("Stopping market data stream...")

        self._running = False

        # Останавливаем обновление инструментов.
        if self._instruments_updater_task:
            self._instruments_updater_task.cancel()

            try:
                await self._instruments_updater_task
            except asyncio.CancelledError:
                pass

            self._instruments_updater_task = None

        # Останавливаем watchdog.
        if self._connection_monitor_task:
            await self._connection_monitor_task
            self._connection_monitor_task = None

        async with self._connection_lock:
            connections = [(ws, self._ws_locks.get(ws)) for ws in self._ws_connections]

        for ws, ws_lock in connections:
            if ws_lock is None:
                continue

            async with ws_lock:
                try:
                    await asyncio.to_thread(ws.exit)
                except Exception: # noqa
                    logger.exception("Error closing WebSocket")

        async with self._connection_lock:
            self._ws_connections.clear()
            self._ws_locks.clear()
            self._ws_down_since.clear()
            self._ws_retry_after.clear()

        await self._market_queue.join()

        if self._market_data_task:
            await self._market_queue.put(None)
            await self._market_data_task
            self._market_data_task = None

        await self._snapshot_queue.join()

        if self._strategy_executor_task is not None:
            await self._snapshot_queue.put(None)
            await self._strategy_executor_task
            self._strategy_executor_task = None

        if self._strategy_executor:
            self._strategy_executor.shutdown(wait=True)
            self._strategy_executor = None

        self._coins.clear()
        self._states.clear()
        self._accounts.clear()

        await self._market_service.stop()

        await self._trade_data_service.stop()

        self._loop = None

        logger.info("Market data stream stopped")
