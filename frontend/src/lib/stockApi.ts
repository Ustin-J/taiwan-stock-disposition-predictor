import { fetchJsonWithTimeout, type ApiResult } from "@/lib/api";
import type {
  StockAttentionMonitorResponse,
  StockIntradayResponse,
  StockKlinePeriod,
  StockKlineResponse,
} from "@/types/stock";

export async function getStockIntraday(
  stockId: string
): Promise<ApiResult<StockIntradayResponse>> {
  const data = await fetchJsonWithTimeout<StockIntradayResponse>(
    `/api/stock/${encodeURIComponent(stockId)}/intraday`,
    undefined,
    15000
  );
  return { data, source: "live" };
}

export async function getStockKline(
  stockId: string,
  period: StockKlinePeriod = "day",
  limit = 800
): Promise<ApiResult<StockKlineResponse>> {
  const data = await fetchJsonWithTimeout<StockKlineResponse>(
    `/api/stock/${encodeURIComponent(stockId)}/kline?period=${encodeURIComponent(period)}&limit=${limit}`,
    undefined,
    25000
  );
  return { data, source: "live" };
}

export async function getStockAttentionMonitor(
  stockId: string
): Promise<ApiResult<StockAttentionMonitorResponse>> {
  const data = await fetchJsonWithTimeout<StockAttentionMonitorResponse>(
    `/api/stock/${encodeURIComponent(stockId)}/attention-monitor`,
    undefined,
    15000
  );
  return { data, source: "live" };
}
