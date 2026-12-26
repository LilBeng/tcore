from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from tcore.models.enums import Category, PositionIdx, OrderSide, OrderStatus


@dataclass(slots=True)
class OrderReceipt:
    order_id: str                  # ID заявки от Bybit
    order_link_id: str             # Наш идентификатор заявки

    @classmethod
    def from_api(cls, data: dict) -> "OrderReceipt":
        return cls(
            order_id=data["orderId"],
            order_link_id=data["orderLinkId"]
        )


@dataclass(slots=True)
class ExchangePosition:
    symbol: str                             # Торговый инструмент
    side: Optional[OrderSide]               # Направление позиции
    position_idx: PositionIdx               # Индекс позиции Bybit

    qty: Decimal                            # Фактический объём позиции
    entry_price: Optional[Decimal]          # Средняя цена входа
    mark_price: Optional[Decimal]           # Mark Price
    unrealized_pnl: Optional[Decimal]       # Нереализованный PnL

    stop_loss: Optional[Decimal]            # Цена Stop Loss
    take_profit: Optional[Decimal]          # Цена Take Profit

    updated_at: datetime                    # Время последнего обновления

    @classmethod
    def from_api(cls, data: dict) -> "ExchangePosition":
        return cls(
            symbol=data["symbol"],
            side=OrderSide(data["side"]) if data.get("side") else None,
            position_idx=PositionIdx(int(data["positionIdx"])),
            qty=Decimal(data["size"]),
            entry_price=Decimal(data["avgPrice"]) if data.get("avgPrice") else None,
            mark_price=Decimal(data["markPrice"]) if data.get("markPrice") else None,
            unrealized_pnl=Decimal(data["unrealisedPnl"]) if data.get("unrealisedPnl") else None,
            stop_loss=Decimal(data["stopLoss"]) if data.get("stopLoss") else None,
            take_profit=Decimal(data["takeProfit"]) if data.get("takeProfit") else None,
            updated_at=datetime.fromtimestamp(int(data["updatedTime"]) / 1000, timezone.utc)
        )


@dataclass(slots=True)
class TradeOrder:
    order_id: str                       # ID заявки от Bybit
    order_link_id: str                  # Наш идентификатор заявки

    symbol: str                         # Торговый инструмент
    side: OrderSide                     # BUY / SELL
    position_idx: PositionIdx           # Индекс позиции

    qty: Decimal                        # Запрошенный объём
    executed_qty: Decimal               # Фактически исполненный объём
    average_price: Optional[Decimal]    # Средняя цена исполнения

    status: OrderStatus                 # Статус заявки Bybit
    reduce_only: bool                   # Только уменьшение позиции

    created_at: datetime                # Время создания заявки
    updated_at: datetime                # Время последнего обновления

    @classmethod
    def from_api(cls, data: dict) -> "TradeOrder":
        return cls(
            order_id=data["orderId"],
            order_link_id=data.get("orderLinkId", ""),
            symbol=data["symbol"],
            side=OrderSide(data["side"]),
            position_idx=PositionIdx(int(data["positionIdx"])),
            qty=Decimal(data["qty"]),
            executed_qty=Decimal(data["cumExecQty"]),
            average_price=Decimal(data["avgPrice"]) if data.get("avgPrice") else None,
            status=OrderStatus(data["orderStatus"]),
            reduce_only=bool(data["reduceOnly"]),
            created_at=datetime.fromtimestamp(int(data["createdTime"]) / 1000, timezone.utc),
            updated_at=datetime.fromtimestamp(int(data["updatedTime"]) / 1000, timezone.utc)
        )


@dataclass(slots=True)
class ClosedPnL:
    order_id: str
    symbol: str
    side: OrderSide
    closed_size: Decimal
    closed_pnl: Decimal
    open_fee: Decimal
    close_fee: Decimal
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_api(cls, data: dict) -> "ClosedPnL":
        return cls(
            order_id=data["orderId"],
            symbol=data["symbol"],
            side=OrderSide(data["side"]),
            closed_size=Decimal(data["closedSize"]),
            closed_pnl=Decimal(data["closedPnl"]),
            open_fee=Decimal(data.get("openFee", "0")),
            close_fee=Decimal(data.get("closeFee", "0")),
            created_at=datetime.fromtimestamp(
                int(data["createdTime"]) / 1000, timezone.utc
            ),
            updated_at=datetime.fromtimestamp(
                int(data["updatedTime"]) / 1000, timezone.utc
            )
        )


@dataclass(slots=True)
class TradeExecution:
    execution_id: str
    order_id: str
    order_link_id: str

    symbol: str
    side: OrderSide

    price: Decimal
    qty: Decimal
    closed_size: Decimal
    fee: Decimal
    realized_pnl: Decimal

    fee_currency: str
    timestamp: datetime

    @classmethod
    def from_api(cls, data: dict) -> "TradeExecution":
        return cls(
            execution_id=data["execId"],
            order_id=data["orderId"],
            order_link_id=data.get("orderLinkId", ""),
            symbol=data["symbol"],
            side=OrderSide(data["side"]),
            price=Decimal(data["execPrice"]),
            qty=Decimal(data["execQty"]),
            closed_size=Decimal(data.get("closedSize", "0")),
            fee=Decimal(data["execFee"]),
            realized_pnl=Decimal(data.get("execPnl", "0")),
            fee_currency=data.get("feeCurrency", ""),
            timestamp=datetime.fromtimestamp(int(data["execTime"]) / 1000, timezone.utc)
        )


@dataclass(slots=True)
class WalletBalance:
    total_equity: Decimal
    wallet_balance: Decimal
    available_balance: Decimal

    @classmethod
    def from_api(cls, data: dict) -> "WalletBalance":
        return cls(
            total_equity=Decimal(data["totalEquity"]),
            wallet_balance=Decimal(data["totalWalletBalance"]),
            available_balance=Decimal(data.get("totalAvailableBalance") or "0"),
        )
