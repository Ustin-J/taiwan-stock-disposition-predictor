import type {
  AlertsResponse,
  AuthUser,
  DailyReportResponse,
  DispositionInterval,
  DispositionSortBy,
  DispositionStatsResponse,
  DispositionTotalDays,
  DispositionsResponse,
  DoubleBladeDetailResponse,
  DoubleBladePairsResponse,
  HealthResponse,
  MarkAllAlertsReadResponse,
  MarkAlertReadResponse,
  MarketType,
  OffenseTypeFilter,
  PredictionRuleType,
  PredictionSortBy,
  PredictionsResponse,
  RealtimeQuotesResponse,
  SignalBacktestExitTiming,
  SignalBacktestResponse,
} from "@/types/api";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL ??
  (process.env.NODE_ENV === "development" ? "http://localhost:8000" : "");

export type DataSourceMode = "live" | "error";

export interface ApiResult<T> {
  data: T;
  source: DataSourceMode;
  error?: string;
}

export async function fetchJsonWithTimeout<T>(
  path: string,
  options?: RequestInit,
  timeoutMs = 25000
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const url = `${API_BASE_URL}${path}`;
  try {
    const res = await fetch(url, {
      ...options,
      credentials: "include",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        ...(options?.headers || {}),
      },
      cache: "no-store",
    });
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new Error(`API 請求失敗 (${res.status}) ${path}: ${body || res.statusText}`);
    }
    return (await res.json()) as T;
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      throw new Error(`API 連線逾時 (${timeoutMs}ms): ${url}`);
    }
    if (err instanceof Error) {
      throw err;
    }
    throw new Error(`API 未知錯誤: ${String(err)}`);
  } finally {
    clearTimeout(timer);
  }
}

function buildQuery(params: Record<string, string | number | boolean | undefined>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== "") {
      sp.set(k, String(v));
    }
  });
  const q = sp.toString();
  return q ? `?${q}` : "";
}

export async function getPredictions(params: {
  market?: MarketType;
  rule_type?: PredictionRuleType;
  search?: string;
  sort_by?: PredictionSortBy;
  show_all?: boolean;
  forceMock?: boolean;
}): Promise<ApiResult<PredictionsResponse>> {
  const { forceMock: _ignored, ...query } = params;
  const data = await fetchJsonWithTimeout<PredictionsResponse>(
    `/api/predictions${buildQuery(query)}`
  );
  return { data, source: "live" };
}

export function isTdrStock(stockId: string, isTdr?: boolean): boolean {
  return Boolean(isTdr) || /^91\d{4}$/.test(stockId.trim());
}

export interface RefreshPredictionsResponse {
  status: string;
  throttled?: boolean;
  details?: {
    twse_latest_date?: string;
    tpex_latest_date?: string;
    attentions_saved?: number;
    dispositions_saved?: number;
  };
}

export async function refreshPredictions(): Promise<RefreshPredictionsResponse> {
  return fetchJsonWithTimeout<RefreshPredictionsResponse>(
    "/api/predictions/refresh",
    { method: "POST" },
    20000
  );
}

export async function getDispositions(params: {
  market?: MarketType;
  interval?: DispositionInterval;
  offense_type?: OffenseTypeFilter;
  total_days?: DispositionTotalDays;
  sort_by?: DispositionSortBy;
  search?: string;
  forceMock?: boolean;
}): Promise<ApiResult<DispositionsResponse>> {
  const { forceMock: _ignored, ...query } = params;
  const data = await fetchJsonWithTimeout<DispositionsResponse>(
    `/api/dispositions${buildQuery(query)}`
  );
  return { data, source: "live" };
}

export async function getDailyReport(params?: {
  date?: string;
  forceMock?: boolean;
}): Promise<ApiResult<DailyReportResponse>> {
  const data = await fetchJsonWithTimeout<DailyReportResponse>(
    `/api/daily-report${buildQuery({ date: params?.date })}`
  );
  return { data, source: "live" };
}

