from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from tcore.models.enums import Category, TradeStatus, PositionIdx, OrderSide


@dataclass(slots=True)
class TradePosition:
    id: str                                     # ID заявки
    account_id: int                             # ID торгового аккаунта
    symbol: str                                 # Торговый инструмент
    category: Category                          # Категория рынка

    side: OrderSide                             # Направление позиции
    position_idx: PositionIdx                   # Индекс позиции Bybit
    status: TradeStatus                         # Статус позиции

    qty: Decimal                                # Объём позиции

    entry_price: Optional[Decimal] = None       # Средняя цена входа
    stop_loss: Optional[Decimal] = None         # Цена Stop Loss
    take_profit: Optional[Decimal] = None       # Цена Take Profit
    exit_price: Optional[Decimal] = None        # Средняя цена выхода

    created_at: Optional[datetime] = None       # Время создания записи в БД
    opened_at: Optional[datetime] = None        # Время фактического открытия позиции
    closed_at: Optional[datetime] = None        # Время полного закрытия позиции
    updated_at: Optional[datetime] = None       # Время последнего обновления записи

    @property
    def pnl(self) -> Optional[Decimal]:
        if self.entry_price is None or self.exit_price is None:
            return None

        if self.side == OrderSide.BUY:
            return (self.exit_price - self.entry_price) * self.qty

        return (self.entry_price - self.exit_price) * self.qty
