from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(slots=True)
class CVD:
    timestamp: datetime  # Open timestamp
    # open: Decimal
    # close: Decimal

    value: Decimal
