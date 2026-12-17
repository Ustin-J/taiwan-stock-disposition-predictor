"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  HelpCircle,
  Info,
  Pause,
  Play,
  RefreshCw,
  Search,
} from "lucide-react";
import {
  getPredictions,
  getRealtimeQuotes,
  isTdrStock,
  refreshPredictions,
} from "@/lib/api";
import { InitializingCard } from "@/components/InitializingCard";
import { TradingFlagBadges } from "@/components/TradingFlagBadges";
import type { DataSourceMode } from "@/lib/api";
import {
  formatFixed,
  formatMarketLabel,
  formatPrice,
  formatSignedPct,
  getReasonTagBadgeClass,
  getTwColorClass,
  isValidNumber,
} from "@/lib/format";
import type {
  AlertItem,
  MarketSyncStatus,
  MarketType,
  PredictionItem,
  PredictionRuleType,
  PredictionSortBy,
} from "@/types/api";

interface PredictionsTabProps {
  forceMock: boolean;
  quoteSource?: string | null;
  onDataSourceChange: (source: DataSourceMode) => void;
  onMarketOpenChange: (isOpen: boolean) => void;
  onLiveQuoteChange?: (isLive: boolean) => void;
  onNewAlerts: (alerts: AlertItem[]) => void;
  onLastPolledChange?: (timeStr: string) => void;
  refreshSignal?: number;
  onSelectStock?: (stockId: string) => void;
}

function getScenarioBadgeMeta(item: PredictionItem): {
  label: string;
  badgeClass: string;
  title: string;
} | null {
  const scenario = item.trigger_scenario;
  if (!scenario || scenario === "announced") return null;
  const trigPriceStr = formatPrice(item.trigger_price);
  const volLotsStr = isValidNumber(item.trigger_volume_lots)
    ? `${item.trigger_volume_lots.toLocaleString()} 張`
    : "達標量";
  const volPriceStr = isValidNumber(item.vol_trigger_price)
    ? formatPrice(item.vol_trigger_price)
    : "25%門檻";

  switch (scenario) {
    case "price_only":
      return {
        label: "① 只看價",
        badgeClass: "bg-sky-500/15 text-sky-300 border-sky-500/35",
        title: `只看價：只看預測觸發價 (${item.is_bearish_trigger ? "≤" : "≥"} ${trigPriceStr})，不管成交量`,
      };
    case "volume_only":
      return {
        label: "② 只看量",
        badgeClass: "bg-cyan-500/15 text-cyan-300 border-cyan-500/35",
        title: `只看量：價已穩過 25% 且第一款 32% 今日難達標，只看成交量 ≥ ${volLotsStr}`,
      };
    case "price_and_volume":
      return {
        label: "③ 價＋量都要",
        badgeClass: "bg-purple-500/15 text-purple-300 border-purple-500/35",
        title: `價＋量都要：需現價 ≥ ${volPriceStr} 且量 ≥ ${volLotsStr} 同時達標才觸發`,
      };
    case "price_or_volume":
      return {
        label: "④ 價或量中一",
        badgeClass: "bg-orange-500/15 text-orange-300 border-orange-500/35",
        title: `價或量中一：價已過 25%，「觸發價 (${trigPriceStr})」或「觸發量 (${volLotsStr})」任中一邊即關`,
      };
    default:
      return null;
  }
}

