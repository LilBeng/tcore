from bisect import bisect_left
from dataclasses import field, dataclass
from operator import attrgetter
from typing import Union, TypeAlias, Self

from tcore.models.enums import DataType, MarketInterval
from tcore.models.market import Kline, OpenInterest, FundingRate, CVD, Instrument, Ticker

Data: TypeAlias = Union[Kline, OpenInterest, FundingRate, CVD]


@dataclass(slots=True)
class Coin:
    instrument: Instrument
    ticker: Ticker
    klines: dict[MarketInterval, list[Kline]] = field(default_factory=dict)
    open_interests: dict[MarketInterval, list[OpenInterest]] = field(default_factory=dict)
    funding_rates: dict[MarketInterval, list[FundingRate]] = field(default_factory=dict)
    cvds: dict[MarketInterval, list[CVD]] = field(default_factory=dict)
    max_len: int = 500
    is_actual: bool = True

    def set_max_len(self, max_len: int) -> None:
        self.max_len = max_len

        for storage in (self.klines, self.open_interests, self.funding_rates, self.cvds):
            for data in storage.values():
                self._trim(data)

    def clear(self) -> None:
        self.klines.clear()
        self.open_interests.clear()
        self.funding_rates.clear()
        self.cvds.clear()

    def update_instrument(self, instrument: Instrument) -> None:
        self.instrument = instrument

    def update_ticker(self, ticker: Ticker) -> None:
        self.ticker = ticker

    def add_kline(self, interval: MarketInterval, kline: Kline) -> None:
        self._add(self.klines.setdefault(interval, []), kline)

    def add_open_interest(self, interval: MarketInterval, data: OpenInterest) -> None:
        self._add(self.open_interests.setdefault(interval, []), data)

    def add_funding_rate(self, interval: MarketInterval, data: FundingRate) -> None:
        self._add(self.funding_rates.setdefault(interval, []), data)

    def add_cvd(self, interval: MarketInterval, data: CVD) -> None:
        self._add(self.cvds.setdefault(interval, []), data)

    def extend_klines(self, interval: MarketInterval, data: list[Kline]) -> None:
        self._extend(self.klines, interval, data)

    def extend_open_interests(self, interval: MarketInterval, data: list[OpenInterest]) -> None:
        self._extend(self.open_interests, interval, data)

    def extend_funding_rates(self, interval: MarketInterval, data: list[FundingRate]) -> None:
        self._extend(self.funding_rates, interval, data)

    def extend_cvds(self, interval: MarketInterval, data: list[CVD]) -> None:
        self._extend(self.cvds, interval, data)

    def _extend(self, storage: dict, interval: MarketInterval, items: list[Data]) -> None:
        if not items:
            return

        data = storage.setdefault(interval, [])
        data[:] = self._merge(data, items)

    def _trim(self, data: list[Data]) -> None:
        if len(data) > self.max_len:
            if self.max_len > 0:
                del data[:-self.max_len]
            else:
                data.clear()

    def _add(self, data: list[Data], obj: Data) -> None:
        if not data or obj.timestamp > data[-1].timestamp:
            data.append(obj)
        elif obj.timestamp == data[-1].timestamp:
            data[-1] = obj
        else:
            timestamps = [item.timestamp for item in data]
            pos = bisect_left(timestamps, obj.timestamp)

            if pos < len(data) and data[pos].timestamp == obj.timestamp:
                data[pos] = obj
            else:
                data.insert(pos, obj)

        self._trim(data)

    def _merge(self, data: list[Data], items: list[Data]) -> list[Data]:
        result = self._sorted(data, items)
        return result[-self.max_len:] if self.max_len > 0 else []

    @staticmethod
    def _sorted(data: list[Data], items: list[Data]) -> list[Data]:
        values = {item.timestamp: item for item in data}

        for item in items:
            values[item.timestamp] = item

        return sorted(values.values(), key=attrgetter("timestamp"))


@dataclass(frozen=True, slots=True)
class CoinSnapshot:
    symbol: str
    ticker: Ticker
    klines: dict[MarketInterval, list[Kline]]
    open_interests: dict[MarketInterval, list[OpenInterest]]
    funding_rates: dict[MarketInterval, list[FundingRate]]
    cvds: dict[MarketInterval, list[CVD]]

    @classmethod
    def from_coin(cls, coin: Coin) -> Self:
        return cls(
            symbol=coin.instrument.symbol,
            ticker=coin.ticker,
            klines={interval: data.copy() for interval, data in coin.klines.items()},
            open_interests={interval: data.copy() for interval, data in coin.open_interests.items()},
            funding_rates={interval: data.copy() for interval, data in coin.funding_rates.items()},
            cvds={interval: data.copy() for interval, data in coin.cvds.items()}
        )

    def get_data(self, data_type: DataType, interval: MarketInterval) -> list[Data]:
        match data_type:
            case DataType.KLINE:
                return self.klines.get(interval, [])
            case DataType.OPEN_INTEREST:
                return self.open_interests.get(interval, [])
            case DataType.FUNDING_RATE:
                return self.funding_rates.get(interval, [])
            case DataType.CVD:
                return self.cvds.get(interval, [])

        return []