export async function getDispositionStats(params: {
  market?: MarketType;
  interval?: DispositionInterval;
  offense_type?: OffenseTypeFilter;
  total_days?: DispositionTotalDays;
  lookback_days?: number;
  since_date?: string;
  forceMock?: boolean;
}): Promise<ApiResult<DispositionStatsResponse>> {
  const { forceMock: _ignored, ...query } = params;
  const data = await fetchJsonWithTimeout<DispositionStatsResponse>(
    `/api/stats/disposition-performance${buildQuery(query)}`
  );
  return { data, source: "live" };
}

export async function getSignalBacktest(
  startDate = "2026-08-10",
  excludeLastDay = false,
  exitTiming: SignalBacktestExitTiming = "release_day",
  onlyBullish = true
): Promise<ApiResult<SignalBacktestResponse>> {
  const data = await fetchJsonWithTimeout<SignalBacktestResponse>(
    `/api/stats/signal-backtest${buildQuery({
      start_date: startDate,
      exclude_last_day: excludeLastDay,
      exit_timing: exitTiming,
      only_bullish: onlyBullish,
    })}`
  );
  return { data, source: "live" };
}

export async function getAlerts(params?: {
  unread_only?: boolean;
  limit?: number;
  forceMock?: boolean;
}): Promise<ApiResult<AlertsResponse>> {
  const data = await fetchJsonWithTimeout<AlertsResponse>(
    `/api/alerts${buildQuery({ unread_only: params?.unread_only, limit: params?.limit })}`
  );
  return { data, source: "live" };
}

export async function markAlertRead(
  id: number,
  _forceMock?: boolean
): Promise<ApiResult<MarkAlertReadResponse>> {
  const data = await fetchJsonWithTimeout<MarkAlertReadResponse>(
    `/api/alerts/${id}/read`,
    { method: "POST" }
  );
  return { data, source: "live" };
}

export async function markAllAlertsRead(
  _forceMock?: boolean
): Promise<ApiResult<MarkAllAlertsReadResponse>> {
  const data = await fetchJsonWithTimeout<MarkAllAlertsReadResponse>(
    `/api/alerts/read-all`,
    { method: "POST" }
  );
  return { data, source: "live" };
}

export async function getRealtimeQuotes(params?: {
  stock_ids?: string[];
  forceMock?: boolean;
}): Promise<ApiResult<RealtimeQuotesResponse>> {
  const q =
    params?.stock_ids && params.stock_ids.length > 0
      ? `?stock_ids=${encodeURIComponent(params.stock_ids.join(","))}`
      : "";
  const data = await fetchJsonWithTimeout<RealtimeQuotesResponse>(
    `/api/realtime/quotes${q}`
  );
  return { data, source: "live" };
}

export async function checkHealth(): Promise<ApiResult<HealthResponse>> {
  const data = await fetchJsonWithTimeout<HealthResponse>("/api/health", undefined, 3000);
  return { data, source: "live" };
}

export async function getAuthMe(): Promise<AuthUser | null> {
  const res = await fetch(`${API_BASE_URL}/api/auth/me`, {
    credentials: "include",
    cache: "no-store",
  });
  if (res.status === 401) {
    return null;
  }
  if (!res.ok) {
    throw new Error(`驗證登入狀態失敗 (${res.status})`);
  }
  return (await res.json()) as AuthUser;
}

export async function logoutAuth(): Promise<void> {
  await fetch(`${API_BASE_URL}/api/auth/logout`, {
    method: "POST",
    credentials: "include",
  });
}

export function getGoogleLoginUrl(): string {
  return `${API_BASE_URL}/api/auth/login`;
}

export async function getDoubleBladePairs(
  strictOnly?: boolean
): Promise<ApiResult<DoubleBladePairsResponse>> {
  const data = await fetchJsonWithTimeout<DoubleBladePairsResponse>(
    `/api/double-blade/pairs${buildQuery({ strict_only: strictOnly })}`
  );
  return { data, source: "live" };
}

export async function getDoubleBladeDetail(
  longId: string,
  shortId: string
): Promise<ApiResult<DoubleBladeDetailResponse>> {
  const data = await fetchJsonWithTimeout<DoubleBladeDetailResponse>(
    `/api/double-blade/detail/${encodeURIComponent(longId.trim())}/${encodeURIComponent(shortId.trim())}`,
    undefined,
    20000
  );
  return { data, source: "live" };
}
