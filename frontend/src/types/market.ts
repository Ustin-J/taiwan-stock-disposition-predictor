export interface IndexOverviewCard {
  name: string;
  price: number;
  change: number;
  change_pct: number;
  prev_close: number;
  sparkline: number[];
  session_label?: string | null;
  contract_code?: string | null;
}

export interface MarketTxfLiveResponse {
  provider: string;
  last_updated: string;
  txf: IndexOverviewCard | null;
}

export interface MarketOverviewResponse {
  data_date: string;
  is_market_open: boolean;
  provider: string;
  last_updated: string;
  taiex: IndexOverviewCard;
  txf: IndexOverviewCard;
}

export interface IntradayPoint {
  time: string;
  taiex: number | null;
  avg_price: number | null;
  txf: number | null;
  volume_billion: number | null;
}

export interface MarketIntradayInfo {
  open: number | null;
  prev_close: number | null;
  high: number | null;
  low: number | null;
  up_count: number | null;
  limit_up_count: number | null;
  down_count: number | null;
  limit_down_count: number | null;
  volume_billion: number | null;
  prev_volume_billion: number | null;
  bid_lots_10k: number | null;
  ask_lots_10k: number | null;
}

export interface MarketIntradayResponse {
  data_date: string;
  is_market_open: boolean;
  last_updated: string;
  prev_close: number;
  txf_prev_close: number;
  points: IntradayPoint[];
  info: MarketIntradayInfo;
}

export interface MarketKlineItem {
  timestamp: number;
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume_billion: number;
  foreign: number | null;
  trust: number | null;
  dealer_self: number | null;
  dealer_hedge: number | null;
  three_inst_total: number | null;
  foreign_cum: number | null;
  trust_cum: number | null;
  dealer_self_cum: number | null;
  dealer_hedge_cum: number | null;
  three_inst_cum: number | null;
  margin_balance: number | null;
  margin_change: number | null;
  short_balance: number | null;
  short_change: number | null;
  short_margin_ratio: number | null;
  day_trade_ratio: number | null;
}

export interface MarketKlineResponse {
  data_date: string;
  total: number;
  items: MarketKlineItem[];
}

export interface MarketSectorItem {
  code: string;
  name: string;
  change_pct: number;
  amount_billion: number;
  weight_pct: number;
}

export interface MarketSectorsResponse {
  data_date: string;
  is_market_open: boolean;
  last_updated: string;
  items: MarketSectorItem[];
}

export interface MarketGlobalItem {
  country: string;
  code: string;
  yahoo_symbol: string;
  name: string;
  is_future: boolean;
  price: number;
  change: number;
  change_pct: number;
  market_state: string;
}

export interface MarketGlobalResponse {
  last_updated: string;
  items: MarketGlobalItem[];
}
