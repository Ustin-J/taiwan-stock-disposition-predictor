"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Flame, Search } from "lucide-react";
import { getDispositions, isTdrStock } from "@/lib/api";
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
} from "@/lib/format";
import type {
  DispositionSortBy,
  DispositionTotalDays,
  DispositionItem,
  MarketType,
  OffenseTypeFilter,
} from "@/types/api";

interface DispositionsTabProps {
  forceMock: boolean;
  quoteSource?: string | null;
  onDataSourceChange: (source: DataSourceMode) => void;
  onLastPolledChange?: (timeStr: string) => void;
  refreshSignal?: number;
  onSelectStock?: (stockId: string) => void;
}

export function DispositionsTab({
  forceMock,
  quoteSource,
  onDataSourceChange,
  onLastPolledChange,
  refreshSignal,
  onSelectStock,
}: DispositionsTabProps) {
  const [market, setMarket] = useState<MarketType>("ALL");
  const [totalDaysFilter, setTotalDaysFilter] = useState<DispositionTotalDays>("ALL");
  const [offenseType, setOffenseType] = useState<OffenseTypeFilter>("ALL");
  const [sortBy, setSortBy] = useState<DispositionSortBy>("cumulative_return_asc");
  const [search, setSearch] = useState("");
  const [onlyMa20Pullback, setOnlyMa20Pullback] = useState(false);
  const [items, setItems] = useState<DispositionItem[]>([]);
  const [dataDate, setDataDate] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [isInitializing, setIsInitializing] = useState(true);
  const [syncMessage, setSyncMessage] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const isFetchingRef = useRef(false);
  const isLiveFetchingRef = useRef(false);
  const itemsRef = useRef<DispositionItem[]>([]);
  itemsRef.current = items;
  const [detectedQuoteSource, setDetectedQuoteSource] = useState<string | null>(null);
  const effectiveQuoteSource = quoteSource || detectedQuoteSource;

  const fetchDispositions = useCallback(async (silent = false) => {
    if (silent && isFetchingRef.current) return;
    isFetchingRef.current = true;
    if (!silent) setLoading(true);
    try {
      const res = await getDispositions({
        market,
        total_days: totalDaysFilter,
        offense_type: offenseType,
        sort_by: sortBy,
        search,
      });
      setItems(res.data.items);
      setDataDate(res.data.data_date);
      if (res.data.quote_source) {
        setDetectedQuoteSource(res.data.quote_source);
      }
      setIsInitializing(Boolean(res.data.is_initializing));
      setSyncMessage(res.data.sync_message || "");
      onDataSourceChange(res.source);
      onLastPolledChange?.(
        new Date().toLocaleTimeString("zh-TW", { hour12: false })
      );
      setError(null);
    } catch (err) {
      onDataSourceChange("error");
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      isFetchingRef.current = false;
      if (!silent) setLoading(false);
    }
  }, [market, totalDaysFilter, offenseType, sortBy, search, onDataSourceChange, onLastPolledChange]);

  useEffect(() => {
    fetchDispositions();
  }, [fetchDispositions]);

  // Accelerated 3s polling while backend cold-start initialization is in progress
  useEffect(() => {
    if (!isInitializing) return;
    const timer = setInterval(() => {
      if (!document.hidden) {
        fetchDispositions(true);
      }
    }, 3000);
    return () => clearInterval(timer);
  }, [isInitializing, fetchDispositions]);

  const pollLiveQuotes = useCallback(async () => {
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
      const qMap = (payload?.quotes || {}) as Record<
        string,
        { price: number; change_pct: number; volume_lots: number }
      >;
      if (Object.keys(qMap).length > 0) {
        setItems((prev) =>
          prev.map((item) => {
            const q = qMap[item.stock_id];
            if (!q) return item;
            const baseP = item.base_close_price;
            const cumRet =
              baseP && baseP > 0
                ? Number((((q.price - baseP) / baseP) * 100).toFixed(2))
                : item.cumulative_return_pct;
            return {
              ...item,
              current_price: q.price,
              daily_change_pct: q.change_pct,
              volume_lots: q.volume_lots,
              cumulative_return_pct: cumRet,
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
  }, [onLastPolledChange]);

  // 2s fast in-memory polling when Yuanta is active; 15s polling on public source
  useEffect(() => {
    if (isInitializing) return;
    if (effectiveQuoteSource === "yuanta") {
      const fastTimer = setInterval(() => {
        if (!document.hidden) {
          pollLiveQuotes();
        }
      }, 2000);
      const fullTimer = setInterval(() => {
        if (!document.hidden) {
          fetchDispositions(true);
        }
      }, 60000);
      const handleVisibility = () => {
        if (!document.hidden) {
          pollLiveQuotes();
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
        fetchDispositions(true);
      }
    }, 15000);
    const handleVisibility = () => {
      if (!document.hidden) {
        fetchDispositions(true);
      }
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [isInitializing, effectiveQuoteSource, pollLiveQuotes, fetchDispositions]);

  useEffect(() => {
    if (refreshSignal && refreshSignal > 0) {
      fetchDispositions(true);
    }
  }, [refreshSignal, fetchDispositions]);

  const prodigalCount = items.filter(
    (i) => i.is_prodigal_zone || i.cumulative_return_pct <= -10.0
  ).length;
  const sunsetCount = items.filter(
    (i) => i.cumulative_return_pct <= -20.0
  ).length;
  const ma20PullbackCount = items.filter(
    (i) => Boolean(i.is_ma20_pullback)
  ).length;
  const displayedItems = onlyMa20Pullback
    ? items.filter((i) => Boolean(i.is_ma20_pullback))
    : items;

  return (
    <div className="space-y-4">
      {error && (
        <div className="px-4 py-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
          ⚠️ 處置坐牢中載入失敗：{error}
        </div>
      )}
      {/* Filter Bar */}
      <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4 flex flex-col xl:flex-row xl:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {/* Total Days Filter (2分盤: 關5天 / 關7天) */}
          <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
            {(
              [
                { value: "ALL", label: "全部天數" },
                { value: "5", label: "關5天" },
                { value: "7", label: "關7天" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.value}
                onClick={() => setTotalDaysFilter(opt.value)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                  totalDaysFilter === opt.value
                    ? "bg-amber-500/20 text-amber-400"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Offense Filter */}
          <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
            {(
              [
                { value: "ALL", label: "全部犯次" },
                { value: "初犯", label: "初犯" },
                { value: "累犯", label: "累犯" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.value}
                onClick={() => setOffenseType(opt.value)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                  offenseType === opt.value
                    ? "bg-amber-500/20 text-amber-400"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Market Filter */}
          <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
            {(
              [
                { value: "ALL", label: "全市場" },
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

          {/* Sort */}
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as DispositionSortBy)}
            className="bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-amber-500/50"
          >
            <option value="cumulative_return_asc">排序：累計跌幅最深 (浪子回頭)</option>
            <option value="cumulative_return_desc">排序：累計漲幅最高</option>
            <option value="daily_change_asc">排序：當日跌幅最深</option>
            <option value="daily_change_desc">排序：當日漲幅最高</option>
            <option value="remaining_days_asc">排序：即將出關 (處置末日優先)</option>
            <option value="remaining_days_desc">排序：剛進處置 (第 1 天優先)</option>
            <option value="volume_desc">排序：成交量最大 (由大到小)</option>
          </select>
        </div>

        {/* Search */}
        <div className="relative">
          <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜尋代號 / 股名..."
            className="w-full sm:w-52 bg-[#0B0E14] border border-[#1F2737] rounded-lg pl-8 pr-3 py-1.5 text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none focus:border-amber-500/50"
          />
        </div>
      </div>

      {/* Summary Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400 px-1">
        <div>
          資料基準日：
          <span className="font-mono text-slate-200">
            {loading || isInitializing ? "同步中..." : dataDate || "—"}
          </span>
          <span className="mx-2 text-slate-700">|</span>
          處置坐牢中：
          <span className="font-mono text-amber-400 font-semibold">
            {loading || isInitializing ? "—" : items.length}
          </span>{" "}
          檔
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <div className="flex items-center gap-1.5 text-emerald-400">
            <Flame className="w-3.5 h-3.5" />
            <span>
              浪子回頭觀察區（處置後累計 &le; -10%）：
              <strong className="font-mono">{prodigalCount}</strong> 檔
            </span>
          </div>
          <div className="flex items-center gap-1.5 text-fuchsia-300">
            <span>
              日落西山（&le; -20%）：
              <strong className="font-mono">{sunsetCount}</strong> 檔
            </span>
          </div>
          <button
            type="button"
            onClick={() => setOnlyMa20Pullback((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-xs font-medium transition-colors cursor-pointer ${
              onlyMa20Pullback
                ? "bg-cyan-500/25 text-cyan-200 border-cyan-400/60"
                : "bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20"
            }`}
            title="點擊僅顯示拉回 20MA 月線附近（±2% 支撐區）的處置股"
          >
            <span>
              柳暗花明 (<strong className="font-mono">{ma20PullbackCount}</strong>)
            </span>
            {onlyMa20Pullback && <span className="text-[10px] opacity-80">已篩選</span>}
          </button>
        </div>
      </div>

      {/* Table */}
      <div className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[#1F2737] bg-[#161B26] text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                <th className="py-3 px-4 sticky left-0 z-10 bg-[#161B26] whitespace-nowrap">股票名稱 / 代碼</th>
                <th className="py-3 px-3">分盤 / 犯次</th>
                <th className="py-3 px-3">處置起訖日</th>
                <th className="py-3 px-3 text-center">處置進度</th>
                <th className="py-3 px-3 text-right">現價 / 成交量</th>
                <th className="py-3 px-3 text-right">基準價</th>
                <th className="py-3 px-3 text-right">處置後累計漲跌幅</th>
                <th className="py-3 px-4 text-right">月斜 / 布林位階</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1F2737] text-xs">
              {loading || isInitializing ? (
                <tr>
                  <td colSpan={8} className="p-4">
                    <InitializingCard message={syncMessage} />
                  </td>
                </tr>
              ) : displayedItems.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center text-slate-500">
                    {onlyMa20Pullback
                      ? "目前無符合「柳暗花明（20MA）」條件的處置股"
                      : "查無符合條件的處置股"}
                  </td>
                </tr>
              ) : (
                displayedItems.map((item) => {
                  const isSunset = item.cumulative_return_pct <= -20.0;
                  const isProdigal =
                    item.is_prodigal_zone || item.cumulative_return_pct <= -10.0;
                  const isMa20Pullback = Boolean(item.is_ma20_pullback);
                  return (
                    <tr
                      key={item.stock_id}
                      onDoubleClick={() => onSelectStock?.(item.stock_id)}
                      className={`transition-colors hover:bg-[#181D29] ${
                        isSunset
                          ? "bg-fuchsia-950/15"
                          : isProdigal
                            ? "bg-emerald-950/15"
                            : ""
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
                        <div className="text-[11px] text-slate-500 mt-0.5 max-w-xs truncate" title={item.reason}>
                          {item.reason}
                        </div>
                      </td>

                      {/* Interval / Offense */}
                      <td className="py-3 px-3">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span
                            className={`px-1.5 py-0.5 rounded font-mono text-[11px] font-semibold border ${
                              item.matching_interval_min === 20
                                ? "bg-red-500/15 text-red-400 border-red-500/30"
                                : "bg-amber-500/15 text-amber-400 border-amber-500/30"
                            }`}
                          >
                            {item.matching_interval_min}分盤
                          </span>
                          <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 text-[11px]">
                            {item.offense_type}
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
                          {item.is_extended && (
                            <span
                              className="px-1.5 py-0.5 rounded bg-orange-500/20 text-orange-300 border border-orange-500/40 text-[11px] font-semibold whitespace-nowrap"
                              title={item.extended_detail || "處置期間再次處置（關中關）"}
                            >
                              延長處置（關中關）
                            </span>
                          )}
                        </div>
                      </td>

                      {/* Period */}
                      <td className="py-3 px-3 font-mono text-slate-300">
                        {item.disposition_periods && item.disposition_periods.length > 1 ? (
                          <div className="flex flex-col gap-1">
                            {item.disposition_periods.map((p, idx) => {
                              const isOrig = idx === 0 || p.label === "原";
                              return (
                                <div
                                  key={`${p.start_date}-${p.end_date}-${idx}`}
                                  className="flex items-center gap-1.5 whitespace-nowrap"
                                >
                                  <span
                                    className={`inline-flex items-center justify-center w-4 h-4 rounded text-[10px] font-sans font-semibold shrink-0 ${
                                      isOrig
                                        ? "bg-slate-700/80 text-slate-300 border border-slate-600/60"
                                        : "bg-orange-500/20 text-orange-300 border border-orange-500/40"
                                    }`}
                                  >
                                    {p.label || (isOrig ? "原" : "新")}
                                  </span>
                                  <span
                                    className={`tabular-nums whitespace-nowrap ${
                                      isOrig
                                        ? "text-[11px] text-slate-400"
                                        : "text-xs text-slate-100 font-semibold"
                                    }`}
                                  >
                                    {p.start_date} ~ {p.end_date}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        ) : (
                          <>
                            <div className="tabular-nums whitespace-nowrap">{item.start_date}</div>
                            <div className="text-[11px] text-slate-500 tabular-nums whitespace-nowrap">
                              ~ {item.end_date}
                            </div>
                          </>
                        )}
                      </td>

                      {/* Elapsed progress */}
                      <td className="py-3 px-3 text-center">
                        {(() => {
                          const elapsed =
                            item.elapsed_days ??
                            Math.max(1, item.total_days - item.remaining_days + 1);
                          const isLastDay = elapsed >= item.total_days;
                          return (
                            <span
                              className={`inline-flex items-center px-2.5 py-1 rounded-md font-mono font-bold text-xs border whitespace-nowrap ${
                                isLastDay
                                  ? "bg-amber-500/20 text-amber-300 border-amber-500/40"
                                  : "bg-[#0B0E14] text-slate-200 border-[#1F2737]"
                              }`}
                            >
                              {isLastDay
                                ? `第 ${elapsed} / ${item.total_days} 天 · 明日出關`
                                : `第 ${elapsed} / ${item.total_days} 天`}
                            </span>
                          );
                        })()}
                      </td>

                      {/* Current price */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums">
                        <div
                          className={`text-sm font-bold ${getTwColorClass(
                            item.daily_change_pct
                          )}`}
                        >
                          {formatPrice(item.current_price)}
                        </div>
                        <div
                          className={`text-[11px] ${getTwColorClass(
                            item.daily_change_pct
                          )}`}
                        >
                          {formatSignedPct(item.daily_change_pct)}
                        </div>
                        <div className="text-[11px] text-slate-400">
                          {(item.volume_lots ?? 0).toLocaleString()} 張
                        </div>
                      </td>

                      {/* Base price */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums text-slate-300">
                        {formatPrice(item.base_close_price)}
                      </td>

                      {/* Cumulative Return */}
                      <td className="py-3 px-3 text-right font-mono tabular-nums">
                        <div
                          className={`text-sm font-bold ${getTwColorClass(
                            item.cumulative_return_pct
                          )}`}
                        >
                          {formatSignedPct(item.cumulative_return_pct)}
                        </div>
                        <div className="flex flex-wrap justify-end gap-1 mt-1">
                          {isSunset ? (
                            <span className="inline-block px-1.5 py-0.5 rounded text-fuchsia-300 bg-fuchsia-500/15 border border-fuchsia-400/40 text-[10px] font-sans font-semibold">
                              日落西山
                            </span>
                          ) : (
                            isProdigal && (
                              <span className="inline-block px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[10px] font-sans font-semibold">
                                🔥 浪子回頭觀察區
                              </span>
                            )
                          )}
                          {isMa20Pullback && (
                            <span className="inline-block px-1.5 py-0.5 rounded bg-cyan-500/20 text-cyan-300 border border-cyan-400/50 text-[10px] font-sans font-semibold">
                              柳暗花明 (20MA)
                            </span>
                          )}
                        </div>
                      </td>

                      {/* MA20 slope & BB */}
                      <td
                        className="py-3 px-4 text-right font-mono tabular-nums"
                        title={
                          item.ma20 != null
                            ? `20MA: ${formatPrice(item.ma20)} / 距月線 ${formatSignedPct(item.dist_to_ma20_pct, 2)}`
                            : "尚無足夠 20 日收盤資料"
                        }
                      >
                        <div className={getTwColorClass(item.ma20_slope)}>
                          月斜 {formatSignedPct(item.ma20_slope, 2)}
                        </div>
                        <div className="text-[11px] text-slate-400">
                          位階 {formatFixed(item.bb_position, 1)}
                        </div>
                        <div className="text-[11px] text-cyan-300/90 mt-0.5">
                          {item.ma20 != null
                            ? `20MA ${formatPrice(item.ma20)} (${formatSignedPct(item.dist_to_ma20_pct, 2)})`
                            : "20MA —"}
                        </div>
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
