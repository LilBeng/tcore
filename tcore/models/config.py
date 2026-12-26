import os
from dataclasses import dataclass

from tcore.models.enums import Category, MarketInterval, TradingMode


@dataclass(slots=True)
class EngineConfig(object):
    # Databases
    trading_database_path: str                              # База данных торговля
    market_database_path: str                               # База данных данные

    # MarketDataDB
    max_records: int = 10_000                               # Максимальное количество хранимых записей
    buffer_size: int = 10                                   # Количество записей в буфере до пакетной записи
    flush_interval: int = 120                               # Максимальное время ожидания сброса буфера (сек.)
    position_interval: int = 30                             # Максимальное время обновления позиций (сек.)

    # Bybit
    public_trading_mode: TradingMode = TradingMode.LIVE     # Режим торговли
    category: Category = Category.LINEAR                    # Категория рынка Bybit
    interval: MarketInterval = MarketInterval.M5            # Интервал данных
    max_subscribe_size: int = 50                            # Максимальное количество символов в одном WebSocket

    # HTTP
    pool_connections: int = 100                             # Количество пулов HTTP-соединений
    pool_maxsize: int = 100                                 # Максимальное количество соединений в одном пуле
    backoff_factor: float = 0.1                             # Коэффициент увеличения задержки между HTTP-повторами
    max_retries: int = 3                                    # Максимальное количество повторных HTTP-запросов

    # Reconnect
    ws_monitor_interval: int = 2                            # Интервал проверки состояния WebSocket (сек.)
    ws_reconnect_timeout: int = 30                          # Таймаут ожидания восстановления WebSocket (сек.)
    ws_retry_delay: int = 5                                 # Задержка перед повторной попыткой подключения (сек.)

    # Update
    instruments_monitor_interval: int = 3600                # Интервал обновления списка торговых инструментов (сек.)

    # Memory
    memory_length: int = 2_500                              # Количество элементов в истории одного инструмента

    def __post_init__(self) -> None:
        os.makedirs(os.path.dirname(self.market_database_path), exist_ok=True)
        os.makedirs(os.path.dirname(self.trading_database_path), exist_ok=True)

        assert self.max_subscribe_size <= 50

    @property
    def market_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.market_database_path}"

    @property
    def trading_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.trading_database_path}"


@dataclass(slots=True)
class LocalDBConfig(object):
    path: str

    @property
    def url(self) -> str:
        return f"sqlite+aiosqlite:///{self.path}"