function formatSyncTimeHHMM(val?: string | null): string | null {
  if (!val) return null;
  const trimmed = val.trim();
  if (/^\d{2}:\d{2}$/.test(trimmed)) return trimmed;
  const parsed = new Date(trimmed);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toLocaleTimeString("zh-TW", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function formatMmDd(dateStr?: string | null): string {
  if (!dateStr) return "—";
  const match = dateStr.trim().match(/^\d{4}[-/](\d{2})[-/](\d{2})/);
  if (match) return `${match[1]}/${match[2]}`;
  return dateStr;
}

export function PredictionsTab({
  forceMock,
  quoteSource,
  onDataSourceChange,
  onMarketOpenChange,
  onLiveQuoteChange,
  onNewAlerts,
  onLastPolledChange,
  refreshSignal,
  onSelectStock,
}: PredictionsTabProps) {
  const [market, setMarket] = useState<MarketType>("ALL");
  const [ruleType, setRuleType] = useState<PredictionRuleType>("ALL");
  const [sortBy, setSortBy] = useState<PredictionSortBy>("days_asc");
  const [showAll, setShowAll] = useState(false);
  const [search, setSearch] = useState("");
  const [items, setItems] = useState<PredictionItem[]>([]);
  const [dataDate, setDataDate] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [isInitializing, setIsInitializing] = useState(true);
  const [syncMessage, setSyncMessage] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const [polling, setPolling] = useState(true);
  const [isMarketOpen, setIsMarketOpen] = useState(false);
  const [isLiveQuote, setIsLiveQuote] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshFeedback, setRefreshFeedback] = useState<{
    message: string;
    isError?: boolean;
  } | null>(null);
  const [marketSyncStatus, setMarketSyncStatus] = useState<MarketSyncStatus | null>(null);
  const [lastPolled, setLastPolled] = useState<string>("");
  const itemsRef = useRef<PredictionItem[]>([]);
  const isFetchingRef = useRef(false);
  const isLiveFetchingRef = useRef(false);
  const [detectedQuoteSource, setDetectedQuoteSource] = useState<string | null>(null);
  const effectiveQuoteSource = quoteSource || detectedQuoteSource;
  const feedbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (feedbackTimerRef.current) {
        clearTimeout(feedbackTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    itemsRef.current = items;
  }, [items]);

  const fetchPredictions = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await getPredictions({
        market,
        rule_type: ruleType,
        sort_by: sortBy,
        show_all: showAll,
        search,
      });
      setItems(res.data.items);
      setDataDate(res.data.data_date);
      if (res.data.quote_source) {
        setDetectedQuoteSource(res.data.quote_source);
      }
      setMarketSyncStatus(res.data.market_sync_status ?? null);
      setIsInitializing(Boolean(res.data.is_initializing));
      setSyncMessage(res.data.sync_message || "");
      setIsMarketOpen(Boolean(res.data.is_market_open));
      onDataSourceChange(res.source);
      onMarketOpenChange(res.data.is_market_open);
      const live = res.data.is_live_quote ?? true;
      setIsLiveQuote(live);
      onLiveQuoteChange?.(live);
      if (live || !res.data.is_market_open) {
        const nowStr = new Date().toLocaleTimeString("zh-TW", { hour12: false });
        setLastPolled(nowStr);
        onLastPolledChange?.(nowStr);
      }
      setError(null);
    } catch (err) {
      onDataSourceChange("error");
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [market, ruleType, sortBy, showAll, search, onDataSourceChange, onMarketOpenChange, onLiveQuoteChange, onLastPolledChange]);

  const showFeedback = useCallback((message: string, isError = false) => {
    if (feedbackTimerRef.current) {
      clearTimeout(feedbackTimerRef.current);
    }
    setRefreshFeedback({ message, isError });
    feedbackTimerRef.current = setTimeout(() => {
      setRefreshFeedback(null);
      feedbackTimerRef.current = null;
    }, 5000);
  }, []);

  const handleManualRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      const res = await refreshPredictions();
      await fetchPredictions(true);
      if (res.throttled) {
        showFeedback("公告剛同步過，已為您重新載入最新預測資料");
      } else if (res.details) {
        const twseDate = formatMmDd(res.details.twse_latest_date);
        const tpexDate = formatMmDd(res.details.tpex_latest_date);
        const attCount = res.details.attentions_saved ?? 0;
        const dispCount = res.details.dispositions_saved ?? 0;
        showFeedback(
          `公告同步完成｜上市最新 ${twseDate}、上櫃最新 ${tpexDate}，新增注意 ${attCount} 筆、處置 ${dispCount} 筆`
        );
      } else {
        showFeedback("公告同步完成，已重新載入最新預測資料");
      }
    } catch (err) {
      showFeedback(
        `更新公告失敗：${err instanceof Error ? err.message : String(err)}`,
        true
      );
    } finally {
      setRefreshing(false);
    }
  }, [fetchPredictions, showFeedback]);

  useEffect(() => {
    fetchPredictions();
  }, [fetchPredictions]);

  // Accelerated 3s polling while backend cold-start initialization is in progress
  useEffect(() => {
    if (!isInitializing) return;
    const timer = setInterval(() => {
      fetchPredictions(true);
    }, 3000);
    return () => clearInterval(timer);
  }, [isInitializing, fetchPredictions]);

  const pollRealtime = useCallback(async () => {
    if (isFetchingRef.current) return;
    const ids = Array.from(new Set(itemsRef.current.map((i) => i.stock_id)));
    if (ids.length === 0) return;
    isFetchingRef.current = true;
    try {
      const res = await getRealtimeQuotes({ stock_ids: ids });
      setIsMarketOpen(Boolean(res.data.is_market_open));
      onMarketOpenChange(res.data.is_market_open);
      const live =
        (res.data.is_live_quote ?? true) &&
        (!res.data.is_market_open || res.data.quotes.length > 0);
      setIsLiveQuote(live);
      onLiveQuoteChange?.(live);
      if (live || !res.data.is_market_open) {
        const polledStr = new Date().toLocaleTimeString("zh-TW", {
          hour12: false,
        });
        setLastPolled(polledStr);
        onLastPolledChange?.(polledStr);
      }
      if (res.data.quotes.length > 0) {
        const quoteMap = new Map(res.data.quotes.map((q) => [q.stock_id, q]));
        setItems((prev) =>
          prev.map((item) => {
            const q = quoteMap.get(item.stock_id);
            if (!q) return item;
            const reached = q.is_tingpai_reached;
            const distPct =
              item.trigger_price > 0
                ? Number(
                    (((item.trigger_price - q.price) / q.price) * 100).toFixed(2)
                  )
                : item.distance_to_trigger_price_pct;
            const liveVol = q.current_volume ?? q.volume_lots;
            const liveEstVol = q.estimated_volume ?? q.est_volume_lots;
            const trigVol = item.trigger_volume_lots;
            const volMet = Boolean(
              item.volume_required &&
                trigVol !== null &&
                trigVol !== undefined &&
                trigVol > 0 &&
                Math.max(liveVol, liveEstVol) >= trigVol
            );
            const isUnreachable =
              item.trigger_price_note === "跌停亦不達標" ||
              item.trigger_price_note === "漲停亦不達標";
            const volPriceMet =
              item.vol_trigger_price != null && item.vol_trigger_price > 0
                ? q.price >= item.vol_trigger_price
                : Boolean(item.vol_price_met);
            const volConditionMode =
              item.volume_required === false
                ? "ignore_volume"
                : volPriceMet
                  ? "volume_only"
                  : "price_and_volume";
            const volPriceUnreach = Boolean(item.vol_price_unreachable);
            let triggerScenario = item.trigger_scenario;
            if (item.is_upcoming_disposition) {
              triggerScenario = "announced";
            } else if (item.volume_required === false || volPriceUnreach) {
              triggerScenario = "price_only";
            } else if (volPriceMet && isUnreachable) {
              triggerScenario = "volume_only";
            } else if (!volPriceMet) {
              triggerScenario = "price_and_volume";
            } else {
              triggerScenario = "price_or_volume";
            }
            return {
              ...item,
              current_price: q.price,
              change_pct: q.change_pct,
              volume_lots: liveVol,
              current_volume: liveVol,
              est_volume_lots: liveEstVol,
              estimated_volume: liveEstVol,
              volume_met: volMet,
              vol_price_met: volPriceMet,
              vol_condition_mode: volConditionMode,
              trigger_scenario: triggerScenario,
              turnover_rate:
                q.turnover_rate !== undefined && q.turnover_rate > 0
                  ? q.turnover_rate
                  : item.turnover_rate,
              is_tingpai_reached: reached,
              distance_to_trigger_price_pct: distPct,
              status_light: item.is_upcoming_disposition || reached
                ? "RED"
                : !isUnreachable && Math.abs(distPct) <= 3.0
                  ? "YELLOW"
                  : "GREEN",
            };
          })
        );
      }
      if (res.data.new_alerts && res.data.new_alerts.length > 0) {
        onNewAlerts(res.data.new_alerts);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      isFetchingRef.current = false;
    }
  }, [onMarketOpenChange, onLiveQuoteChange, onNewAlerts, onLastPolledChange]);

  const pollLiveMemoryQuotes = useCallback(async () => {
    if (isLiveFetchingRef.current) return;
    const ids = itemsRef.current.map((it) => it.stock_id).filter(Boolean);
    if (ids.length === 0) return;
    isLiveFetchingRef.current = true;
    try {
      const resp = await fetch(
        `/api/quotes/live?stock_ids=${encodeURIComponent(ids.join(","))}`,
        { cache: "no-store" }
      );
      if (!resp.ok) return;
      const payload = await resp.json();
      if (typeof payload?.is_market_open === "boolean") {
        onMarketOpenChange(payload.is_market_open);
      }
      const qMap = (payload?.quotes || {}) as Record<
        string,
        {
          price: number;
          change_pct: number;
          volume_lots: number;
          est_volume_lots: number;
          turnover_rate?: number;
        }
      >;
      if (Object.keys(qMap).length > 0) {
        setItems((prev) =>
          prev.map((item) => {
            const q = qMap[item.stock_id];
            if (!q) return item;
            const liveVol = q.volume_lots;
            const liveEstVol = q.est_volume_lots;
            const distPct =
              item.trigger_price > 0
                ? Number(
                    (((item.trigger_price - q.price) / q.price) * 100).toFixed(2)
                  )
                : item.distance_to_trigger_price_pct;
            const isDown =
              Boolean(item.trigger_price_note?.includes("偏低") || item.trigger_price_note?.includes("跌")) ||
              Boolean(item.trigger_rule_tag?.includes("偏低") || item.trigger_rule_tag?.includes("跌")) ||
              Boolean(item.reason_tags?.includes("跌太兇"));
            const isUnreachable =
              item.trigger_price_note === "跌停亦不達標" ||
              item.trigger_price_note === "漲停亦不達標";
            const priceMet =
              !isUnreachable &&
              item.trigger_price > 0 &&
              (isDown
                ? q.price <= item.trigger_price
                : q.price >= item.trigger_price);
            const volPriceMet =
              item.vol_trigger_price !== null &&
              item.vol_trigger_price !== undefined
                ? q.price >= item.vol_trigger_price
                : Boolean(item.vol_price_met);
            const trigVol = item.trigger_volume_lots;
            const volMet = Boolean(
              item.volume_required &&
                trigVol !== null &&
                trigVol !== undefined &&
                trigVol > 0 &&
                Math.max(liveVol, liveEstVol) >= trigVol
            );
            const reached = priceMet || (volPriceMet && volMet);
            return {
              ...item,
              current_price: q.price,
              change_pct: q.change_pct,
              volume_lots: liveVol,
              current_volume: liveVol,
              est_volume_lots: liveEstVol,
              estimated_volume: liveEstVol,
              volume_met: volMet,
              vol_price_met: volPriceMet,
              turnover_rate:
                q.turnover_rate !== undefined && q.turnover_rate > 0
                  ? q.turnover_rate
                  : item.turnover_rate,
              is_tingpai_reached: reached,
              distance_to_trigger_price_pct: distPct,
              status_light:
                item.is_upcoming_disposition || reached
                  ? "RED"
                  : !isUnreachable && Math.abs(distPct) <= 3.0
                    ? "YELLOW"
                    : "GREEN",
            };
          })
        );
      }
      onLastPolledChange?.(
        new Date().toLocaleTimeString("zh-TW", { hour12: false })
      );
    } catch {
      // Ignore transient polling errors
    } finally {
      isLiveFetchingRef.current = false;
    }
  }, [onMarketOpenChange, onLastPolledChange]);

  useEffect(() => {
    if (!polling || isInitializing) return;
    if (effectiveQuoteSource === "yuanta") {
      const fastTimer = setInterval(() => {
        if (!document.hidden) {
          pollLiveMemoryQuotes();
        }
      }, 2000);
      const fullTimer = setInterval(() => {
        if (!document.hidden) {
          pollRealtime();
        }
      }, 30000);
      const handleVisibility = () => {
        if (!document.hidden) {
          pollLiveMemoryQuotes();
        }
      };
      document.addEventListener("visibilitychange", handleVisibility);
      return () => {
        clearInterval(fastTimer);
        clearInterval(fullTimer);
        document.removeEventListener("visibilitychange", handleVisibility);
      };
    }

    const timer = setInterval(() => {
      if (!document.hidden) {
        pollRealtime();
      }
    }, 15000);
    const handleVisibility = () => {
      if (!document.hidden) {
        pollRealtime();
      }
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [polling, isInitializing, effectiveQuoteSource, pollLiveMemoryQuotes, pollRealtime]);

  useEffect(() => {
    if (refreshSignal && refreshSignal > 0) {
      pollRealtime();
    }
  }, [refreshSignal, pollRealtime]);

  return (
    <div className="space-y-4">
      {error && (
        <div className="px-4 py-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
          ⚠️ 注意預測載入失敗：{error}
        </div>
      )}
      {isMarketOpen && !isLiveQuote && !isInitializing && (
        <div className="px-4 py-2.5 rounded-lg bg-amber-500/15 border border-amber-500/40 text-amber-300 text-xs flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0 text-amber-400" />
          <span>
            即時報價異常（證交所 MIS 與備援來源暫無今日即時成交資料），目前暫時顯示為昨日收盤資料，請勿依此誤判盤中達標燈號。
          </span>
        </div>
      )}
      {/* Control Bar */}
      <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4 flex flex-col xl:flex-row xl:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {/* Market Filter */}
          <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
            {(
              [
                { value: "ALL", label: "全部市場" },
                { value: "TWSE", label: "上市" },
                { value: "TPEX", label: "上櫃" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.value}
                onClick={() => setMarket(opt.value)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                  market === opt.value
                    ? "bg-amber-500/20 text-amber-400"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Rule Type Filter */}
          <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737] overflow-x-auto">
            {(
              [
                { value: "ALL", label: "全部條款" },
                { value: "CLAUSE_1", label: "連3天第一款" },
                { value: "CONSECUTIVE", label: "連5天注意" },
                { value: "CUMULATIVE", label: "10日6次/30日12次" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.value}
                onClick={() => setRuleType(opt.value)}
                className={`px-2.5 py-1 rounded text-xs font-medium whitespace-nowrap transition-colors cursor-pointer ${
                  ruleType === opt.value
                    ? "bg-amber-500/20 text-amber-400"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Sort */}
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as PredictionSortBy)}
            className="bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-amber-500/50"
          >
            <option value="days_asc">排序：最快進入處置 (1日後優先)</option>
            <option value="distance_asc">排序：距離觸發價最近</option>
            <option value="streak_desc">排序：連次最高</option>
            <option value="change_desc">排序：漲幅最高</option>
            <option value="volume_desc">排序：成交量最大 (由大到小)</option>
          </select>

          {/* Show All Toggle */}
          <button
            onClick={() => setShowAll((v) => !v)}
            className={`px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer ${
              showAll
                ? "bg-amber-500/20 text-amber-400 border-amber-500/40"
                : "bg-[#0B0E14] text-slate-400 border-[#1F2737] hover:text-slate-200"
            }`}
            title="預設僅顯示最快 1～3 日後可能進入處置的風險股"
          >
            {showAll ? "顯示全部注意股：開" : "僅核心風險股 (1~3日)"}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Search */}
          <div className="relative flex-1 sm:flex-initial">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜尋代號 / 股名..."
              className="w-full sm:w-48 bg-[#0B0E14] border border-[#1F2737] rounded-lg pl-8 pr-3 py-1.5 text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none focus:border-amber-500/50"
            />
          </div>

          {/* Polling Controls */}
          <div className="flex items-center gap-1.5 bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2.5 py-1">
            <button
              onClick={() => setPolling((p) => !p)}
              className="flex items-center gap-1 text-xs text-slate-300 hover:text-amber-400 cursor-pointer"
              title={polling ? "暫停 15 秒即時輪詢" : "啟動 15 秒即時輪詢"}
            >
              {polling ? (
                <>
                  <Pause className="w-3.5 h-3.5 text-emerald-400" />
                  <span className="text-[11px] text-emerald-400 font-mono">
                    15s LIVE
                  </span>
                </>
              ) : (
                <>
                  <Play className="w-3.5 h-3.5 text-slate-400" />
                  <span className="text-[11px] text-slate-400 font-mono">
                    PAUSED
                  </span>
                </>
              )}
            </button>
            <span className="text-slate-700">|</span>
            <button
              onClick={handleManualRefresh}
              disabled={refreshing}
              className="flex items-center gap-1 text-slate-400 hover:text-amber-400 cursor-pointer disabled:opacity-50"
              title="手動重新抓取官方最新處置與注意公告"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin text-amber-400" : ""}`} />
              <span className="hidden sm:inline text-[11px]">更新公告</span>
            </button>
          </div>
        </div>
      </div>

      {/* Summary Strip */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 text-xs text-slate-400 px-1">
        <div className="flex flex-wrap items-center gap-y-1">
          <span>
            資料基準日：
            <span className="font-mono text-slate-200">
              {loading || isInitializing ? "同步中..." : dataDate || "—"}
            </span>
          </span>
          <span className="mx-2 text-slate-700">|</span>
          <span>
            聽牌監控標的：
            <span className="font-mono text-amber-400 font-semibold">
              {loading || isInitializing ? "—" : items.length}
            </span>{" "}
            檔
          </span>
          <span className="mx-2 text-slate-700">|</span>
          <span className="font-mono text-[11px] text-slate-400">
            上市公告：
            <span className="text-slate-200">
              {marketSyncStatus?.twse_latest_date || "—"}
            </span>
            {(() => {
              const t = formatSyncTimeHHMM(marketSyncStatus?.twse_last_sync_at);
              return t ? <span className="text-slate-500"> ({t}同步)</span> : null;
            })()}
            <span className="mx-1.5 text-slate-700">｜</span>
            上櫃公告：
            <span className="text-slate-200">
              {marketSyncStatus?.tpex_latest_date || "—"}
            </span>
            {(() => {
              const t = formatSyncTimeHHMM(marketSyncStatus?.tpex_last_sync_at);
              return t ? <span className="text-slate-500"> ({t}同步)</span> : null;
            })()}
          </span>
        </div>
        {lastPolled && (
          <div className="font-mono text-[11px] text-slate-500">
            報價更新：{lastPolled}
          </div>
        )}
      </div>

      {refreshFeedback && (
        <div
          className={`px-4 py-2.5 rounded-lg border text-xs flex items-center gap-2 transition-all ${
            refreshFeedback.isError
              ? "bg-red-500/15 border-red-500/40 text-red-300"
              : "bg-emerald-500/15 border-emerald-500/40 text-emerald-300"
          }`}
        >
          {refreshFeedback.isError ? (
            <AlertTriangle className="w-4 h-4 shrink-0 text-red-400" />
          ) : (
            <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-400" />
          )}
          <span className="font-medium">{refreshFeedback.message}</span>
        </div>
      )}

      {/* 四大處置觸發情境速查橫幅 */}
      <div className="rounded-xl bg-slate-900/70 border border-amber-500/30 px-3.5 py-2.5 text-xs flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="flex items-center gap-1.5 text-amber-400 font-semibold shrink-0">
          <Info className="w-4 h-4 shrink-0" />
          <span>四大情境速查：</span>
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/35 font-semibold whitespace-nowrap">
            ① 只看價
          </span>
          <span className="text-slate-300">純連3天第一款，只看預測觸發價、不管量</span>
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <span className="px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/35 font-semibold whitespace-nowrap">
            ② 只看量
          </span>
          <span className="text-slate-300">價已穩過25%，只看預測觸發量</span>
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <span className="px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/35 font-semibold whitespace-nowrap">
            ③ 價＋量都要
          </span>
          <span className="text-slate-300">未過25%，需「且價≥25%」與「觸發量」同時達標</span>
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <span className="px-1.5 py-0.5 rounded bg-orange-500/15 text-orange-300 border border-orange-500/35 font-semibold whitespace-nowrap">
            ④ 價或量中一
          </span>
          <span className="text-slate-300">價已過25%，「觸發價(32%)」或「觸發量」任中一邊即關</span>
        </div>
      </div>

      {/* Main Table */}
      <div className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[#1F2737] bg-[#161B26] text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                <th className="py-3 px-4 sticky left-0 z-10 bg-[#161B26] whitespace-nowrap">股票名稱 / 代碼</th>
                <th className="py-3 px-3 text-right">現價 / 漲幅</th>
                <th className="py-3 px-3 text-right">成交量 / 週轉率</th>
                <th className="py-3 px-3">連次 / 犯次</th>
                <th className="py-3 px-3 text-right">月線斜率 / 布林位階</th>
                <th className="py-3 px-3 text-right">
                  <span
                    className="inline-flex items-center justify-end gap-1 cursor-help"
                    title="依官方 6 日累積漲幅（每日漲幅相加）與高價差條款倒推；實務仍會受當日大盤與類股偏離度影響約 1%～3%"
                  >
                    預測觸發價 / 距離
                    <HelpCircle className="w-3.5 h-3.5 text-slate-500" />
                  </span>
                </th>
                <th className="py-3 px-3 text-right">預測觸發量</th>
                <th className="py-3 px-4">狀態燈號</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1F2737] text-xs">
              {loading || isInitializing ? (
                <tr>
                  <td colSpan={8} className="p-4">
                    <InitializingCard message={syncMessage} />
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center text-slate-500">
                    查無符合條件的注意預測標的
                  </td>
                </tr>
              ) : (
                items.map((item) => {
                  const isRed = item.status_light === "RED";
                  const isYellow = item.status_light === "YELLOW";
                  return (
                    <tr
                      key={item.stock_id}
                      onDoubleClick={() => onSelectStock?.(item.stock_id)}
                      className={`transition-colors hover:bg-[#181D29] ${
                        isRed ? "bg-red-950/15" : ""
                      }`}
                    >
                      {/* Stock */}
                      <td className="py-3 px-4 sticky left-0 z-10 bg-[#12161F] min-w-[230px]">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <button
                            type="button"
                            onClick={() => onSelectStock?.(item.stock_id)}
                            className="inline-flex items-center gap-1.5 text-left group cursor-pointer"
                          >
                            <span className="font-bold text-slate-100 text-sm whitespace-nowrap group-hover:text-amber-300 transition-colors">
                              {item.stock_name}
                            </span>
                            <span className="font-mono text-slate-400 whitespace-nowrap tabular-nums group-hover:text-amber-300 transition-colors">
                              {item.stock_id}
                            </span>
                          </button>
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 leading-none whitespace-nowrap">
                            {formatMarketLabel(item.market)}
                          </span>
                          {isTdrStock(item.stock_id, item.is_tdr) && (
                            <span className="bg-indigo-500/20 text-indigo-300 border border-indigo-400/40 px-1 py-0.5 rounded text-[10px] font-semibold leading-none whitespace-nowrap">
                              DR
                            </span>
                          )}
                          <TradingFlagBadges flags={item.trading_flags} />
                        </div>
                        <div className="text-[11px] text-slate-500 mt-0.5">
                          {item.trigger_rule}
                        </div>
                      </td>

                      {/* Price & Change */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums">
                        <div
                          className={`text-sm font-bold ${getTwColorClass(
                            item.change_pct
                          )}`}
                        >
                          {formatPrice(item.current_price)}
                        </div>
                        <div
                          className={`text-[11px] ${getTwColorClass(
                            item.change_pct
                          )}`}
                        >
                          {formatSignedPct(item.change_pct)}
                        </div>
                      </td>

                      {/* Volume, Est Vol & Turnover */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums">
                        {(() => {
                          const curVol = item.current_volume ?? item.volume_lots;
                          const estVol = item.estimated_volume ?? item.est_volume_lots;
                          const isHighTurnover =
                            isValidNumber(item.turnover_rate) && item.turnover_rate >= 10.0;
                          return (
                            <>
                              <div className="text-sm font-bold text-slate-100">
                                {isValidNumber(curVol) ? curVol.toLocaleString() : "-"} 張
                              </div>
                              {isMarketOpen && isValidNumber(estVol) && estVol !== curVol && (
                                <div className="text-[11px] text-slate-400">
                                  估 {estVol.toLocaleString()} 張
                                </div>
                              )}
                              <div
                                className={`text-[11px] ${
                                  isHighTurnover
                                    ? "text-amber-400 font-semibold"
                                    : "text-slate-400"
                                }`}
                              >
                                週轉 {formatFixed(item.turnover_rate, 2, "%")}
                              </div>
                            </>
                          );
                        })()}
                      </td>

                      {/* Streak & Offense */}
                      <td className="py-3 px-3">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-400 border border-amber-500/30 font-mono text-[11px] font-semibold">
                            連{item.attention_streak}
                          </span>
                          <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 text-[11px]">
                            {item.offense_type} · {item.predicted_interval_min}分盤 · 關{item.predicted_total_days ?? (item.offense_type === "累犯" ? 7 : 5)}天
                          </span>
                          {(item.reason_tags || []).map((tag) => (
                            <span
                              key={tag}
                              className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold whitespace-nowrap ${
                                tag === "溢折價"
                                  ? "bg-indigo-500/15 text-indigo-300 border-indigo-400/35"
                                  : getReasonTagBadgeClass(tag)
                              }`}
                            >
                              {tag}
                            </span>
                          ))}
                        </div>
                        <div className="text-[11px] text-slate-500 font-mono mt-1">
                          款一:{item.attention_clause1_streak} / 10日:{item.attention_10d} / 30日:{item.attention_30d}
                        </div>
                      </td>

                      {/* MA20 slope & BB position */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums">
                        <div className={getTwColorClass(item.ma20_slope)}>
                          月斜 {formatSignedPct(item.ma20_slope, 2)}
                        </div>
                        <div className="text-[11px] text-slate-400">
                          布林位階{" "}
                          <span
                            className={
                              isValidNumber(item.bb_position) && item.bb_position >= 7
                                ? "text-red-400 font-semibold"
                                : "text-slate-300"
                            }
                          >
                            {formatFixed(item.bb_position, 1)}
                          </span>
                        </div>
                      </td>

                      {/* Trigger Price & Distance */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums">
                        {item.is_upcoming_disposition ? (
                          <div>
                            <div className="text-red-400 font-bold text-xs">
                              官方已達標
                            </div>
                            <div className="text-[11px] text-amber-300/90 mt-0.5">
                              確定進入處置
                            </div>
                          </div>
                        ) : (
                          (() => {
                            const isBearish = Boolean(item.is_bearish_trigger);
                            const dist = item.distance_to_trigger_price_pct;
                            const hasDist = isValidNumber(dist);
                            const absDist = hasDist ? Math.abs(dist).toFixed(2) : null;
                            const isBroken = hasDist && (isBearish ? dist >= 0 : dist <= 0);
                            const isUnreachable =
                              item.trigger_price_note === "跌停亦不達標" ||
                              item.trigger_price_note === "漲停亦不達標";
                            const isNear3Pct =
                              !isBroken && !isUnreachable && hasDist && Math.abs(dist) <= 3.0;
                            const distText =
                              absDist === null
                                ? "—"
                                : isBroken
                                  ? `${isBearish ? "已跌破" : "已漲破"} ${absDist}%`
                                  : `${isBearish ? "再跌" : "再漲"} ${absDist}% 觸發`;
                            return (
                              <div>
                                <div className="flex items-center justify-end gap-1.5 flex-wrap">
                                  {item.trigger_rule_tag === "高價差條款" && (
                                    <span className="text-[10px] px-1 py-0.5 rounded bg-purple-500/20 text-purple-300 border border-purple-500/30 leading-none">
                                      價差條款
                                    </span>
                                  )}
                                  <span
                                    className={`text-[10px] px-1.5 py-0.5 rounded border leading-none font-sans font-semibold ${
                                      isBearish
                                        ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/40"
                                        : "bg-rose-500/15 text-rose-300 border-rose-500/40"
                                    }`}
                                  >
                                    {isBearish ? "跌破" : "漲破"}
                                  </span>
                                  <span className="text-amber-400 font-semibold whitespace-nowrap">
                                    {isBearish ? "≤" : "≥"} {formatPrice(item.trigger_price)}
                                  </span>
                                </div>
                                <div className="flex items-center justify-end gap-1.5 mt-0.5 flex-wrap">
                                  {item.trigger_price_note && (
                                    <span
                                      className={`text-[10px] px-1.5 py-0.5 rounded border leading-none font-semibold ${
                                        item.trigger_price_note === "跌停仍達標" ||
                                        item.trigger_price_note === "漲停仍達標"
                                          ? "bg-red-500/20 text-red-300 border-red-500/40"
                                          : "bg-slate-800 text-slate-300 border-slate-600"
                                      }`}
                                    >
                                      {item.trigger_price_note}
                                    </span>
                                  )}
                                  <span
                                    className={`text-[11px] font-sans whitespace-nowrap ${
                                      isBroken
                                        ? "text-red-400 font-bold"
                                        : isNear3Pct
                                          ? "text-amber-400 font-semibold"
                                          : "text-slate-400"
                                    }`}
                                  >
                                    {distText}
                                  </span>
                                </div>
                              </div>
                            );
                          })()
                        )}
                      </td>

                      {/* Trigger Volume */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums">
                        {item.is_upcoming_disposition ? (
                          <div>
                            <div className="text-red-400 font-bold text-xs">
                              官方已達標
                            </div>
                            <div className="text-[11px] text-amber-300/90 mt-0.5">
                              {item.disposition_start_date && item.disposition_end_date
                                ? `處置 ${item.disposition_start_date.slice(5).replace("-", "/")} - ${item.disposition_end_date.slice(5).replace("-", "/")}`
                                : "確定進入處置"}
                            </div>
                          </div>
                        ) : (item.trigger_scenario === "price_only" || item.vol_condition_mode === "ignore_volume" || item.volume_required === false) ? (
                          <div>
                            <div className="text-slate-400 font-medium text-xs">
                              不限成交量
                            </div>
                            <div className="text-[11px] text-slate-500 mt-0.5">
                              {item.vol_price_unreachable && item.volume_required !== false
                                ? "25%難達標"
                                : "連3天第一款只看價"}
                            </div>
                          </div>
                        ) : (
                          <div>
                            <div
                              className={`font-semibold ${
                                item.volume_met
                                  ? item.vol_price_met
                                    ? "text-red-400"
                                    : "text-amber-300"
                                  : "text-slate-200"
                              }`}
                            >
                              {isValidNumber(item.trigger_volume_lots)
                                ? `${item.trigger_volume_lots.toLocaleString()} 張`
                                : "—"}
                            </div>
                            <div className="text-[11px] mt-0.5 flex items-center justify-end gap-1.5">
                              {item.volume_met ? (
                                <span
                                  className={
                                    item.vol_price_met
                                      ? "text-red-400 font-semibold"
                                      : "text-amber-300 font-medium"
                                  }
                                >
                                  {item.vol_price_met ? "量價已達標" : "量已達標・待價"}
                                </span>
                              ) : (
                                <span className="text-slate-500">
                                  {item.trigger_volume_label ||
                                    `門檻週轉 ${formatFixed(item.trigger_turnover_rate, 1, "%")}`}
                                </span>
                              )}
                            </div>
                            <div className="text-[10px] mt-1 flex items-center justify-end">
                              {item.vol_condition_mode === "volume_only" ? (
                                <span className="px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 font-sans font-medium whitespace-nowrap">
                                  價已達25%・只看量
                                </span>
                              ) : item.vol_price_unreachable ? (
                                <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 font-sans whitespace-nowrap">
                                  漲停亦難達25%
                                </span>
                              ) : isValidNumber(item.vol_trigger_price) ? (
                                <span className="text-amber-300/90 font-semibold whitespace-nowrap">
                                  且價 ≥ {formatPrice(item.vol_trigger_price)}
                                </span>
                              ) : null}
                            </div>
                          </div>
                        )}
                      </td>

                      {/* Status Light & Days to Disposition */}
                      <td className="py-3 px-4 space-y-1.5">
                        {item.is_upcoming_disposition ? (
                          <>
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="inline-block px-1.5 py-0.5 rounded bg-red-600/30 text-red-200 border border-red-500/60 text-[10px] font-bold">
                                官方已公告
                              </span>
                              <span className="inline-block px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[11px] font-semibold">
                                {item.is_repeat_disposition ? "即將再次處置" : "即將進入處置"}
                              </span>
                            </div>
                            {item.disposition_start_date && item.disposition_end_date && (
                              <div className="text-[11px] font-mono text-amber-300/90">
                                處置期間 {item.disposition_start_date.slice(5).replace("-", "/")} - {item.disposition_end_date.slice(5).replace("-", "/")}
                              </div>
                            )}
                          </>
                        ) : (
                          <>
                            <div className="flex items-center gap-1.5 flex-wrap">
                              {(() => {
                                const sc = getScenarioBadgeMeta(item);
                                return sc ? (
                                  <span
                                    title={sc.title}
                                    className={`inline-block px-1.5 py-0.5 rounded border text-[10px] font-semibold whitespace-nowrap ${sc.badgeClass}`}
                                  >
                                    {sc.label}
                                  </span>
                                ) : null;
                              })()}
                              {item.is_official_tingpai && (
                                <span className="inline-block px-1.5 py-0.5 rounded bg-red-500/25 text-red-300 border border-red-500/40 text-[10px] font-bold">
                                  官方聽牌
                                </span>
                              )}
                              {(() => {
                                const d = item.days_to_disposition ?? 1;
                                const label = `最快 ${d} 日後${item.is_repeat_disposition ? "再次處置" : "進入處置"}`;
                                const cls =
                                  d === 1
                                    ? "bg-red-500/15 text-red-400 border-red-500/30 font-semibold"
                                    : d === 2
                                      ? "bg-amber-500/15 text-amber-400 border-amber-500/30 font-medium"
                                      : "bg-slate-800 text-slate-300 border-slate-700";
                                return (
                                  <span className={`inline-block px-2 py-0.5 rounded border text-[11px] ${cls}`}>
                                    {label}
                                  </span>
                                );
                              })()}
                            </div>
                            {isRed ? (
                              <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-red-500/20 border border-red-500/40 text-red-400 text-xs font-semibold">
                                <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                                <span>⚠️ 盤中已達處置標準</span>
                              </div>
                            ) : isYellow ? (
                              <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-amber-500/15 border border-amber-500/30 text-amber-400 text-xs font-medium">
                                <span className="w-2 h-2 rounded-full bg-amber-400 animate-pulse" />
                                <span>警戒 (3%內)</span>
                              </div>
                            ) : (
                              <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs font-medium">
                                <span className="w-2 h-2 rounded-full bg-emerald-400" />
                                <span>追蹤觀察</span>
                              </div>
                            )}
                          </>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
