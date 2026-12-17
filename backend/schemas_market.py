"""Pydantic schemas for /api/market/* and /api/internal/market/push endpoints."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class IndexOverviewCard(BaseModel):
    name: str
    price: float
    change: float
    change_pct: float
    prev_close: float
    sparkline: list[float] = Field(default_factory=list)
    session_label: Optional[str] = None
    contract_code: Optional[str] = None


class MarketOverviewResponse(BaseModel):
    data_date: str
    is_market_open: bool
    provider: str
    last_updated: str
    taiex: IndexOverviewCard
    txf: IndexOverviewCard


class IntradayPoint(BaseModel):
    time: str
    taiex: Optional[float] = None
    avg_price: Optional[float] = None
    txf: Optional[float] = None
    volume_billion: Optional[float] = None


class MarketIntradayInfo(BaseModel):
    open: Optional[float] = None
    prev_close: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    up_count: Optional[int] = None
    limit_up_count: Optional[int] = None
    down_count: Optional[int] = None
    limit_down_count: Optional[int] = None
    volume_billion: Optional[float] = None
    prev_volume_billion: Optional[float] = None
    bid_lots_10k: Optional[float] = None
    ask_lots_10k: Optional[float] = None


class MarketIntradayResponse(BaseModel):
    data_date: str
    is_market_open: bool
    last_updated: str
    prev_close: float
    txf_prev_close: float
    points: list[IntradayPoint] = Field(default_factory=list)
    info: MarketIntradayInfo


class MarketKlineItem(BaseModel):
    timestamp: int
    date: str
    open: float
    high: float
    low: float
    close: float
    volume_billion: float
    foreign: Optional[float] = None
    trust: Optional[float] = None
    dealer_self: Optional[float] = None
    dealer_hedge: Optional[float] = None
    three_inst_total: Optional[float] = None
    foreign_cum: Optional[float] = None
    trust_cum: Optional[float] = None
    dealer_self_cum: Optional[float] = None
    dealer_hedge_cum: Optional[float] = None
    three_inst_cum: Optional[float] = None
    margin_balance: Optional[float] = None
    margin_change: Optional[float] = None
    short_balance: Optional[float] = None
    short_change: Optional[float] = None
    short_margin_ratio: Optional[float] = None
    day_trade_ratio: Optional[float] = None


class MarketKlineResponse(BaseModel):
    data_date: str
    total: int
    items: list[MarketKlineItem] = Field(default_factory=list)


class MarketSectorItem(BaseModel):
    code: str
    name: str
    change_pct: float
    amount_billion: float
    weight_pct: float


class MarketSectorsResponse(BaseModel):
    data_date: str
    is_market_open: bool
    last_updated: str
    items: list[MarketSectorItem] = Field(default_factory=list)


class MarketGlobalItem(BaseModel):
    country: str
    code: str
    yahoo_symbol: str
    name: str
    is_future: bool
    price: float
    change: float
    change_pct: float
    market_state: str


class MarketGlobalResponse(BaseModel):
    last_updated: str
    items: list[MarketGlobalItem] = Field(default_factory=list)


class MarketPushPayload(BaseModel):
    target: Literal["taiex", "txf"]
    price: float
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    prev_close: Optional[float] = None
    volume_billion: Optional[float] = None
    timestamp: Optional[str] = None


class MarketPushResponse(BaseModel):
    status: str
    target: str
    provider: str
    updated_at: str
