from tcore.database.models import FundingRateObjectDAO
from tcore.database.repositories.base import BaseRepository
from tcore.models.enums import MarketInterval
from tcore.models.market import FundingRate


class FundingRateRepository(BaseRepository[FundingRateObjectDAO, FundingRate]):
    model = FundingRateObjectDAO

    def _to_entity(self, model: FundingRateObjectDAO) -> FundingRate:
        return FundingRate(
            timestamp=model.timestamp,
            value=model.value
        )

    def _to_values(self, symbol: str, interval: MarketInterval, entity: FundingRate) -> dict:
        return {
            "symbol": symbol,
            "interval": interval,
            "timestamp": entity.timestamp,
            "value": entity.value
        }
