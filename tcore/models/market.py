from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from tcore.models.enums import OrderSide, InstrumentStatus


@dataclass(slots=True)
class Trade:
    timestamp: datetime  # Current timestamp
    side: OrderSide
    size: Decimal
    price: Decimal

    @classmethod
    def from_api(cls, data: dict) -> "Trade":
        return cls(
            timestamp=datetime.fromtimestamp(int(data["T"]) / 1000, timezone.utc),
            side=OrderSide(str(data["S"])),
            size=Decimal(str(data["v"])),
            price=Decimal(str(data["p"]))
        )


@dataclass(slots=True)
class TradeHistory:
    exec_id: str
    price: Decimal
    size: Decimal
    side: OrderSide
    timestamp: datetime
    is_block_trade: bool
    is_rpi_trade: bool
    seq: str

    @classmethod
    def from_api(cls, data: dict) -> "TradeHistory":
        return cls(
            exec_id=data["execId"],
            price=Decimal(data["price"]),
            size=Decimal(data["size"]),
            side=OrderSide(data["side"]),
            timestamp=datetime.fromtimestamp(int(data["time"]) / 1000, timezone.utc),
            is_block_trade=data["isBlockTrade"],
            is_rpi_trade=data["isRPITrade"],
            seq=data["seq"]
        )

    @property
    def is_buy(self) -> bool:
        return self.side == OrderSide.BUY

    @property
    def is_sell(self) -> bool:
        return self.side == OrderSide.SELL

    @property
    def volume_usdt(self) -> Decimal:
        return self.price * self.size


@dataclass(slots=True)
class Ticker:
    timestamp: datetime  # Current time
    symbol: str

    last_price: Decimal
    bid_one_price: Decimal
    ask_one_price: Decimal
    index_price: Decimal
    mark_price: Decimal
    prev_price_24h: Decimal
    price_24h_pcnt: Decimal
    high_price_24h: Decimal
    low_price_24h: Decimal
    prev_price_1h: Decimal

    volume_24h: Decimal
    turnover_24h: Decimal

    open_interest: Decimal
    open_interest_value: Decimal
    single_open_interest: Decimal
    single_open_interest_value: Decimal

    funding_rate: Decimal

    @classmethod
    def from_api(cls, data: dict, timestamp: datetime = datetime.now(timezone.utc)) -> "Ticker":
        return cls(
            timestamp=timestamp,
            symbol=data["symbol"],
            last_price=Decimal(data["lastPrice"]),
            bid_one_price=Decimal(data["bid1Price"]),
            ask_one_price=Decimal(data["ask1Price"]),
            index_price=Decimal(data["indexPrice"]),
            mark_price=Decimal(data["markPrice"]),
            prev_price_24h=Decimal(data["prevPrice24h"]),
            price_24h_pcnt=Decimal(data["price24hPcnt"]),
            high_price_24h=Decimal(data["highPrice24h"]),
            low_price_24h=Decimal(data["lowPrice24h"]),
            prev_price_1h=Decimal(data["prevPrice1h"]),
            volume_24h=Decimal(data["volume24h"]),
            turnover_24h=Decimal(data["turnover24h"]),
            open_interest=Decimal(data["openInterest"]),
            open_interest_value=Decimal(data["openInterestValue"]),
            single_open_interest=Decimal(data["singleOpenInterest"]),
            single_open_interest_value=Decimal(data["singleOpenInterestValue"]),
            funding_rate=Decimal(data["fundingRate"] or "0")
        )


@dataclass(slots=True)
class OpenInterest:
    timestamp: datetime  # Close timestamp
    open_interest: Decimal
    single_open_interest: Decimal

    @classmethod
    def from_api(cls, data: dict) -> "OpenInterest":
        return cls(
            timestamp=datetime.fromtimestamp(int(data["timestamp"]) / 1000, timezone.utc),
            open_interest=Decimal(str(data["openInterest"])),
            single_open_interest=Decimal(str(data["singleOpenInterest"]))
        )


@dataclass(slots=True)
class Kline:
    timestamp: datetime  # Open timestamp
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    turnover: Decimal

    @classmethod
    def from_api(cls, data: list) -> "Kline":
        return cls(
            timestamp=datetime.fromtimestamp(int(data[0]) / 1000, timezone.utc),
            open=Decimal(str(data[1])),
            high=Decimal(str(data[2])),
            low=Decimal(str(data[3])),
            close=Decimal(str(data[4])),
            volume=Decimal(str(data[5])),
            turnover=Decimal(str(data[6]))
        )


@dataclass(slots=True)
class LeverageFilter:
    min_leverage: Decimal
    max_leverage: Decimal
    leverage_step: Decimal


@dataclass(slots=True)
class LotSizeFilter:
    min_qty: Decimal
    max_qty: Decimal
    qty_step: Decimal


@dataclass(slots=True)
class PriceFilter:
    min_price: Decimal
    max_price: Decimal
    tick_size: Decimal


@dataclass(slots=True)
class RiskParameters:
    ratio_x: Decimal
    ratio_y: Decimal


@dataclass(slots=True)
class Instrument:
    symbol: str
    status: InstrumentStatus
    base_coin: str
    quote_coin: str
    leverage_filter: LeverageFilter
    lot_size_filter: LotSizeFilter
    price_filter: PriceFilter
    funding_interval: int
    upper_funding_rate: Decimal
    lower_funding_rate: Decimal
    risk_parameters: RiskParameters

    @classmethod
    def from_api(cls, data: dict) -> "Instrument":
        return cls(
            symbol=data["symbol"],
            status=InstrumentStatus(data["status"]),
            base_coin=data["baseCoin"],
            quote_coin=data["quoteCoin"],
            leverage_filter=LeverageFilter(
                min_leverage=Decimal(data["leverageFilter"]["minLeverage"]),
                max_leverage=Decimal(data["leverageFilter"]["maxLeverage"]),
                leverage_step=Decimal(data["leverageFilter"]["leverageStep"])
            ),
            lot_size_filter=LotSizeFilter(
                min_qty=Decimal(data["lotSizeFilter"]["minOrderQty"]),
                max_qty=Decimal(data["lotSizeFilter"]["maxOrderQty"]),
                qty_step=Decimal(data["lotSizeFilter"]["qtyStep"])
            ),
            price_filter=PriceFilter(
                min_price=Decimal(data["priceFilter"]["minPrice"]),
                max_price=Decimal(data["priceFilter"]["maxPrice"]),
                tick_size=Decimal(data["priceFilter"]["tickSize"])
            ),
            funding_interval=int(data.get("fundingInterval", 480)),
            upper_funding_rate=Decimal(data["upperFundingRate"] or "0"),
            lower_funding_rate=Decimal(data["lowerFundingRate"] or "0"),
            risk_parameters=RiskParameters(
                ratio_x=Decimal(data["riskParameters"]["priceLimitRatioX"]),
                ratio_y=Decimal(data["riskParameters"]["priceLimitRatioY"])
            )
        )


@dataclass(slots=True)
class FundingRate:
    timestamp: datetime  # Close timestamp
    value: Decimal

    @classmethod
    def from_api(cls, data: dict) -> "FundingRate":
        return cls(
            timestamp=datetime.fromtimestamp(int(data["fundingRateTimestamp"]) / 1000, timezone.utc),
            value=Decimal(data["fundingRate"])
        )


@dataclass(slots=True)
class CVD:
    timestamp: datetime  # Open timestamp
    open: Decimal
    close: Decimal
