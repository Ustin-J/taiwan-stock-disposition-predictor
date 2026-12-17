"""Pydantic schemas matching docs/API_SPEC.md 100%."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class TradingFlags(BaseModel):
    margin_buy: bool = False
    margin_sell: bool = False
    day_trade: bool = False
    stock_future: bool = False
    future_name: Optional[str] = None


# 1. GET /api/predictions
class PredictionItem(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    current_price: float
    change_pct: float
    volume_lots: int
    current_volume: int = 0
    est_volume_lots: int
    estimated_volume: int = 0
    turnover_rate: float
    attention_streak: int
    attention_clause1_streak: int
    attention_10d: int
    attention_30d: int
    days_to_disposition: int = 1
    is_upcoming_disposition: bool = False
    disposition_start_date: Optional[str] = None
    disposition_end_date: Optional[str] = None
    is_official_tingpai: bool = False
    is_repeat_disposition: bool = False
    offense_type: str
    predicted_interval_min: int
    predicted_total_days: int = 5
    trigger_rule: str
    trigger_price: float
    distance_to_trigger_price_pct: float
    trigger_price_note: str = ""
    trigger_rule_tag: str = "標準漲幅"
    is_bearish_trigger: bool = False
    reason_tags: list[str] = Field(default_factory=list)
    volume_required: bool = True
    vol_trigger_price: Optional[float] = None
    vol_price_met: bool = False
    vol_price_unreachable: bool = False
    vol_condition_mode: str = "price_and_volume"
    trigger_scenario: str = "price_and_volume"
    trigger_volume_lots: Optional[int] = None
    trigger_volume_label: str = ""
    turnover_10pct_lots: Optional[int] = None
    ma60_vol_5x_lots: Optional[int] = None
    volume_met: bool = False
    trigger_turnover_rate: float
    is_tingpai_reached: bool
    reached_reason: Optional[str] = None
    status_light: str
    ma20_slope: Optional[float] = None
    bb_position: Optional[float] = None
    trading_flags: Optional[TradingFlags] = None
    is_tdr: bool = False
    updated_at: str


class PredictionsResponse(BaseModel):
    data_date: str
    is_market_open: bool
    is_live_quote: bool = True
    live_quote_count: int = 0
    quote_source: str = "public"
    total: int
    items: list[PredictionItem]
    is_initializing: bool = False
    sync_message: str = ""
    market_sync_status: Optional[dict[str, Any]] = None


# 2. GET /api/dispositions
class DispositionPeriodItem(BaseModel):
    start_date: str
    end_date: str
    label: str = ""


class DispositionItem(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    matching_interval_min: int
    offense_type: str
    start_date: str
    end_date: str
    total_days: int
    remaining_days: int
    elapsed_days: int = 1
    current_price: float
    daily_change_pct: float
    base_close_price: float
    cumulative_return_pct: float
    is_prodigal_zone: bool
    ma20_slope: Optional[float] = None
    bb_position: Optional[float] = None
    ma20: Optional[float] = None
    dist_to_ma20_pct: Optional[float] = None
    is_ma20_pullback: bool = False
    volume_lots: int
    turnover_rate: float
    reason: str
    reason_tags: list[str] = Field(default_factory=list)
    is_extended: bool = False
    extended_detail: Optional[str] = None
    disposition_periods: list[DispositionPeriodItem] = Field(default_factory=list)
    trading_flags: Optional[TradingFlags] = None
    is_tdr: bool = False
    updated_at: str


class DispositionsResponse(BaseModel):
    data_date: str
    total: int
    items: list[DispositionItem]
    quote_source: str = "public"
    is_initializing: bool = False
    sync_message: str = ""


# 3. GET /api/daily-report
class DailyReportSummary(BaseModel):
    new_dispositions_count: int
    upcoming_releases_count: int
    new_attentions_count: int
    triggered_alerts_count: int


class NewDispositionItem(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    matching_interval_min: int
    offense_type: str
    start_date: str
    end_date: str
    base_close_price: Optional[float] = None
    reason: str
    trading_flags: Optional[TradingFlags] = None
    is_tdr: bool = False


class UpcomingReleaseItem(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    matching_interval_min: int
    end_date: str
    remaining_days: int
    cumulative_return_pct: float
    current_price: float
    trading_flags: Optional[TradingFlags] = None
    is_tdr: bool = False


class NewAttentionItem(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    clause: str
    consecutive_days: int
    close_price: Optional[float] = None
    change_pct: Optional[float] = None
    turnover_rate: Optional[float] = None
    reason: str
    trading_flags: Optional[TradingFlags] = None
    is_tdr: bool = False


class TriggeredAlertSummaryItem(BaseModel):
    id: int
    stock_id: str
    stock_name: str
    alert_type: str
    title: str
    message: str
    triggered_at: str
    is_tdr: bool = False


class DailyReportResponse(BaseModel):
    report_date: str
    summary: DailyReportSummary
    new_dispositions: list[NewDispositionItem]
    upcoming_releases: list[UpcomingReleaseItem]
    new_attentions: list[NewAttentionItem]
    triggered_alerts_summary: list[TriggeredAlertSummaryItem]
    is_initializing: bool = False
    sync_message: str = ""


# 4. GET /api/stats/disposition-performance
class StatsFilters(BaseModel):
    market: str
    interval: str
    offense_type: str
    total_days: str = "ALL"
    lookback_days: int
    since_date: Optional[str] = None


class TimelineStatItem(BaseModel):
    key: str
    label: str
    avg_return_pct: float
    red_k_prob_pct: float
    black_k_prob_pct: float
    avg_open_close_diff_pct: float
    sample_size: int


class RecentCaseItem(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    matching_interval_min: int
    offense_type: str
    period: str
    pre_2d_pct: Optional[float] = None
    pre_1d_pct: Optional[float] = None
    disp_1d_pct: Optional[float] = None
    disp_2d_pct: Optional[float] = None
    disp_3d_pct: Optional[float] = None
    disp_4d_pct: Optional[float] = None
    disp_5d_pct: Optional[float] = None
    disp_6d_pct: Optional[float] = None
    disp_7d_pct: Optional[float] = None
    disp_total_pct: Optional[float] = None
    post_1d_pct: Optional[float] = None
    post_2d_pct: Optional[float] = None


class DispositionPerformanceResponse(BaseModel):
    filters: StatsFilters
    sample_count: int
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    timeline_stats: list[TimelineStatItem]
    recent_cases: list[RecentCaseItem]
    is_initializing: bool = False
    sync_message: str = ""


class SignalBacktestSummaryItem(BaseModel):
    triggered_count: int
    settled_count: int
    win_count: int
    win_rate_pct: float
    avg_return_pct: float
    median_return_pct: float
    max_gain_pct: float
    max_loss_pct: float


class SignalBacktestSummary(BaseModel):
    prodigal: SignalBacktestSummaryItem
    sunset: SignalBacktestSummaryItem
    ma20_pullback: SignalBacktestSummaryItem


class SignalBacktestTradeItem(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    signal_type: str
    signal_label: str
    period: str
    pre_6d_return_pct: float
    base_price: float
    entry_date: str
    entry_price: float
    exit_date: Optional[str] = None
    exit_price: Optional[float] = None
    return_pct: Optional[float] = None
    status: str
    result_label: str


class SignalBacktestResponse(BaseModel):
    start_date: str
    data_date: str
    exit_timing: str = "release_day"
    earliest_sample_date: Optional[str] = None
    total_bullish_dispositions: int
    summary: SignalBacktestSummary
    trades: list[SignalBacktestTradeItem]
    is_initializing: bool = False
    sync_message: str = ""


# 5. Alerts
class AlertItem(BaseModel):
    id: int
    stock_id: str
    stock_name: str
    market: str
    alert_type: str
    event_key: str = ""
    silent: bool = True
    voice_enabled: bool = False
    speech_text: Optional[str] = None
    severity: str
    title: str
    message: str
    trigger_value: Optional[float] = None
    threshold_value: Optional[float] = None
    triggered_at: str
    is_read: bool


class AlertsResponse(BaseModel):
    unread_count: int
    items: list[AlertItem]


class AlertReadResponse(BaseModel):
    id: int
    is_read: bool
    unread_count: int


class AlertReadAllResponse(BaseModel):
    updated: int
    unread_count: int


# 6. Realtime Quotes
class RealtimeQuoteItem(BaseModel):
    stock_id: str
    price: float
    change_pct: float
    volume_lots: int
    current_volume: int = 0
    est_volume_lots: int
    estimated_volume: int = 0
    turnover_rate: float = 0.0
    is_tingpai_reached: bool


class RealtimeQuotesResponse(BaseModel):
    is_market_open: bool
    is_live_quote: bool = True
    live_quote_count: int = 0
    last_updated: str
    quotes: list[RealtimeQuoteItem]
    new_alerts: list[AlertItem]


# 7. Health & Admin
class SyncStatusSchema(BaseModel):
    initial_sync_done: bool = False
    is_backfilling: bool = False
    trading_flags_count: int = 0
    issued_shares_count: int = 0
    active_dispositions_count: int = 0
    last_error: Optional[str] = None


class HealthResponse(BaseModel):
    status: str
    db: str
    scheduler: str
    quote_source: str = "public"
    is_initializing: bool = False
    is_syncing: bool = False
    sync_message: str = ""
    sync_status: Optional[SyncStatusSchema] = None


class AdminSyncResponse(BaseModel):
    status: str
    synced_at: str
    details: dict[str, Any]


# 8. Double Blade (雙刀戰法)
class DoubleBladePairItem(BaseModel):
    long_id: str
    long_name: str
    long_market: str
    long_price: float
    long_change_pct: float
    long_has_futures: bool
    long_remaining_days: int
    short_id: str
    short_name: str
    short_market: str
    short_price: float
    short_change_pct: float
    short_has_futures: bool
    short_days_to_disposition: int
    industry: str
    similarity_pct: int
    avg_ratio: float
    current_ratio: float
    deviation_pct: float
    is_flat: bool
    is_extreme_warning: bool
    is_strict_match: bool


class DoubleBladePairsResponse(BaseModel):
    strict_count: int
    total_count: int
    data_date: str
    pairs: list[DoubleBladePairItem]


class DoubleBladeStockInfo(BaseModel):
    stock_id: str
    stock_name: str
    market: str
    industry: str
    current_price: float
    change_pct: float
    has_futures: bool
    future_name: Optional[str] = None
    disposition_status: str
    remaining_days: Optional[int] = None
    days_to_disposition: Optional[int] = None


class DoubleBladeSeriesPoint(BaseModel):
    date: str
    ratio: float
    deviation_pct: float
    long_close: float
    short_close: float
    long_chg_pct: float
    short_chg_pct: float
    long_in_disposition: bool = False
    short_in_disposition: bool = False


class DoubleBladeDispositionPeriod(BaseModel):
    start_date: str
    end_date: str


class DoubleBladeDetailResponse(BaseModel):
    long_stock: DoubleBladeStockInfo
    short_stock: DoubleBladeStockInfo
    same_industry: bool
    similarity_pct: int
    avg_ratio: float
    current_ratio: float
    deviation_pct: float
    is_flat: bool
    is_extreme_warning: bool
    long_disposition_periods: list[DoubleBladeDispositionPeriod]
    short_disposition_periods: list[DoubleBladeDispositionPeriod]
    series: list[DoubleBladeSeriesPoint]
    recent_table: list[DoubleBladeSeriesPoint]
