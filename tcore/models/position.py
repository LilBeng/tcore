from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from tcore.models.enums import Category, TradeSide, TradeStatus, PositionIdx


@dataclass(slots=True)
class TradePosition:
    id: Optional[int]
    account_id: int
    symbol: str
    category: Category
    side: TradeSide
    position_idx: PositionIdx
    status: TradeStatus

    initial_qty: Decimal
    qty: Decimal

    entry_price: Optional[Decimal] = None
    stop_loss: Optional[Decimal] = None
    take_profit: Optional[Decimal] = None
    exit_price: Optional[Decimal] = None

    entry_order_id: Optional[str] = None
    exit_order_id: Optional[str] = None

    entry_order_link_id: Optional[str] = None
    exit_order_link_id: Optional[str] = None

    created_at: Optional[datetime] = None
    opened_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
