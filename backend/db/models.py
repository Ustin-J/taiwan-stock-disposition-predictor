"""SQLAlchemy 2.x ORM models matching docs/DB_SCHEMA.md."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.db.database import Base

TAIPEI_TZ = timezone(timedelta(hours=8))


def now_taipei() -> datetime:
    """Return current timezone-aware datetime in Asia/Taipei (+08:00)."""
    return datetime.now(TAIPEI_TZ)


class DailyQuote(Base):
    """每日收盤行情與技術指標 (daily_quotes)."""

    __tablename__ = "daily_quotes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str] = mapped_column(String(8), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    prev_close: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    change_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    open_close_diff_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    volume_lots: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    turnover_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    turnover_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ma20: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ma20_slope: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    bb_upper: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    bb_lower: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    bb_position: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_taipei
    )

    __table_args__ = (
        UniqueConstraint("stock_id", "trade_date", name="uq_daily_quotes_stock_date"),
        Index("ix_daily_quotes_trade_date", "trade_date"),
        Index("ix_daily_quotes_stock_id", "stock_id"),
    )


class AttentionHistory(Base):
    """注意有價證券紀錄 (attention_history)."""

    __tablename__ = "attention_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str] = mapped_column(String(8), nullable=False)
    announce_date: Mapped[date] = mapped_column(Date, nullable=False)
    clause: Mapped[str] = mapped_column(String(32), nullable=False)
    clause_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    consecutive_days: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    consecutive_clause1_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    count_10d: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    count_30d: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    close_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    change_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    turnover_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    volume_lots: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    raw_payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_taipei
    )

    __table_args__ = (
        UniqueConstraint(
            "stock_id", "announce_date", name="uq_attention_stock_date"
        ),
        Index("ix_attention_announce_date", "announce_date"),
        Index("ix_attention_stock_id", "stock_id"),
    )


class DispositionHistory(Base):
    """處置有價證券紀錄（含目前坐牢與歷史回測）(disposition_history)."""

    __tablename__ = "disposition_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str] = mapped_column(String(8), nullable=False)
    announce_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_days: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    matching_interval_min: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    offense_type: Mapped[str] = mapped_column(String(16), nullable=False, default="初犯")
    disposition_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    base_close_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    measure_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    raw_payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_taipei
    )

    __table_args__ = (
        UniqueConstraint("stock_id", "start_date", name="uq_disposition_stock_start"),
        Index("ix_disposition_is_active", "is_active"),
        Index("ix_disposition_dates", "start_date", "end_date"),
    )


class Alert(Base):
    """策略通知紀錄 (alerts)."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str] = mapped_column(String(8), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="WARNING")
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    threshold_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    trigger_date: Mapped[date] = mapped_column(Date, nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_taipei
    )
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)

    __table_args__ = (
        UniqueConstraint("stock_id", "alert_type", "trigger_date", name="uq_alert_daily_dedup"),
        Index("ix_alerts_is_read", "is_read"),
        Index("ix_alerts_triggered_at", "triggered_at"),
    )


class MarketDailyKline(Base):
    """大盤日K線歷史資料 (market_daily_kline)."""

    __tablename__ = "market_daily_kline"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume_billion: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_taipei
    )

    __table_args__ = (
        Index("ix_market_daily_kline_date", "trade_date"),
    )


class MarketDailyChips(Base):
    """大盤每日籌碼資料 (market_daily_chips)."""

    __tablename__ = "market_daily_chips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    foreign: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    trust: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    dealer_self: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    dealer_hedge: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    three_inst_total: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    margin_balance: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    margin_change: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    short_balance: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    short_change: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    short_margin_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    day_trade_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_taipei
    )

    __table_args__ = (
        Index("ix_market_daily_chips_date", "trade_date"),
    )


class StockDailyChips(Base):
    """個股每日籌碼資料 (stock_daily_chips)."""

    __tablename__ = "stock_daily_chips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[str] = mapped_column(String(16), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    foreign: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    trust: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    dealer_total: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    dealer_self: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    dealer_hedge: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    three_inst_total: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    margin_balance: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    margin_change: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    short_balance: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    short_change: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    short_margin_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sbl_short_sell: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sbl_short_balance: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    day_trade_lots: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    day_trade_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    major_1000_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    major_400_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    retail_100_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_taipei
    )

    __table_args__ = (
        UniqueConstraint("stock_id", "trade_date", name="uq_stock_daily_chips_sid_date"),
        Index("ix_stock_daily_chips_sid_date", "stock_id", "trade_date"),
    )
