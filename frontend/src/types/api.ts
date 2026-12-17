export type MarketType = "ALL" | "TWSE" | "TPEX";
export type PredictionRuleType = "ALL" | "CLAUSE_1" | "CONSECUTIVE" | "CUMULATIVE";
export type PredictionSortBy = "days_asc" | "distance_asc" | "streak_desc" | "change_desc" | "volume_desc";

export type DispositionInterval = "ALL" | "2" | "5" | "20";
export type DispositionTotalDays = "ALL" | "5" | "7";
export type OffenseTypeFilter = "ALL" | "初犯" | "累犯";
export type TriggerScenario =
  | "price_only"
  | "volume_only"
  | "price_and_volume"
  | "price_or_volume"
  | "announced";
export type DispositionSortBy =
  | "cumulative_return_asc"
  | "cumulative_return_desc"
  | "daily_change_asc"
  | "daily_change_desc"
  | "remaining_days_asc"
  | "remaining_days_desc"
  | "volume_desc";

export type StatusLight = "RED" | "YELLOW" | "GREEN";

export type AlertType =
  | "SUNSET_DROP"
  | "PRODIGAL_RETURN"
  | "MA20_PULLBACK"
  | "COMEBACK"
  | "TINGPAI_REACHED"
  | "UPCOMING_RELEASE"
  | string;

export interface TradingFlags {
  margin_buy: boolean;
  margin_sell: boolean;
  day_trade: boolean;
  stock_future: boolean;
  future_name?: string | null;
}

export interface PredictionItem {
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  current_price: number;
  change_pct: number;
  volume_lots: number;
  current_volume?: number;
  est_volume_lots: number;
  estimated_volume?: number;
  turnover_rate: number;
  attention_streak: number;
  attention_clause1_streak: number;
  attention_10d: number;
  attention_30d: number;
  days_to_disposition?: number;
  is_upcoming_disposition?: boolean;
  disposition_start_date?: string | null;
  disposition_end_date?: string | null;
  is_official_tingpai?: boolean;
  is_repeat_disposition?: boolean;
  offense_type: "初犯" | "累犯" | string;
  predicted_interval_min: number;
  predicted_total_days?: number;
  trigger_rule: string;
  trigger_price: number;
  distance_to_trigger_price_pct: number;
  trigger_price_note?: string;
  trigger_rule_tag?: string;
  is_bearish_trigger?: boolean;
  reason_tags?: string[];
  volume_required?: boolean;
  vol_trigger_price?: number | null;
  vol_price_met?: boolean;
  vol_price_unreachable?: boolean;
  vol_condition_mode?: "ignore_volume" | "volume_only" | "price_and_volume" | string;
  trigger_scenario?: TriggerScenario | string;
  trigger_volume_lots: number | null;
  trigger_volume_label?: string;
  turnover_10pct_lots?: number | null;
  ma60_vol_5x_lots?: number | null;
  volume_met?: boolean;
  trigger_turnover_rate: number;
  is_tingpai_reached: boolean;
  reached_reason?: string | null;
  status_light: StatusLight;
  ma20_slope: number;
  bb_position: number;
  trading_flags?: TradingFlags | null;
  is_tdr?: boolean;
  updated_at: string;
}

export interface MarketSyncStatus {
  twse_latest_date?: string | null;
  tpex_latest_date?: string | null;
  twse_last_sync_at?: string | null;
  tpex_last_sync_at?: string | null;
}

export interface PredictionsResponse {
  data_date: string;
  is_market_open: boolean;
  is_live_quote?: boolean;
  live_quote_count?: number;
  quote_source?: string;
  total: number;
  items: PredictionItem[];
  market_sync_status?: MarketSyncStatus;
  is_initializing?: boolean;
  sync_message?: string;
}

export interface DispositionItem {
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  matching_interval_min: number;
  offense_type: "初犯" | "累犯" | string;
  start_date: string;
  end_date: string;
  total_days: number;
  remaining_days: number;
  elapsed_days?: number;
  current_price: number;
  daily_change_pct: number;
  base_close_price: number;
  cumulative_return_pct: number;
  is_prodigal_zone: boolean;
  ma20_slope: number;
  bb_position: number;
  ma20?: number | null;
  dist_to_ma20_pct?: number | null;
  is_ma20_pullback?: boolean;
  volume_lots: number;
  turnover_rate: number;
  reason: string;
  reason_tags?: string[];
  is_extended?: boolean;
  extended_detail?: string | null;
  disposition_periods?: { start_date: string; end_date: string; label?: string }[];
  trading_flags?: TradingFlags | null;
  is_tdr?: boolean;
  updated_at: string;
}

