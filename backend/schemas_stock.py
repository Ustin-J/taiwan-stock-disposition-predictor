"""Pydantic schemas for /api/stock/* and /api/internal/stock/push endpoints."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, computed_field, field_validator


class OrderbookLevel(BaseModel):
    price: float
    volume_lots: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def volume(self) -> int:
        return self.volume_lots


class StockOrderbookInfo(BaseModel):
    bids: list[OrderbookLevel] = Field(default_factory=list)
    asks: list[OrderbookLevel] = Field(default_factory=list)
    total_bid_lots: int = 0
    total_ask_lots: int = 0


class StockIntradayPoint(BaseModel):
    time: str
    price: float
    avg_price: float
    volume_lots: int = 0


class StockTradingFlags(BaseModel):
    margin_buy: bool = False
    margin_sell: bool = False
    day_trade: bool = False
    stock_future: bool = False
    future_name: Optional[str] = None


class StockDispositionStatus(BaseModel):
    status: Literal["active", "upcoming", "tingpai", "none"] = "none"
    badge_color: str = "slate"
    summary_text: str = "正常交易"
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    matching_interval_min: Optional[int] = None
    offense_type: Optional[str] = None


class StockIntradayResponse(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    is_tdr: bool = False
    data_date: str
    is_market_open: bool
    last_point_time: Optional[str] = None
    is_delayed: bool = False
    provider: str
    last_updated: str
    price: Optional[float] = None
    change: Optional[float] = None
    change_pct: Optional[float] = None
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    prev_close: Optional[float] = None
    limit_up: Optional[float] = None
    limit_down: Optional[float] = None
    high_low_diff: Optional[float] = None
    amplitude_pct: Optional[float] = None
    volume_lots: Optional[int] = None
    prev_volume: Optional[int] = None
    trade_volume_lots: Optional[int] = None
    inner_pct: Optional[float] = None
    outer_pct: Optional[float] = None
    trading_flags: list[str] = Field(default_factory=list)
    disposition_status: StockDispositionStatus
    points: list[StockIntradayPoint] = Field(default_factory=list)
    orderbook: StockOrderbookInfo

    @field_validator("trading_flags", mode="before")
    @classmethod
    def _normalize_trading_flags(cls, v: Any) -> list[str]:
        if isinstance(v, list):
            return [str(x) for x in v]
        if isinstance(v, dict):
            out: list[str] = []
            if v.get("margin_buy"):
                out.append("資")
            if v.get("margin_sell"):
                out.append("券")
            if v.get("day_trade"):
                out.append("沖")
            if v.get("stock_future"):
                out.append("期")
            return out
        return []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def current_price(self) -> float:
        return float(self.price) if self.price is not None else 0.0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def single_volume(self) -> int:
        return int(self.trade_volume_lots) if self.trade_volume_lots is not None else 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_volume(self) -> int:
        return int(self.volume_lots) if self.volume_lots is not None else 0


class StockKlineItem(BaseModel):
    timestamp: int
    date: str
    open: float
    high: float
    low: float
    close: float
    volume_lots: int = 0
    foreign: Optional[float] = None
    trust: Optional[float] = None
    dealer_total: Optional[float] = None
    dealer_self: Optional[float] = None
    dealer_hedge: Optional[float] = None
    three_inst_total: Optional[float] = None
    foreign_cum: Optional[float] = None
    trust_cum: Optional[float] = None
    dealer_total_cum: Optional[float] = None
    dealer_self_cum: Optional[float] = None
    dealer_hedge_cum: Optional[float] = None
    three_inst_cum: Optional[float] = None
    margin_balance: Optional[float] = None
    margin_change: Optional[float] = None
    short_balance: Optional[float] = None
    short_change: Optional[float] = None
    short_margin_ratio: Optional[float] = None
    sbl_short_sell: Optional[float] = None
    sbl_short_balance: Optional[float] = None
    day_trade_lots: Optional[float] = None
    day_trade_ratio: Optional[float] = None
    major_1000_pct: Optional[float] = None
    major_400_pct: Optional[float] = None
    retail_100_pct: Optional[float] = None


class StockAttentionMarker(BaseModel):
    date: str
    clause: str
    clause_code: Optional[int] = None
    reason: str
    is_red: bool = False


class StockDispositionPeriod(BaseModel):
    start_date: str
    end_date: str
    total_days: int
    matching_interval_min: int
    offense_type: str
    reason: str
    is_active: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def interval_min(self) -> int:
        return self.matching_interval_min


class StockKlineResponse(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    period: str
    data_date: str
    total: int
    available_indicators: list[str] = Field(default_factory=list)
    items: list[StockKlineItem] = Field(default_factory=list)
    attention_markers: list[StockAttentionMarker] = Field(default_factory=list)
    disposition_periods: list[StockDispositionPeriod] = Field(default_factory=list)


class AttentionWindowProgress(BaseModel):
    current: int
    target: int


class AttentionClauseStatus(BaseModel):
    clause_code: int
    title: str
    status: Literal["triggered", "warning", "safe"]
    status_label: str
    detail_text: str
    last_triggered_date: Optional[str] = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def clause_no(self) -> int:
        return self.clause_code


class StockAttentionMonitorResponse(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    is_tdr: bool = False
    data_date: str
    within_10d: AttentionWindowProgress
    within_30d: AttentionWindowProgress
    consecutive_days: AttentionWindowProgress
    clause1_streak: AttentionWindowProgress
    clauses: list[AttentionClauseStatus] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def monitoring_days(self) -> dict[str, AttentionWindowProgress]:
        return {
            "consecutive_clause1": self.clause1_streak,
            "consecutive_5d": self.consecutive_days,
            "within_10d": self.within_10d,
            "within_30d": self.within_30d,
        }


class StockPushPayload(BaseModel):
    stock_id: str
    kind: Literal["tick", "orderbook"] = "tick"
    price: Optional[float] = None
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    prev_close: Optional[float] = None
    volume_lots: Optional[int] = None
    trade_volume_lots: Optional[int] = None
    timestamp: Optional[str] = None
    bids: list[OrderbookLevel] = Field(default_factory=list)
    asks: list[OrderbookLevel] = Field(default_factory=list)


class StockPushResponse(BaseModel):
    status: str
    stock_id: str
    kind: str
    provider: str
    updated_at: str
