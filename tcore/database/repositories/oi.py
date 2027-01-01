from tcore.database.models import OpenInterestObjectDAO
from tcore.database.repositories.base import BaseRepository
from tcore.models.enums import MarketInterval
from tcore.models.market import OpenInterest


class OpenInterestRepository(BaseRepository[OpenInterestObjectDAO, OpenInterest]):
    model = OpenInterestObjectDAO

    def _to_entity(self, model: OpenInterestObjectDAO) -> OpenInterest:
        return OpenInterest(
            timestamp=model.timestamp,
            open_interest=model.open_interest,
            single_open_interest=model.single_open_interest
        )

    def _to_values(self, symbol: str, interval: MarketInterval, entity: OpenInterest) -> dict:
        return {
            "symbol": symbol,
            "interval": interval,
            "timestamp": entity.timestamp,
            "open_interest": entity.open_interest,
            "single_open_interest": entity.single_open_interest
        }
