from tcore.database.models import CVDObjectDAO
from tcore.database.repositories.base import BaseRepository
from tcore.models.enums import MarketInterval
from tcore.models.market import CVD


class CVDRepository(BaseRepository[CVDObjectDAO, CVD]):
    model = CVDObjectDAO

    def _to_entity(self, model: CVDObjectDAO) -> CVD:
        return CVD(
            timestamp=model.timestamp,
            open=model.open,
            close=model.close
        )

    def _to_values(self, symbol: str, interval: MarketInterval, entity: CVD) -> dict:
        return {
            "symbol": symbol,
            "interval": interval,
            "timestamp": entity.timestamp,
            "open": entity.open,
            "close": entity.close
        }
