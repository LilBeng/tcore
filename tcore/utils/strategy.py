import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional

from tcore.models.coin import CoinSnapshot
from tcore.models.enums import MarketInterval, DataType, OrderSide, PositionIdx


@dataclass(frozen=True, slots=True)
class Object:
    type: DataType
    interval: MarketInterval
    started_count: Optional[int] = None


class BaseStrategy(ABC):
    def __init__(
            self,
            interval: MarketInterval,
            name: str,
            side: OrderSide,
            stop_loss_percent: float,
            take_profit_percent: float,
            objects: list[Object]
    ) -> None:
        self._interval = interval
        self._name = name
        self._side = side
        self._stop_loss_percent = stop_loss_percent
        self._take_profit_percent = take_profit_percent

        self._objects = objects

        self._id = uuid.uuid4()

    @property
    def id(self) -> uuid.UUID:
        return self._id

    @property
    def name(self) -> str:
        return self._name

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
    def position_idx(self) -> PositionIdx:
        return PositionIdx.ONE_WAY

    @property
    def objects(self) -> list[Object]:
        return self._objects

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

    # @staticmethod
    # def get_value_changes(
    #         snapshot: CoinSnapshot,
    #         value_type: ValueType,
    #         interval: MarketInterval,
    #         length: int,
    # ) -> list[Decimal]:
    #
    #     if value_type in [ValueType.PRICE, ValueType.VOLUME_SMA_9]:
    #         data_type = DataType.KLINE
    #     elif value_type == ValueType.OPEN_INTEREST:
    #         data_type = DataType.OPEN_INTEREST
    #     elif value_type == ValueType.CVD:
    #         data_type = DataType.CVD
    #     elif value_type == ValueType.FUNDING_RATE:
    #         data_type = DataType.FUNDING_RATE
    #     else:
    #         return []
    #
    #     values = []
    #
    #     array = snapshot.aggregate(data_type, interval)
    #     if value_type == ValueType.VOLUME_SMA_9:
    #         array = calculate_sma([obj.volume for obj in array], 9)
    #
    #     for obj in array[-length - 1:]:
    #         if value_type == ValueType.PRICE:
    #             values.append(obj.close) # noqa
    #         elif value_type == ValueType.VOLUME_SMA_9:
    #             values.append(obj)
    #         elif value_type == ValueType.OPEN_INTEREST:
    #             values.append(obj.single_open_interest) # noqa
    #         elif value_type == ValueType.CVD:
    #             values.append(obj.close) # noqa
    #         elif value_type == ValueType.FUNDING_RATE:
    #             values.append(obj.value) # noqa
    #         else:
    #             return []
    #
    #     changes = []
    #     for previous, current in zip(values, values[1:]):
    #         if not previous:
    #             changes.append(Decimal(0))
    #         else:
    #             changes.append((current - previous) / previous * 100)
    #     return changes

    @abstractmethod
    def execute(self, snapshot: CoinSnapshot) -> bool:
        ...


class LongStrategy(BaseStrategy):
    def __init__(
            self,
            interval: MarketInterval,
            stop_loss_percent: float,
            take_profit_percent: float,
            objects: list[Object]
    ) -> None:
        super().__init__(interval, "Long strategy", OrderSide.BUY, stop_loss_percent, take_profit_percent, objects)

        self._tracking: set[str] = set()

    def execute(self, snapshot: CoinSnapshot) -> bool:
        return True


class ShortStrategy(BaseStrategy):
    def __init__(
            self,
            interval: MarketInterval,
            stop_loss_percent: float,
            take_profit_percent: float,
            objects: list[Object]
    ) -> None:
        super().__init__(interval, "Short strategy", OrderSide.SELL, stop_loss_percent, take_profit_percent, objects)

        self._tracking: set[str] = set()

    def execute(self, snapshot: CoinSnapshot) -> bool:
        return True
