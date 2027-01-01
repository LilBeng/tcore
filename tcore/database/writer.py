
import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import TypeAlias, Union, Optional

from tcore.database.repositories import (
    CVDRepository,
    FundingRateRepository,
    KlineRepository,
    OpenInterestRepository
)
from tcore.models.enums import MarketInterval
from tcore.models.market import Kline, OpenInterest, FundingRate, CVD

logger = logging.getLogger(__name__)

Record: TypeAlias = Union[Kline, OpenInterest, FundingRate, CVD]
BufferKey: TypeAlias = tuple[str, MarketInterval, type[Record]]


@dataclass(slots=True)
class DatabaseRecord:
    symbol: str
    interval: MarketInterval
    data: Record


class MarketDataDBWriter:
    def __init__(
        self,
        kline_repository: KlineRepository,
        open_interest_repository: OpenInterestRepository,
        funding_rate_repository: FundingRateRepository,
        cvd_repository: CVDRepository,
        buffer_size: int = 60,
        flush_interval: float = 120
    ):
        self._repositories = {
            Kline: kline_repository,
            OpenInterest: open_interest_repository,
            FundingRate: funding_rate_repository,
            CVD: cvd_repository
        }

        self._buffer_size = buffer_size
        self._flush_interval = flush_interval

        self._queue: asyncio.Queue[DatabaseRecord] = asyncio.Queue()
        self._buffers: defaultdict[BufferKey, list[Record]] = defaultdict(list)

        self._task: Optional[asyncio.Task] = None

    @staticmethod
    async def _cancel_task(task: Optional[asyncio.Task]) -> None:
        if task is None or task.done():
            return

        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def add(self, symbol: str, interval: MarketInterval, data: Record) -> None:
        self._queue.put_nowait(DatabaseRecord(symbol, interval, data))

    def add_many(self, symbol: str, interval: MarketInterval, data: list[Record]) -> None:
        for record in data:
            self._queue.put_nowait(DatabaseRecord(symbol, interval, record))

    async def write_many(self, symbol: str, interval: MarketInterval, data: list[Record]) -> None:
        if not data:
            return

        grouped: defaultdict[type[Record], list[Record]] = defaultdict(list)

        for record in data:
            grouped[type(record)].append(record)

        for data_type, records in grouped.items():
            repository = self._repositories[data_type]

            for start in range(0, len(records), self._buffer_size):
                batch = records[start:start + self._buffer_size]
                await repository.add_many(symbol, interval, batch)

    async def flush(self, symbol: str, interval: Optional[MarketInterval] = None) -> None:
        for (buffer_symbol, buffer_interval, data_type), buffer in list(self._buffers.items()):
            if buffer_symbol != symbol or (interval is not None and buffer_interval != interval):
                continue

            if buffer:
                await self._flush_buffer(buffer_symbol, buffer_interval, data_type, buffer)

    async def start(self) -> None:
        if self._task is not None:
            return

        self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        logger.info("Stopping Market values database writer...")

        if self._task is None:
            return

        await self._queue.join()
        await self._flush()

        await self._cancel_task(self._task)
        self._task = None

    async def _worker(self) -> None:
        try:
            logger.info("Market values database writer started")

            while True:
                try:
                    record = await asyncio.wait_for(
                        self._queue.get(),
                        timeout=self._flush_interval
                    )
                except asyncio.TimeoutError:
                    await self._flush()
                    continue

                try:
                    await self._add_to_buffer(record)
                finally:
                    self._queue.task_done()

        except asyncio.CancelledError:
            raise

    async def _add_to_buffer(self, record: DatabaseRecord) -> None:
        key = (record.symbol, record.interval, type(record.data))
        buffer = self._buffers[key]
        buffer.append(record.data)

        if len(buffer) >= self._buffer_size:
            await self._flush_buffer(
                record.symbol,
                record.interval,
                type(record.data),
                buffer
            )

    async def _flush(self) -> None:
        logger.debug("Write %s values buffers to DB...", len(self._buffers))

        for (symbol, interval, data_type), buffer in list(self._buffers.items()):
            if buffer:
                await self._flush_buffer(symbol, interval, data_type, buffer)

    async def _flush_buffer(
        self,
        symbol: str,
        interval: MarketInterval,
        data_type: type[Record],
        buffer: list[Record]
    ) -> None:
        logger.debug(
            "Write to DB: symbol=%s, interval=%s, type=%s, records=%s",
            symbol, interval.name, data_type.__name__, len(buffer)
        )

        repository = self._repositories[data_type]
        await repository.add_many(symbol, interval, buffer)
        buffer.clear()
