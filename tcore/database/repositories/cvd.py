from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select, case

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

    def _to_values(self, symbol: str, entity: CVD) -> dict:
        return {
            "symbol": symbol,
            "timestamp": entity.timestamp,
            "open": entity.open,
            "close": entity.close
        }

    async def get_periods(
            self,
            symbol: str,
            interval: MarketInterval,
            limit: Optional[int] = None,
    ) -> list[CVD]:
        period = self._get_period(interval).label("period")

        first = func.row_number().over(
            partition_by=period,
            order_by=self.model.timestamp.asc(),
        ).label("first")

        last = func.row_number().over(
            partition_by=period,
            order_by=self.model.timestamp.desc(),
        ).label("last")

        subquery = (
            select(
                self.model.timestamp,
                self.model.open,
                self.model.close,
                period,
                first,
                last
            )
            .where(self.model.symbol == symbol)
            .subquery()
        )

        statement = (
            select(
                subquery.c.period,
                func.max(
                    case((subquery.c.first == 1, subquery.c.open))
                ).label("open"),
                func.max(
                    case((subquery.c.last == 1, subquery.c.close))
                ).label("close")
            )
            .group_by(subquery.c.period)
            .order_by(subquery.c.period.desc())
        )

        if limit is not None:
            statement = statement.limit(limit)

        async with self._session_factory() as session:
            result = await session.execute(statement)
            rows = result.all()

        rows.reverse() # noqa

        return [
            CVD(
                timestamp=datetime.fromtimestamp(
                    row.period / 1000,
                    timezone.utc,
                ),
                open=row.open,
                close=row.close,
            )
            for row in rows
        ]
