import logging
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Optional

from tcore.models.cvd import CVD
from tcore.models.funding import FundingRate
from tcore.models.kline import Kline
from tcore.models.oi import OpenInterest
from tcore.models.tick import Ticker
from tcore.models.trade import Trade

from tcore.models.enums import OrderSide

_logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PeriodState:
    open_timestamp: datetime
    close_timestamp: datetime

    kline: Optional[Kline] = None
    ticker: Optional[Ticker] = None
    trades: list[Trade] = field(default_factory=list)

    _delta: Decimal = Decimal(0)

    @property
    def cvd(self) -> Optional[CVD]:
        if self.trades:
            delta = 0
            for trade in self.trades[:]:
                if trade.timestamp < self.close_timestamp:
                    if trade.side == OrderSide.BUY:
                        delta += trade.size
                    else:
                        delta -= trade.size

            return CVD(
                timestamp=self.open_timestamp,
                open=self._delta,
                close=self._delta + delta
            )

    @property
    def funding_rate(self) -> Optional[FundingRate]:
        if self.ticker:
            return FundingRate(
                timestamp=self.close_timestamp,
                value=self.ticker.funding_rate
            )

    @property
    def open_interest(self) -> Optional[OpenInterest]:
        if self.ticker:
            return OpenInterest(
                timestamp=self.close_timestamp,
                open_interest=self.ticker.open_interest,
                single_open_interest=self.ticker.single_open_interest
            )

    def set_kline(self, kline: Kline) -> None:
        self.kline = kline

    def set_ticker(self, ticker: Ticker) -> None:
        if ticker.timestamp <= self.close_timestamp:
            self.ticker = ticker

    def add_trade(self, trade: Trade) -> None:
        self.trades.append(trade)

    def close_period(self, open_timestamp: datetime, close_timestamp: datetime) -> None:
        self.kline = None
        self.ticker = None

        for trade in self.trades[:]:
            if trade.timestamp < open_timestamp:

                if trade.side == OrderSide.BUY:
                    self._delta += trade.size
                else:
                    self._delta -= trade.size

                self.trades.remove(trade)

        self.open_timestamp = open_timestamp
        self.close_timestamp = close_timestamp