export interface DispositionsResponse {
  data_date: string;
  total: number;
  items: DispositionItem[];
  quote_source?: string;
  is_initializing?: boolean;
  sync_message?: string;
}

export interface DailyReportSummary {
  new_dispositions_count: number;
  upcoming_releases_count: number;
  new_attentions_count: number;
  triggered_alerts_count: number;
}

export interface NewDispositionItem {
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  matching_interval_min: number;
  offense_type: "初犯" | "累犯" | string;
  start_date: string;
  end_date: string;
  base_close_price: number;
  reason: string;
  trading_flags?: TradingFlags | null;
}

export interface UpcomingReleaseItem {
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  matching_interval_min: number;
  end_date: string;
  remaining_days: number;
  cumulative_return_pct: number;
  current_price: number;
  trading_flags?: TradingFlags | null;
}

export interface NewAttentionItem {
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  clause: string;
  consecutive_days: number;
  close_price: number;
  change_pct: number;
  turnover_rate: number;
  reason: string;
  trading_flags?: TradingFlags | null;
}

export interface TriggeredAlertSummaryItem {
  id: number;
  stock_id: string;
  stock_name: string;
  alert_type: AlertType;
  title: string;
  message: string;
  triggered_at: string;
}

export interface DailyReportResponse {
  report_date: string;
  summary: DailyReportSummary;
  new_dispositions: NewDispositionItem[];
  upcoming_releases: UpcomingReleaseItem[];
  new_attentions: NewAttentionItem[];
  triggered_alerts_summary: TriggeredAlertSummaryItem[];
  is_initializing?: boolean;
  sync_message?: string;
}

export interface TimelineStatItem {
  key: string;
  label: string;
  avg_return_pct: number;
  red_k_prob_pct: number;
  black_k_prob_pct: number;
  avg_open_close_diff_pct: number;
  sample_size: number;
}

export interface RecentCaseItem {
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  matching_interval_min: number;
  offense_type: "初犯" | "累犯" | string;
  period: string;
  pre_2d_pct: number | null;
  pre_1d_pct: number | null;
  disp_1d_pct: number | null;
  disp_2d_pct: number | null;
  disp_3d_pct: number | null;
  disp_4d_pct: number | null;
  disp_5d_pct: number | null;
  disp_6d_pct: number | null;
  disp_7d_pct: number | null;
  disp_total_pct: number | null;
  post_1d_pct: number | null;
  post_2d_pct: number | null;
}

export interface DispositionStatsResponse {
  filters: {
    market: string;
    interval: string;
    offense_type: string;
    lookback_days: number;
    since_date?: string | null;
  };
  sample_count: number;
  date_from?: string | null;
  date_to?: string | null;
  timeline_stats: TimelineStatItem[];
  recent_cases: RecentCaseItem[];
  is_initializing?: boolean;
  sync_message?: string;
}

export type SignalBacktestType = "PRODIGAL" | "SUNSET" | "MA20_PULLBACK";
export type SignalBacktestExitTiming = "release_day" | "last_disp_day";

export interface SignalBacktestSummaryItem {
  triggered_count: number;
  settled_count: number;
  win_count: number;
  win_rate_pct: number;
  avg_return_pct: number;
  median_return_pct: number;
  max_gain_pct: number;
  max_loss_pct: number;
}

export interface SignalBacktestTradeItem {
  stock_id: string;
  stock_name: string;
  market: string;
  signal_type: SignalBacktestType | string;
  signal_label: string;
  period: string;
  pre_6d_return_pct: number;
  base_price: number;
  entry_date: string;
  entry_price: number;
  exit_date: string | null;
  exit_price: number | null;
  return_pct: number | null;
  status: "win" | "loss" | "ongoing" | string;
  result_label: string;
}

