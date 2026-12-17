import os
from dataclasses import dataclass
from datetime import timedelta, datetime

from tcore.models.enums import Category, MarketInterval


@dataclass(slots=True)
class EngineConfig(object):
    # Update
    instruments_update_timedelta: timedelta         # Интервал обновления списка торговых инструментов
    strategy_workers: int                           # Количество потоков для выполнения стратегий

    # MarketDataDB
    database_folder_path: str                       # Путь к папке с файлами базы данных
    max_records: int = 50_000                       # Максимальное количество хранимых записей
    buffer_size: int = 60                           # Количество записей в буфере до пакетной записи
    flush_interval: int = 120                       # Максимальное время ожидания сброса буфера (сек.)

    # Bybit
    category: Category = Category.LINEAR            # Категория рынка Bybit
    interval: MarketInterval = MarketInterval.M5    # Интервал данных
    max_subscribe_size: int = 50                    # Максимальное количество символов в одном WebSocket-подключении

    # HTTP
    pool_connections: int = 100                     # Количество пулов HTTP-соединений
    pool_maxsize: int = 100                         # Максимальное количество соединений в одном пуле
    backoff_factor: float = 0.1                     # Коэффициент увеличения задержки между HTTP-повторами
    max_retries: int = 3                            # Максимальное количество повторных HTTP-запросов

    # Reconnect
    ws_monitor_interval: int = 2                    # Интервал проверки состояния WebSocket (сек.)
    ws_reconnect_timeout: int = 30                  # Таймаут ожидания восстановления WebSocket (сек.)
    ws_retry_delay: int = 5                         # Задержка перед повторной попыткой подключения (сек.)

    # Memory
    memory_length: int = 25_000                     # Количество элементов в истории одного инструмента

    # History
    history_length: int = 50                        # Количество исторических данных для загрузки одного инструмента

    def __post_init__(self) -> None:
        os.makedirs(os.path.dirname(self.database_folder_path), exist_ok=True)

        assert self.max_subscribe_size <= 50

    @property
    def url_datetime(self) -> str:
        filepath = os.path.join(self.database_folder_path, f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}")
        return f"sqlite+aiosqlite:///{filepath}"


@dataclass(slots=True)
class LocalDBConfig(object):
    path: str

    @property
    def url(self) -> str:
        return f"sqlite+aiosqlite:///{self.path}"
