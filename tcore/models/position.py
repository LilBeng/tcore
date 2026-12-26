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

    stop_loss: Optional[Decimal] = None         # Цена Stop Loss
    take_profit: Optional[Decimal] = None       # Цена Take Profit

    entry_price: Optional[Decimal] = None       # Средняя цена входа в позицию
    exit_price: Optional[Decimal] = None        # Средняя цена выхода из позиции
    realized_pnl: Optional[Decimal] = None      # Реализованный финансовый результат по позиции до вычета комиссий
    entry_fee: Optional[Decimal] = None         # Суммарная комиссия за открытие позиции
    exit_fee: Optional[Decimal] = None          # Суммарная комиссия за закрытие позиции
    net_pnl: Optional[Decimal] = None           # Чистый финансовый результат с учётом комиссий за вход и выход

    created_at: Optional[datetime] = None       # Время создания записи в БД
    opened_at: Optional[datetime] = None        # Время фактического открытия позиции
    closed_at: Optional[datetime] = None        # Время полного закрытия позиции
    updated_at: Optional[datetime] = None       # Время последнего обновления записи
