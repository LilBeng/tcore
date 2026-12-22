from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from tcore.models.enums import TradingMode


@dataclass(slots=True)
class TradeAccount:
    id: int
    is_active: bool = False

    trading_mode: TradingMode = TradingMode.LIVE    # Режим торговли

    api_key: Optional[str] = None
    api_secret_key: Optional[str] = None

    risk_percent: float = 3                         # Риск на одну сделку в %
    max_position_percent: float = 1                 # Максимальный размер позиции в %
    max_daily_loss_percent: float = 1               # Дневной лимит убытка в %
    max_open_positions: int = 5                     # Максимальное количество одновременно открытых позиций

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
