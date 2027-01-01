from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import String, Boolean, Integer, func, Float, DateTime, Enum, Index, text, ForeignKey
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tcore.database.decorators import DecimalType, TimestampType
from tcore.models.enums import Category, TradeStatus, PositionIdx, TradingMode, OrderSide, MarketInterval


class Base(AsyncAttrs, DeclarativeBase):
    __abstract__ = True


class KlineObjectDAO(Base):
    __tablename__ = "klines"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    interval: Mapped[MarketInterval] = mapped_column(Enum(MarketInterval), primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(TimestampType(), primary_key=True)

    open: Mapped[Decimal] = mapped_column(DecimalType())
    high: Mapped[Decimal] = mapped_column(DecimalType())
    low: Mapped[Decimal] = mapped_column(DecimalType())
    close: Mapped[Decimal] = mapped_column(DecimalType())
    volume: Mapped[Decimal] = mapped_column(DecimalType())
    turnover: Mapped[Decimal] = mapped_column(DecimalType())


class OpenInterestObjectDAO(Base):
    __tablename__ = "open_interests"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    interval: Mapped[MarketInterval] = mapped_column(Enum(MarketInterval), primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(TimestampType(), primary_key=True)

    open_interest: Mapped[Decimal] = mapped_column(DecimalType())
    single_open_interest: Mapped[Decimal] = mapped_column(DecimalType())


class FundingRateObjectDAO(Base):
    __tablename__ = "funding_rates"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    interval: Mapped[MarketInterval] = mapped_column(Enum(MarketInterval), primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(TimestampType(), primary_key=True)

    value: Mapped[Decimal] = mapped_column(DecimalType())


class CVDObjectDAO(Base):
    __tablename__ = "cvds"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    interval: Mapped[MarketInterval] = mapped_column(Enum(MarketInterval), primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(TimestampType(), primary_key=True)

    open: Mapped[Decimal] = mapped_column(DecimalType())
    close: Mapped[Decimal] = mapped_column(DecimalType())


class TradeAccountDAO(Base):
    __tablename__ = "trade_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    trading_mode: Mapped[TradingMode] = mapped_column(Enum(TradingMode), nullable=False,)

    demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    testnet: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    api_key: Mapped[str] = mapped_column(String(512), nullable=True)
    api_secret: Mapped[str] = mapped_column(String(512), nullable=True)

    risk_percent: Mapped[float] = mapped_column(Float, nullable=False)
    max_position_percent: Mapped[float] = mapped_column(Float, nullable=False)
    max_open_positions: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False
    )


class TradePositionDAO(Base):
    __tablename__ = "positions"

    __table_args__ = (
        Index(
            "uq_positions_active_account_symbol_idx",
            "account_id",
            "symbol",
            "position_idx",
            unique=True,
            sqlite_where=text(
                "status IN ('OPENING', 'OPEN', 'CLOSING', 'UNKNOWN')"
            ),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trade_accounts.id", ondelete="RESTRICT"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[Category] = mapped_column(Enum(Category), nullable=False)
    side: Mapped[OrderSide] = mapped_column(Enum(OrderSide), nullable=False)
    position_idx: Mapped[PositionIdx] = mapped_column(Enum(PositionIdx), nullable=False, default=PositionIdx.ONE_WAY)
    status: Mapped[TradeStatus] = mapped_column(Enum(TradeStatus), nullable=False, default=TradeStatus.OPENING)

    qty: Mapped[Decimal] = mapped_column(DecimalType(), nullable=False)

    stop_loss: Mapped[Optional[Decimal]] = mapped_column(DecimalType())
    take_profit: Mapped[Optional[Decimal]] = mapped_column(DecimalType())

    entry_price: Mapped[Optional[Decimal]] = mapped_column(DecimalType())
    exit_price: Mapped[Optional[Decimal]] = mapped_column(DecimalType())
    realized_pnl: Mapped[Optional[Decimal]] = mapped_column(DecimalType())
    entry_fee: Mapped[Optional[Decimal]] = mapped_column(DecimalType())
    exit_fee: Mapped[Optional[Decimal]] = mapped_column(DecimalType())
    net_pnl: Mapped[Optional[Decimal]] = mapped_column(DecimalType())

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    opened_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False
    )
