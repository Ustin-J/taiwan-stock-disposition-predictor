export type StockKlinePeriod = "day" | "week" | "month" | "adj_day" | "5m" | "15m" | "60m";

export interface StockDispositionStatus {
  status: "active" | "upcoming" | "tingpai" | "none";
  badge_color: "red" | "amber" | "green" | "slate";
  summary_text: string;
  days_to_disposition?: number | null;
  remaining_days?: number | null;
}

export interface StockIntradayPoint {
  time: string;
  price: number | null;
  avg_price: number | null;
  volume_lots: number | null;
}

export interface OrderbookLevel {
  price: number | null;
  volume: number | null;
}

export interface StockOrderbook {
  bids: OrderbookLevel[];
  asks: OrderbookLevel[];
}

export interface StockIntradayResponse {
  stock_id: string;
  stock_name: string;
  market: string;
  is_tdr: boolean;
  provider: string;
  data_date: string;
  is_market_open: boolean;
  last_point_time?: string | null;
  is_delayed?: boolean;
  current_price: number;
  prev_close: number;
  change: number;
  change_pct: number;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  limit_up?: number | null;
  limit_down?: number | null;
  single_volume: number;
  total_volume: number;
  prev_volume?: number | null;
  high_low_diff?: number | null;
  amplitude_pct?: number | null;
  inner_pct?: number | null;
  outer_pct?: number | null;
  trading_flags: string[];
  disposition_status: StockDispositionStatus;
  points: StockIntradayPoint[];
  orderbook: StockOrderbook;
}

export interface StockKlineItem {
  date: string;
  timestamp: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume_lots: number;
  foreign?: number | null;
  foreign_cum?: number | null;
  trust?: number | null;
  trust_cum?: number | null;
  dealer_total?: number | null;
  dealer_total_cum?: number | null;
  dealer_self?: number | null;
  dealer_self_cum?: number | null;
  dealer_hedge?: number | null;
  dealer_hedge_cum?: number | null;
  three_inst_total?: number | null;
  three_inst_cum?: number | null;
  margin_balance?: number | null;
  margin_change?: number | null;
  short_balance?: number | null;
  short_change?: number | null;
  short_margin_ratio?: number | null;
  sbl_short_sell?: number | null;
  sbl_short_balance?: number | null;
  day_trade_lots?: number | null;
  day_trade_ratio?: number | null;
  major_1000_pct?: number | null;
  major_400_pct?: number | null;
  retail_100_pct?: number | null;
}

export interface StockAttentionMarker {
  date: string;
  clause: string;
  clause_code?: number | null;
  is_red: boolean;
  reason: string;
}

export interface StockDispositionPeriod {
  start_date: string;
  end_date: string;
  interval_min: number;
  total_days: number;
  reason: string;
}

export interface StockKlineResponse {
  stock_id: string;
  stock_name: string;
  market: string;
  period: StockKlinePeriod;
  available_indicators: string[];
  items: StockKlineItem[];
  attention_markers: StockAttentionMarker[];
  disposition_periods: StockDispositionPeriod[];
}

export interface MonitoringDayProgress {
  current: number;
  target: number;
}

export interface StockClauseStatus {
  clause_no: number;
  title: string;
  status: "triggered" | "warning" | "safe";
  status_label: string;
  detail_text: string;
  last_triggered_date?: string | null;
}

export interface StockAttentionMonitorResponse {
  stock_id: string;
  stock_name: string;
  market: string;
  data_date: string;
  monitoring_days: {
    consecutive_clause1: MonitoringDayProgress;
    consecutive_5d: MonitoringDayProgress;
    within_10d: MonitoringDayProgress;
    within_30d: MonitoringDayProgress;
  };
  clauses: StockClauseStatus[];
}
