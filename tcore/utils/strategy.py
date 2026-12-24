from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from functools import partial
from typing import DefaultDict

from tcore.models.coin import CoinSnapshot
from tcore.models.enums import MarketInterval, DataType, EventCode, ValueType, OrderSide, PositionIdx
from tcore.utils.indicator import sma


@dataclass(slots=True)
class StrategyData:
    symbols: str
    open_timestamp: datetime
    close_timestamp: datetime
    values: DefaultDict[MarketInterval, DefaultDict[ValueType, list[Decimal]]] = field(
        default_factory=partial(defaultdict, partial(defaultdict, list))
    )


class BaseStrategy(ABC):
    def __init__(
            self,
            interval: MarketInterval,
            side: OrderSide,
            stop_loss_percent: float,
            take_profit_percent: float,
            downloads: dict[DataType, int],
            position_idx: PositionIdx = PositionIdx.ONE_WAY
    ) -> None:
        self._interval = interval
        self._side = side
        self._stop_loss_percent = stop_loss_percent
        self._take_profit_percent = take_profit_percent

        self._downloads = downloads

        self._position_ids = position_idx

    @classmethod
    def name(cls) -> str:
        return cls.__name__

    @property
    def interval(self) -> MarketInterval:
        return self._interval

    @property
    def side(self) -> OrderSide:
        return self._side

    @property
    def stop_loss_percent(self) -> float:
        return self._stop_loss_percent

    @property
    def take_profit_percent(self) -> float:
        return self._take_profit_percent

    @property
    def downloads(self) -> dict[DataType, int]:
        return self._downloads

    @property
    def position_idx(self) -> PositionIdx:
        return self._position_ids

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
    def get_value_changes(
            snapshot: CoinSnapshot,
            value_type: ValueType,
            interval: MarketInterval,
            length: int,
    ) -> list[Decimal]:

        if value_type in [ValueType.PRICE, ValueType.VOLUME_SMA_9]:
            data_type = DataType.KLINE
        elif value_type == ValueType.OPEN_INTEREST:
            data_type = DataType.OPEN_INTEREST
        elif value_type == ValueType.CVD:
            data_type = DataType.CVD
        elif value_type == ValueType.FUNDING_RATE:
            data_type = DataType.FUNDING_RATE
        else:
            return []

        values = []

        array = snapshot.aggregate(data_type, interval)
        if value_type == ValueType.VOLUME_SMA_9:
            array = sma([obj.volume for obj in array], 9)

        for obj in array[-length - 1:]:
            if value_type == ValueType.PRICE:
                values.append(obj.close) # noqa
            elif value_type == ValueType.VOLUME_SMA_9:
                values.append(obj)
            elif value_type == ValueType.OPEN_INTEREST:
                values.append(obj.single_open_interest) # noqa
            elif value_type == ValueType.CVD:
                values.append(obj.value) # noqa
            elif value_type == ValueType.FUNDING_RATE:
                values.append(obj.value) # noqa
            else:
                return []

        changes = []
        for previous, current in zip(values, values[1:]):
            if not previous:
                changes.append(Decimal(0))
            else:
                changes.append((current - previous) / previous * 100)
        return changes

    @abstractmethod
    def execute(self, snapshot: CoinSnapshot) -> EventCode:
        ...

    def get_data(
            self,
            snapshot: CoinSnapshot,
            intervals: tuple = (MarketInterval.M5, MarketInterval.M15, MarketInterval.M30, MarketInterval.H1),
            length: int = 1
    ) -> StrategyData:

        open_timestamp, close_timestamp = self.get_period(datetime.now(tz=timezone.utc), self.interval)

        strategy_data = StrategyData(snapshot.symbol, open_timestamp, close_timestamp)
        for interval in intervals:
            for value_type in ValueType:
                strategy_data.values[interval][value_type] = self.get_value_changes(
                    snapshot,
                    value_type,
                    interval,
                    length
                )

        return strategy_data


class Strategy(BaseStrategy):
    def __init__(
            self,
            interval: MarketInterval,
            side: OrderSide,
            stop_loss_percent: float,
            take_profit_percent: float,
            downloads: dict[DataType, int],
            position_ids: PositionIdx = PositionIdx.ONE_WAY
    ) -> None:
        super().__init__(interval, side, stop_loss_percent, take_profit_percent, downloads, position_ids)

        self._tracking: set[str] = set()

    def execute(self, snapshot: CoinSnapshot) -> EventCode:
        return EventCode.WAITING
