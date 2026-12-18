from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from tcore.models.enums import OrderSide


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
