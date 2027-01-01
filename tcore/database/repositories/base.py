
from abc import abstractmethod
from datetime import datetime
from typing import Generic, TypeVar, Optional

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tcore.models.enums import MarketInterval

ModelT = TypeVar("ModelT")
EntityT = TypeVar("EntityT")


class BaseRepository(Generic[ModelT, EntityT]):
    model: type[ModelT]

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], max_records: int = 150_000) -> None:
        self._session_factory = session_factory
        self._max_records = max_records

    @abstractmethod
    def _to_entity(self, model: ModelT) -> EntityT:
        raise NotImplementedError

    @abstractmethod
    def _to_values(self, symbol: str, interval: MarketInterval, entity: EntityT) -> dict:
        raise NotImplementedError

    async def _trim(self, session: AsyncSession, symbol: str, interval: MarketInterval) -> None:
        subquery = (
            select(self.model.timestamp)
            .where(self.model.symbol == symbol, self.model.interval == interval)
            .order_by(self.model.timestamp.desc())
            .offset(self._max_records)
        )

        await session.execute(
            delete(self.model).where(
                self.model.symbol == symbol,
                self.model.interval == interval,
                self.model.timestamp.in_(subquery)
            )
        )

    async def add(self, symbol: str, interval: MarketInterval, entity: EntityT) -> None:
        await self.add_many(symbol, interval, [entity])

    async def add_many(self, symbol: str, interval: MarketInterval, entities: list[EntityT]) -> None:
        if not entities:
            return

        values = [self._to_values(symbol, interval, entity) for entity in entities]

        async with self._session_factory() as session:
            await session.execute(insert(self.model).values(values))
            await self._trim(session, symbol, interval)
            await session.commit()

    async def upsert(self, symbol: str, interval: MarketInterval, entity: EntityT) -> None:
        await self.upsert_many(symbol, interval, [entity])

    async def upsert_many(self, symbol: str, interval: MarketInterval, entities: list[EntityT]) -> None:
        if not entities:
            return

        values = [self._to_values(symbol, interval, entity) for entity in entities]

        statement = insert(self.model).values(values)

        update = {
            column.name: statement.excluded[column.name]
            for column in self.model.__table__.columns
            if column.name not in {"symbol", "interval", "timestamp"}
        }

        statement = statement.on_conflict_do_update(
            index_elements=["symbol", "interval", "timestamp"],
            set_=update
        )

        async with self._session_factory() as session:
            await session.execute(statement)
            await self._trim(session, symbol, interval)
            await session.commit()

    async def get(self, symbol: str, interval: MarketInterval, limit: Optional[int] = None) -> list[EntityT]:
        async with self._session_factory() as session:
            statement = (
                select(self.model)
                .where(self.model.symbol == symbol, self.model.interval == interval)
                .order_by(self.model.timestamp.desc())
            )

            if limit is not None:
                statement = statement.limit(limit)

            result = await session.scalars(statement)
            models = list(result.all())

        models.reverse()
        return [self._to_entity(model) for model in models]

    async def get_last(self, symbol: str, interval: MarketInterval) -> Optional[EntityT]:
        async with self._session_factory() as session:
            statement = (
                select(self.model)
                .where(self.model.symbol == symbol, self.model.interval == interval)
                .order_by(self.model.timestamp.desc())
                .limit(1)
            )

            model = await session.scalar(statement)

        return self._to_entity(model) if model else None

    async def get_range(self, symbol: str, interval: MarketInterval, start: datetime, end: datetime) -> list[EntityT]:
        async with self._session_factory() as session:
            statement = (
                select(self.model)
                .where(
                    self.model.symbol == symbol,
                    self.model.interval == interval,
                    self.model.timestamp >= start,
                    self.model.timestamp < end
                )
                .order_by(self.model.timestamp)
            )

            result = await session.scalars(statement)
            models = result.all()

        return [self._to_entity(model) for model in models]

    async def delete_before(self, symbol: str, interval: MarketInterval, timestamp: datetime) -> None:
        async with self._session_factory() as session:
            await session.execute(
                delete(self.model).where(
                    self.model.symbol == symbol,
                    self.model.interval == interval,
                    self.model.timestamp < timestamp
                )
            )
            await session.commit()

    async def get_symbols(self, interval: Optional[MarketInterval] = None) -> set[str]:
        async with self._session_factory() as session:
            statement = select(self.model.symbol).distinct()

            if interval is not None:
                statement = statement.where(self.model.interval == interval)

            result = await session.scalars(statement)
            return set(result.all())
