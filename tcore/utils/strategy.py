import math
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Optional

from tcore.models.coin import CoinSnapshot
from tcore.models.enums import MarketInterval, DataType, OrderSide, PositionIdx
from tcore.utils.enums import Operator
from tcore.utils.indicator import calculate_ema, calculate_adx_series, calculate_chop
from tcore.utils.state import StrategyState
from tcore.utils.validator import Condition


@dataclass(frozen=True, slots=True)
class Object:
    type: DataType
    interval: MarketInterval
    started_count: Optional[int] = None


class BaseStrategy(ABC):
    def __init__(
            self,
            name: str,
            side: OrderSide,
            stop_loss: float,
            take_profit: float,
            interval: MarketInterval,
            objects: tuple[Object]
    ) -> None:
        self._name = name
        self._side = side
        self._stop_loss = stop_loss
        self._take_profit = take_profit
        self._interval = interval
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
    def stop_loss(self) -> float:
        return self._stop_loss

    @property
    def take_profit(self) -> float:
        return self._take_profit

    @property
    def position_idx(self) -> PositionIdx:
        return PositionIdx.ONE_WAY

    @property
    def objects(self) -> tuple[Object]:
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

    @abstractmethod
    def execute(self, snapshot: CoinSnapshot) -> bool:
        ...


class LongStrategy(BaseStrategy):
    def __init__(
            self,
            stop_loss: float,
            take_profit: float,
            interval: MarketInterval = MarketInterval.M1,
            objects: tuple[Object] = (
                    Object(DataType.KLINE, MarketInterval.H4, 260),
                    Object(DataType.KLINE, MarketInterval.M1, 50)
            ),
            max_history_length: int = 250,
            min_history_length: int = 50,
            ema_fast: int = 20,
            ema_slow: int = 50,
            adx_period: int = 14,
            adx_delta_period: int = 3,
            chop_period: int = 14,
            volume_period: int = 20,
            entry_min: float = 0.01,
            entry_max: float = 0.03,
            chop_condition: Condition = Condition(Operator.GE, 52),
            kline_age_condition: Condition = Condition(Operator.GE, timedelta(minutes=120))
    ) -> None:
        super().__init__( "Long strategy", OrderSide.BUY, stop_loss, take_profit, interval, objects)
        self._max_history_length = max_history_length
        self._min_history_length = min_history_length
        self._ema_fast = ema_fast
        self._ema_slow = ema_slow
        self._adx_period = adx_period
        self._adx_delta_period = adx_delta_period
        self._chop_period = chop_period
        self._volume_period = volume_period
        self._entry_min = entry_min
        self._entry_max = entry_max
        self._chop_condition = chop_condition
        self._kline_age_condition = kline_age_condition

        self._states: dict[str, tuple[datetime, StrategyState]] = {}

    def execute(self, snapshot: CoinSnapshot) -> bool:
        price = float(snapshot.ticker.last_price)
        ask = float(snapshot.ticker.ask_one_price)
        bid = float(snapshot.ticker.bid_one_price)

        # Проверка цены и лучших цен в стакане
        if not all(math.isfinite(value) and value > 0 for value in (price, ask, bid)):
            return False

        # Получаем 4-х часовые свечи (последня свеча - незакрытая)
        all_klines = snapshot.get_data(DataType.KLINE, MarketInterval.H4)
        if not all_klines:
            return False

        # Закрытые свечи
        closed_klines = all_klines[:-1]

        active_kline = all_klines[-1]

        if len(closed_klines) < self._min_history_length:
            return False

        # Цены свечей
        closes = [k.close for k in closed_klines]

        # Расчет показателей на закрытых свечах
        ema_fast = calculate_ema(closes, self._ema_fast)
        ema_slow = calculate_ema(closes, self._ema_slow)

        adx_values = calculate_adx_series(closed_klines, self._adx_period)
        chop = calculate_chop(closed_klines, self._chop_period)

        if ema_fast is None or ema_slow is None or len(adx_values) < (self._adx_delta_period + 1) or chop is None:
            return False

        # Фильтрация chop и время жизни активной свечи
        age_timedelta = datetime.now(timezone.utc) - active_kline.timestamp
        if not self._chop_condition.check(chop) or not self._kline_age_condition.check(age_timedelta):
            return False

        adx = adx_values[-1]

        # Разница три свечи назад
        adx_delta = adx_values[-1] - adx_values[-(self._adx_delta_period + 1)]

        # Коэффициенты сглаживания EMA
        fast_alpha = Decimal(2 / (self._ema_fast + 1))
        slow_alpha = Decimal(2 / (self._ema_slow + 1))

        cross = ((1 - slow_alpha) * ema_slow - (1 - fast_alpha) * ema_fast) / (fast_alpha - slow_alpha)
        level = (1 - fast_alpha) * ema_fast + fast_alpha * cross
        average_volume = sum(k.close for k in closed_klines[-self._volume_period:]) / self._volume_period

        if ema_fast > ema_slow or level <= 0:
            return False

        # Состояние хранится отдельно по символу и сбрасывается при начале новой H4
        state_target, state = self._states.get(snapshot.symbol, (None, StrategyState.NEW))
        if state_target != active_kline.timestamp:
            state = StrategyState.NEW
        elif state == StrategyState.ENTERED:
            return False

        # Сначала требуется увидеть цену ниже cross, затем зафиксировать переход выше его
        if price <= cross:
            state = StrategyState.BELOW
        elif state == StrategyState.BELOW:
            state = StrategyState.ARMED

        self._states[snapshot.symbol] = (active_kline.timestamp, state)
        if state != StrategyState.ARMED:
            return False

        # После ухода выше заданной - сигнал на этой свече помечается пропущенным
        if price > level * Decimal(1 + self._entry_max):
            self._states[snapshot.symbol] = (active_kline.timestamp, StrategyState.MISSED)
            return False

        # Если цена ниже, пропуск
        if price < level * Decimal(1 + self._entry_min):
            return False

        return True


class ShortStrategy(BaseStrategy):
    def __init__(
            self,
            stop_loss: float,
            take_profit: float,
            objects: tuple[Object],
            interval: MarketInterval,
    ) -> None:
        super().__init__("Short strategy", OrderSide.SELL, stop_loss, take_profit, interval, objects)

        self._tracking: set[str] = set()

    def execute(self, snapshot: CoinSnapshot) -> bool:
        return True
