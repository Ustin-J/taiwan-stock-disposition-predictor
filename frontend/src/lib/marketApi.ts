import type {
  MarketGlobalResponse,
  MarketIntradayResponse,
  MarketKlineResponse,
  MarketOverviewResponse,
  MarketSectorsResponse,
  MarketTxfLiveResponse,
} from "@/types/market";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL ??
  (process.env.NODE_ENV === "development" ? "http://localhost:8000" : "");

async function fetchMarketJson<T>(
  path: string,
  timeoutMs = 20000
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const url = `${API_BASE_URL}${path}`;
  try {
    const res = await fetch(url, {
      credentials: "include",
      cache: "no-store",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
      },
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

export async function getMarketOverview(): Promise<MarketOverviewResponse> {
  return fetchMarketJson<MarketOverviewResponse>("/api/market/overview");
}

export async function getMarketTxfLive(): Promise<MarketTxfLiveResponse> {
  return fetchMarketJson<MarketTxfLiveResponse>("/api/market/txf-live", 5000);
}

export async function getMarketIntraday(): Promise<MarketIntradayResponse> {
  return fetchMarketJson<MarketIntradayResponse>("/api/market/intraday");
}

export async function getMarketKline(
  period: "day" | "week" | "month" = "day",
  limit = 800
): Promise<MarketKlineResponse> {
  const sp = new URLSearchParams({ period, limit: String(limit) });
  return fetchMarketJson<MarketKlineResponse>(`/api/market/kline?${sp.toString()}`, 30000);
}

export async function getMarketSectors(): Promise<MarketSectorsResponse> {
  return fetchMarketJson<MarketSectorsResponse>("/api/market/sectors");
}

export async function getMarketGlobal(): Promise<MarketGlobalResponse> {
  return fetchMarketJson<MarketGlobalResponse>("/api/market/global");
}
