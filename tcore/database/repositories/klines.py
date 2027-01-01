from tcore.database.models import KlineObjectDAO
from tcore.database.repositories.base import BaseRepository
from tcore.models.enums import MarketInterval
from tcore.models.market import Kline


class KlineRepository(BaseRepository[KlineObjectDAO, Kline]):
    model = KlineObjectDAO

    def _to_entity(self, model: KlineObjectDAO) -> Kline:
        return Kline(
            timestamp=model.timestamp,
            open=model.open,
            high=model.high,
            low=model.low,
            close=model.close,
            volume=model.volume,
            turnover=model.turnover
        )

    def _to_values(self, symbol: str, interval: MarketInterval, entity: Kline) -> dict:
        return {
            "symbol": symbol,
            "interval": interval,
            "timestamp": entity.timestamp,
            "open": entity.open,
            "high": entity.high,
            "low": entity.low,
            "close": entity.close,
            "volume": entity.volume,
            "turnover": entity.turnover
        }