export interface SignalBacktestResponse {
  start_date: string;
  data_date: string;
  exit_timing?: SignalBacktestExitTiming | string;
  earliest_sample_date?: string | null;
  total_bullish_dispositions: number;
  summary: {
    prodigal: SignalBacktestSummaryItem;
    sunset: SignalBacktestSummaryItem;
    ma20_pullback: SignalBacktestSummaryItem;
  };
  trades: SignalBacktestTradeItem[];
  is_initializing?: boolean;
  sync_message?: string;
}

export interface AlertItem {
  id: number;
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  alert_type: AlertType;
  event_key?: string;
  silent?: boolean;
  voice_enabled?: boolean;
  speech_text?: string | null;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "INFO" | string;
  title: string;
  message: string;
  trigger_value: number;
  threshold_value: number;
  triggered_at: string;
  is_read: boolean;
}

export interface AlertsResponse {
  unread_count: number;
  items: AlertItem[];
}

export interface MarkAlertReadResponse {
  id: number;
  is_read: boolean;
  unread_count: number;
}

export interface MarkAllAlertsReadResponse {
  updated: number;
  unread_count: number;
}

export interface RealtimeQuoteItem {
  stock_id: string;
  price: number;
  change_pct: number;
  volume_lots: number;
  current_volume?: number;
  est_volume_lots: number;
  estimated_volume?: number;
  turnover_rate?: number;
  is_tingpai_reached: boolean;
}

export interface RealtimeQuotesResponse {
  is_market_open: boolean;
  is_live_quote?: boolean;
  live_quote_count?: number;
  last_updated: string;
  quotes: RealtimeQuoteItem[];
  new_alerts: AlertItem[];
}

export interface HealthResponse {
  status: string;
  db: string;
  scheduler: string;
  quote_source?: string;
  is_initializing?: boolean;
  is_syncing?: boolean;
  sync_message?: string;
}

export interface AuthUser {
  authenticated: boolean;
  email: string;
  name: string;
  picture: string;
}

export interface DoubleBladeStockInfo {
  stock_id: string;
  stock_name: string;
  market: "TWSE" | "TPEX" | string;
  industry: string;
  current_price: number;
  change_pct: number;
  has_futures: boolean;
  future_name?: string | null;
  disposition_status: string;
  remaining_days?: number | null;
  days_to_disposition?: number | null;
}

export interface DoubleBladePairItem {
  long_id: string;
  long_name: string;
  long_market: "TWSE" | "TPEX" | string;
  long_price: number;
  long_change_pct: number;
  long_has_futures: boolean;
  long_remaining_days: number;
  short_id: string;
  short_name: string;
  short_market: "TWSE" | "TPEX" | string;
  short_price: number;
  short_change_pct: number;
  short_has_futures: boolean;
  short_days_to_disposition: number;
  industry: string;
  similarity_pct: number;
  avg_ratio: number;
  current_ratio: number;
  deviation_pct: number;
  is_flat: boolean;
  is_extreme_warning: boolean;
  is_strict_match: boolean;
}

export interface DoubleBladePairsResponse {
  strict_count: number;
  total_count: number;
  data_date: string;
  pairs: DoubleBladePairItem[];
  is_initializing?: boolean;
  sync_message?: string;
}

export interface DoubleBladeSeriesPoint {
  date: string;
  ratio: number;
  deviation_pct: number;
  long_close: number;
  short_close: number;
  long_chg_pct: number;
  short_chg_pct: number;
  long_in_disposition?: boolean;
  short_in_disposition?: boolean;
}

export interface DoubleBladeDispositionPeriod {
  start_date: string;
  end_date: string;
}

export interface DoubleBladeDetailResponse {
  long_stock: DoubleBladeStockInfo;
  short_stock: DoubleBladeStockInfo;
  same_industry: boolean;
  similarity_pct: number;
  avg_ratio: number;
  current_ratio: number;
  deviation_pct: number;
  is_flat: boolean;
  is_extreme_warning: boolean;
  long_disposition_periods: DoubleBladeDispositionPeriod[];
  short_disposition_periods: DoubleBladeDispositionPeriod[];
  series: DoubleBladeSeriesPoint[];
  recent_table: DoubleBladeSeriesPoint[];
}
