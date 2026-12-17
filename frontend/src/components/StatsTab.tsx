"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getDispositionStats, getSignalBacktest } from "@/lib/api";
import { InitializingCard } from "@/components/InitializingCard";
import type { DataSourceMode } from "@/lib/api";
import {
  formatMarketLabel,
  formatPrice,
  formatSignedPct,
  getTwColorClass,
} from "@/lib/format";
import type {
  DispositionStatsResponse,
  DispositionTotalDays,
  MarketType,
  OffenseTypeFilter,
  SignalBacktestExitTiming,
  SignalBacktestResponse,
  SignalBacktestSummaryItem,
  TimelineStatItem,
} from "@/types/api";

interface StatsTabProps {
  forceMock: boolean;
  onDataSourceChange: (source: DataSourceMode) => void;
  onSelectStock?: (stockId: string) => void;
}

type StatsSubTab = "performance" | "signal-backtest";
type SignalFilter = "ALL" | "PRODIGAL" | "SUNSET" | "MA20_PULLBACK";
type ResultFilter = "ALL" | "win" | "loss";

function getSignalBadgeClass(sigType: string): string {
  switch (sigType) {
    case "SUNSET":
      return "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-400/40";
    case "MA20_PULLBACK":
      return "bg-cyan-500/15 text-cyan-300 border-cyan-400/40";
    case "PRODIGAL":
    default:
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/40";
  }
}

export function StatsTab({ forceMock, onDataSourceChange, onSelectStock }: StatsTabProps) {
  const [subTab, setSubTab] = useState<StatsSubTab>("performance");
  const [market, setMarket] = useState<MarketType>("ALL");
  const [totalDaysFilter, setTotalDaysFilter] = useState<DispositionTotalDays>("ALL");
  const [offenseType, setOffenseType] = useState<OffenseTypeFilter>("ALL");
  const [periodMode, setPeriodMode] = useState<string>("60");
  const [stats, setStats] = useState<DispositionStatsResponse | null>(null);
  const [onlyReleased, setOnlyReleased] = useState<boolean>(false);
  const [caseSearch, setCaseSearch] = useState<string>("");
  const [casePage, setCasePage] = useState<number>(1);
  const [casePageSize, setCasePageSize] = useState<number>(30);
  const [loading, setLoading] = useState(true);
  const [isInitializing, setIsInitializing] = useState(true);
  const [syncMessage, setSyncMessage] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  const [backtest, setBacktest] = useState<SignalBacktestResponse | null>(null);
  const [btLoading, setBtLoading] = useState(false);
  const [btError, setBtError] = useState<string | null>(null);
  const [sigFilter, setSigFilter] = useState<SignalFilter>("ALL");
  const [resFilter, setResFilter] = useState<ResultFilter>("ALL");
  const [excludeLastDay, setExcludeLastDay] = useState<boolean>(false);
  const [onlyBullish, setOnlyBullish] = useState<boolean>(true);
  const [exitTiming, setExitTiming] = useState<SignalBacktestExitTiming>("release_day");

  const fetchStats = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const isSinceNewRule = periodMode === "since:2026-08-10";
      const res = await getDispositionStats({
        market,
        total_days: totalDaysFilter,
        offense_type: offenseType,
        lookback_days: isSinceNewRule ? 3650 : Number(periodMode),
        since_date: isSinceNewRule ? "2026-08-10" : undefined,
      });
      setStats(res.data);
      setIsInitializing(Boolean(res.data.is_initializing));
      setSyncMessage(res.data.sync_message || "");
      onDataSourceChange(res.source);
      setError(null);
    } catch (err) {
      onDataSourceChange("error");
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [market, totalDaysFilter, offenseType, periodMode, onDataSourceChange]);

  const fetchBacktest = useCallback(async (silent = false) => {
    if (!silent) setBtLoading(true);
    try {
      const res = await getSignalBacktest("2026-08-10", excludeLastDay, exitTiming, onlyBullish);
      setBacktest(res.data);
      setIsInitializing(Boolean(res.data.is_initializing));
      setSyncMessage(res.data.sync_message || "");
      onDataSourceChange(res.source);
      setBtError(null);
    } catch (err) {
      onDataSourceChange("error");
      setBtError(err instanceof Error ? err.message : String(err));
    } finally {
      setBtLoading(false);
    }
  }, [excludeLastDay, exitTiming, onlyBullish, onDataSourceChange]);

  useEffect(() => {
    fetchStats();
  }, [fetchStats]);

  useEffect(() => {
    setCasePage(1);
  }, [onlyReleased, caseSearch, casePageSize, stats]);

  const filteredCases = useMemo(() => {
    const all = stats?.recent_cases ?? [];
    const q = caseSearch.trim().toLowerCase();
    return all.filter((c) => {
      if (onlyReleased && (c.post_1d_pct === null || c.post_1d_pct === undefined)) {
        return false;
      }
      if (q) {
        const hitId = c.stock_id.toLowerCase().includes(q);
        const hitName = c.stock_name.toLowerCase().includes(q);
        if (!hitId && !hitName) return false;
      }
      return true;
    });
  }, [stats?.recent_cases, onlyReleased, caseSearch]);

  const totalCasePages = useMemo(() => {
    if (casePageSize === 0 || filteredCases.length === 0) return 1;
    return Math.max(1, Math.ceil(filteredCases.length / casePageSize));
  }, [filteredCases.length, casePageSize]);

  const safeCasePage = Math.min(casePage, totalCasePages);

  const pagedCases = useMemo(() => {
    if (casePageSize === 0) return filteredCases;
    const start = (safeCasePage - 1) * casePageSize;
    return filteredCases.slice(start, start + casePageSize);
  }, [filteredCases, casePageSize, safeCasePage]);

  useEffect(() => {
    if (subTab === "signal-backtest") {
      fetchBacktest();
    }
  }, [subTab, excludeLastDay, exitTiming, onlyBullish, fetchBacktest]);

  useEffect(() => {
    if (!isInitializing) return;
    const timer = setInterval(() => {
      if (subTab === "signal-backtest") {
        fetchBacktest(true);
      } else {
        fetchStats(true);
      }
    }, 3000);
    return () => clearInterval(timer);
  }, [isInitializing, subTab, fetchStats, fetchBacktest]);

  const filteredTrades = (backtest?.trades ?? []).filter((t) => {
    if (sigFilter !== "ALL" && t.signal_type !== sigFilter) return false;
    if (resFilter !== "ALL" && t.status !== resFilter) return false;
    return true;
  });

  return (
    <div className="space-y-5">
      {/* Sub-Tab Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex items-center bg-[#12161F] p-1 rounded-xl border border-[#1F2737]">
          <button
            type="button"
            onClick={() => setSubTab("performance")}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
              subTab === "performance"
                ? "bg-amber-500/20 text-amber-400 border border-amber-500/30"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            處置前後單日統計
          </button>
          <button
            type="button"
            onClick={() => setSubTab("signal-backtest")}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
              subTab === "signal-backtest"
                ? "bg-cyan-500/20 text-cyan-300 border border-cyan-400/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            新制訊號勝率回測（2026/08/10 起）
          </button>
        </div>
      </div>

      {subTab === "signal-backtest" ? (
        <div className="space-y-5">
          {btError && (
            <div className="px-4 py-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
              ⚠️ 新制訊號勝率回測載入失敗：{btError}
            </div>
          )}

          {/* Formula Note */}
          <div className="rounded-xl bg-slate-900/70 border border-amber-500/30 px-4 py-3 flex flex-col lg:flex-row lg:items-center justify-between gap-2 text-xs">
            <div className="text-slate-300">
              <span className="font-semibold text-amber-400">回測口訣：</span>
              {exitTiming === "last_disp_day"
                ? `統計範圍：2026-08-10 新制起｜${onlyBullish ? "僅計入漲太兇進處置標的" : "含全部漲跌進處置標的"}｜訊號日收盤買進、抱至處置最後一日收盤結算（報酬 > 0% 為成功）`
                : `統計範圍：2026-08-10 新制起｜${onlyBullish ? "僅計入漲太兇進處置標的" : "含全部漲跌進處置標的"}｜訊號日收盤買進、抱至出關日收盤結算（報酬 > 0% 為成功）`}
            </div>
            <div className="text-slate-400 font-mono shrink-0">
              {onlyBullish ? "漲多處置樣本：" : "處置樣本："}
              <span className="text-slate-200 font-semibold">
                {backtest ? backtest.total_bullish_dispositions : "—"}
              </span>{" "}
              檔 ｜ 最早樣本：
              <span className="text-slate-200 font-semibold">
                {backtest?.earliest_sample_date || "—"}
              </span>{" "}
              ｜ 基準日：{backtest?.data_date || "—"}
            </div>
          </div>

          {btLoading || isInitializing ? (
            <InitializingCard message={syncMessage || "正在載入歷史訊號勝率回測..."} />
          ) : backtest ? (
            <>
              {/* 3-Column Summary Cards */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {(
                  [
                    {
                      title: "浪子回頭（-10%）",
                      subtitle: "處置期間收盤較基準價 <= -10%",
                      data: backtest.summary.prodigal,
                      accentBorder: "border-emerald-500/40",
                      accentText: "text-emerald-300",
                      accentBg: "bg-emerald-500/10",
                    },
                    {
                      title: "日落西山（-20%）",
                      subtitle: "處置期間收盤較基準價 <= -20%",
                      data: backtest.summary.sunset,
                      accentBorder: "border-fuchsia-400/40",
                      accentText: "text-fuchsia-300",
                      accentBg: "bg-fuchsia-500/10",
                    },
                    {
                      title: "柳暗花明（20MA）",
                      subtitle: "處置期間拉回月線 ±2% 支撐區",
                      data: backtest.summary.ma20_pullback,
                      accentBorder: "border-cyan-400/40",
                      accentText: "text-cyan-300",
                      accentBg: "bg-cyan-500/10",
                    },
                  ] as {
                    title: string;
                    subtitle: string;
                    data: SignalBacktestSummaryItem;
                    accentBorder: string;
                    accentText: string;
                    accentBg: string;
                  }[]
                ).map((card) => (
                  <div
                    key={card.title}
                    className={`rounded-xl bg-[#12161F] border ${card.accentBorder} p-4 flex flex-col justify-between gap-3`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className={`text-sm font-bold ${card.accentText}`}>
                          {card.title}
                        </div>
                        <div className="text-[11px] text-slate-400 mt-0.5">
                          {card.subtitle}
                        </div>
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-mono ${card.accentBg} ${card.accentText} border ${card.accentBorder}`}
                      >
                        觸發 {card.data.triggered_count} 筆
                      </span>
                    </div>

                    <div className="flex items-baseline justify-between border-y border-[#1F2737] py-3">
                      <div>
                        <div className="text-[11px] text-slate-400">
                          {exitTiming === "last_disp_day" ? "出場勝率" : "出關勝率"}
                        </div>
                        <div className={`text-3xl font-bold font-mono tabular-nums ${card.accentText}`}>
                          {card.data.settled_count > 0
                            ? `${card.data.win_rate_pct.toFixed(1)}%`
                            : "—"}
                        </div>
                      </div>
                      <div className="text-right">
                        <div className="text-[11px] text-slate-400">成功 / 已結算</div>
                        <div className="text-base font-mono font-semibold text-slate-200">
                          {card.data.win_count} / {card.data.settled_count}
                        </div>
                      </div>
                    </div>

                    <div className="grid grid-cols-3 gap-2 text-xs font-mono tabular-nums">
                      <div>
                        <div className="text-[10px] text-slate-500 font-sans">平均報酬</div>
                        <div className={`font-semibold ${getTwColorClass(card.data.avg_return_pct)}`}>
                          {card.data.settled_count > 0
                            ? formatSignedPct(card.data.avg_return_pct, 2)
                            : "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-500 font-sans">最大獲利</div>
                        <div className="text-red-400 font-semibold">
                          {card.data.settled_count > 0
                            ? formatSignedPct(card.data.max_gain_pct, 2)
                            : "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-500 font-sans">最大虧損</div>
                        <div className="text-emerald-400 font-semibold">
                          {card.data.settled_count > 0
                            ? formatSignedPct(card.data.max_loss_pct, 2)
                            : "—"}
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {/* Detail Table & Filters */}
              <section className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
                <div className="px-4 py-3 border-b border-[#1F2737] flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-semibold text-slate-200">
                      訊號觸發逐筆回測明細
                    </h3>
                    <p className="text-xs text-slate-500 mt-0.5">
                      顯示 {filteredTrades.length} 筆（依觸發日由新到舊排序）
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setOnlyBullish((prev) => !prev)}
                      title="開啟後，僅計入進處置前 6 個交易日累計漲幅 > 0%（漲太兇進處置）的標的，排除跌到進處置的標的"
                      className={`px-3 py-1.5 rounded-lg border text-xs font-semibold transition-colors cursor-pointer ${
                        onlyBullish
                          ? "bg-amber-500/20 text-amber-300 border-amber-400/50"
                          : "bg-[#0B0E14] text-slate-400 border-[#1F2737] hover:text-slate-200"
                      }`}
                    >
                      {onlyBullish ? "✓ 僅看漲多進處置" : "僅看漲多進處置"}
                    </button>

                    <div
                      className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]"
                      role="group"
                      aria-label="出場時機切換"
                    >
                      {(
                        [
                          { value: "release_day", label: "出關當日收盤" },
                          { value: "last_disp_day", label: "出關前一日收盤" },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          onClick={() => setExitTiming(opt.value)}
                          className={`px-2.5 py-1 rounded text-xs font-semibold transition-colors cursor-pointer ${
                            exitTiming === opt.value
                              ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                              : "text-slate-400 hover:text-slate-200 border border-transparent"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
                      {(
                        [
                          { value: "ALL", label: "全部訊號" },
                          { value: "PRODIGAL", label: "浪子回頭" },
                          { value: "SUNSET", label: "日落西山" },
                          { value: "MA20_PULLBACK", label: "柳暗花明" },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          onClick={() => setSigFilter(opt.value)}
                          className={`px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                            sigFilter === opt.value
                              ? "bg-cyan-500/20 text-cyan-300"
                              : "text-slate-400 hover:text-slate-200"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
                      {(
                        [
                          { value: "ALL", label: "全部結果" },
                          { value: "win", label: "僅看成功" },
                          { value: "loss", label: "僅看失敗" },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          onClick={() => setResFilter(opt.value)}
                          className={`px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                            resFilter === opt.value
                              ? "bg-amber-500/20 text-amber-400"
                              : "text-slate-400 hover:text-slate-200"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    <button
                      type="button"
                      onClick={() => setExcludeLastDay((prev) => !prev)}
                      title="開啟後，處置最後一個交易日才出現浪子回頭／日落西山／柳暗花明的標的將不計入勝率統計"
                      className={`px-3 py-1.5 rounded-lg border text-xs font-semibold transition-colors cursor-pointer ${
                        excludeLastDay
                          ? "bg-amber-500/20 text-amber-300 border-amber-400/50"
                          : "bg-[#0B0E14] text-slate-400 border-[#1F2737] hover:text-slate-200"
                      }`}
                    >
                      {excludeLastDay ? "✓ 已排除處置最後一天觸發" : "排除處置最後一天觸發"}
                    </button>
                  </div>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-[#1F2737] bg-[#161B26] text-[11px] font-semibold text-slate-400">
                        <th className="py-2.5 px-4 whitespace-nowrap">股票名稱 / 代碼</th>
                        <th className="py-2.5 px-3 whitespace-nowrap">訊號類型</th>
                        <th className="py-2.5 px-3 whitespace-nowrap">處置區間 (前6日)</th>
                        <th className="py-2.5 px-3 text-right whitespace-nowrap">觸發日 (買進價)</th>
                        <th className="py-2.5 px-3 text-right whitespace-nowrap">
                          {exitTiming === "last_disp_day" ? "出場日 (出場價)" : "出關日 (出場價)"}
                        </th>
                        <th className="py-2.5 px-3 text-right whitespace-nowrap">持有報酬率</th>
                        <th className="py-2.5 px-4 text-center whitespace-nowrap">判定結果</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1F2737] font-mono tabular-nums">
                      {filteredTrades.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="py-10 text-center text-slate-500 font-sans">
                            查無符合條件的訊號觸發紀錄
                          </td>
                        </tr>
                      ) : (
                        filteredTrades.map((t, idx) => (
                          <tr
                            key={`${t.stock_id}-${t.signal_type}-${t.entry_date}-${idx}`}
                            onDoubleClick={() => onSelectStock?.(t.stock_id)}
                            className="hover:bg-[#181D29]"
                          >
                            <td className="py-2.5 px-4 font-sans whitespace-nowrap">
                              <button
                                type="button"
                                onClick={() => onSelectStock?.(t.stock_id)}
                                className="inline-flex items-center gap-1.5 text-left group cursor-pointer mr-1.5"
                              >
                                <span className="font-semibold text-slate-100 group-hover:text-amber-300 transition-colors">
                                  {t.stock_name}
                                </span>
                                <span className="font-mono text-slate-400 group-hover:text-amber-300 transition-colors">
                                  {t.stock_id}
                                </span>
                              </button>
                              <span className="text-[10px] px-1 py-0.5 rounded bg-slate-800 text-slate-400">
                                {formatMarketLabel(t.market)}
                              </span>
                            </td>
                            <td className="py-2.5 px-3 font-sans whitespace-nowrap">
                              <span
                                className={`inline-block px-2 py-0.5 rounded border text-[11px] font-semibold ${getSignalBadgeClass(
                                  t.signal_type
                                )}`}
                              >
                                {t.signal_label}
                              </span>
                            </td>
                            <td className="py-2.5 px-3 whitespace-nowrap text-slate-300">
                              <div>{t.period}</div>
                              <div className="text-[10px] text-red-400">
                                前6日 {formatSignedPct(t.pre_6d_return_pct, 1)}
                              </div>
                            </td>
                            <td className="py-2.5 px-3 text-right whitespace-nowrap">
                              <div className="text-slate-200">{t.entry_date}</div>
                              <div className="text-[11px] text-slate-400">
                                {formatPrice(t.entry_price)} 元
                              </div>
                            </td>
                            <td className="py-2.5 px-3 text-right whitespace-nowrap">
                              {t.exit_date && t.exit_price != null ? (
                                <>
                                  <div className="text-slate-200">{t.exit_date}</div>
                                  <div className="text-[11px] text-slate-400">
                                    {formatPrice(t.exit_price)} 元
                                  </div>
                                </>
                              ) : (
                                <span className="text-slate-500 font-sans">尚未出關</span>
                              )}
                            </td>
                            <td
                              className={`py-2.5 px-3 text-right font-bold whitespace-nowrap ${
                                t.return_pct != null
                                  ? getTwColorClass(t.return_pct)
                                  : "text-slate-500"
                              }`}
                            >
                              {t.return_pct != null
                                ? formatSignedPct(t.return_pct, 2)
                                : "—"}
                            </td>
                            <td className="py-2.5 px-4 text-center font-sans whitespace-nowrap">
                              {t.status === "win" ? (
                                <span className="inline-block px-2 py-0.5 rounded bg-red-500/20 text-red-300 border border-red-500/40 text-[11px] font-semibold">
                                  成功
                                </span>
                              ) : t.status === "loss" ? (
                                <span className="inline-block px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[11px] font-semibold">
                                  失敗
                                </span>
                              ) : (
                                <span className="inline-block px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[11px] font-semibold">
                                  進行中
                                </span>
                              )}
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </section>
            </>
          ) : null}
        </div>
      ) : (
        <>
      {error && (
        <div className="px-4 py-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
          ⚠️ 處置前後統計載入失敗：{error}
        </div>
      )}
      {/* Filter Pills */}
      <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          {/* Offense Type Pills */}
          <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
            {(
              [
                { value: "ALL", label: "全樣本" },
                { value: "初犯", label: "初犯" },
                { value: "累犯", label: "累犯" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.value}
                onClick={() => setOffenseType(opt.value)}
                className={`px-3 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                  offenseType === opt.value
                    ? "bg-amber-500/20 text-amber-400"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Total Days Pills */}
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
                className={`px-3 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                  totalDaysFilter === opt.value
                    ? "bg-amber-500/20 text-amber-400"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Market Pills */}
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
                className={`px-3 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                  market === opt.value
                    ? "bg-amber-500/20 text-amber-400"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <select
            value={periodMode}
            onChange={(e) => setPeriodMode(e.target.value)}
            className="bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-amber-500/50"
          >
            <option value="30">近 30 日樣本</option>
            <option value="60">近 60 日樣本</option>
            <option value="90">近 90 日樣本</option>
            <option value="180">近 180 日樣本</option>
            <option value="since:2026-08-10">新制以來 (2026/08/10 起)</option>
            <option value="365">近 365 日樣本</option>
            <option value="3650">全部歷史樣本</option>
          </select>
          <div className="text-xs text-slate-400">
            有效樣本數：
            <span className="font-mono font-bold text-amber-400">
              {stats?.sample_count ?? 0}
            </span>{" "}
            筆
            {stats?.date_from && stats?.date_to && (
              <span className="ml-2 text-[11px] font-mono text-slate-500">
                {stats.date_from.replace(/-/g, "/")} ～ {stats.date_to.replace(/-/g, "/")}
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Charts Grid */}
      {(loading && !stats) || isInitializing ? (
        <InitializingCard message={syncMessage} />
      ) : stats ? (
        <>
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            {/* Chart 1: 平均漲跌幅 (%) */}
            <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
              <div className="mb-4">
                <h3 className="text-sm font-bold text-slate-100">
                  處置前後各階段平均漲跌幅 (%)
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  紅柱代表正報酬、綠柱代表負報酬（處前2日 → 處置第1~7天 → 出關第1~2天）
                </p>
              </div>
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={stats.timeline_stats}
                    margin={{ top: 10, right: 16, left: -10, bottom: 5 }}
                  >
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="#1F2737"
                      vertical={false}
                    />
                    <XAxis
                      dataKey="label"
                      interval={0}
                      tick={{ fill: "#94A3B8", fontSize: 10 }}
                      axisLine={{ stroke: "#1F2737" }}
                      tickLine={false}
                    />
                    <YAxis
                      tick={{ fill: "#94A3B8", fontSize: 11 }}
                      axisLine={{ stroke: "#1F2737" }}
                      tickLine={false}
                      tickFormatter={(v) => `${v}%`}
                    />
                    <Tooltip
                      content={({ active, payload }) => {
                        if (!active || !payload || payload.length === 0) return null;
                        const row = payload[0]?.payload as TimelineStatItem | undefined;
                        if (!row) return null;
                        return (
                          <div className="rounded-lg border border-[#263145] bg-[#0B0E14] px-3 py-2 text-xs text-slate-200 shadow-lg">
                            <div className="font-bold text-slate-100 mb-1">{row.label}</div>
                            <div className="font-mono">
                              平均漲跌幅：
                              <span className={row.avg_return_pct >= 0 ? "text-red-400" : "text-emerald-400"}>
                                {row.avg_return_pct > 0 ? "+" : ""}
                                {row.avg_return_pct.toFixed(2)}%
                              </span>
                            </div>
                            <div className="text-[11px] text-slate-400 font-mono mt-1">
                              實際樣本：{row.sample_size} 筆
                            </div>
                          </div>
                        );
                      }}
                    />
                    <ReferenceLine y={0} stroke="#475569" />
                    <Bar dataKey="avg_return_pct" radius={[4, 4, 0, 0]}>
                      {stats.timeline_stats.map((entry) => (
                        <Cell
                          key={entry.key}
                          fill={
                            entry.avg_return_pct >= 0 ? "#EF4444" : "#10B981"
                          }
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            {/* Chart 2: 紅黑K機率 (%) Stacked BarChart */}
            <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
              <div className="mb-4">
                <h3 className="text-sm font-bold text-slate-100">
                  各階段紅 K / 黑 K 機率分布 (%)
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  觀察處置第1天與出關後第1天之開高走低 / 紅黑K勝率變化
                </p>
              </div>
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={stats.timeline_stats}
                    margin={{ top: 10, right: 16, left: -10, bottom: 5 }}
                  >
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="#1F2737"
                      vertical={false}
                    />
                    <XAxis
                      dataKey="label"
                      interval={0}
                      tick={{ fill: "#94A3B8", fontSize: 10 }}
                      axisLine={{ stroke: "#1F2737" }}
                      tickLine={false}
                    />
                    <YAxis
                      domain={[0, 100]}
                      tick={{ fill: "#94A3B8", fontSize: 11 }}
                      axisLine={{ stroke: "#1F2737" }}
                      tickLine={false}
                      tickFormatter={(v) => `${v}%`}
                    />
                    <Tooltip
                      content={({ active, payload }) => {
                        if (!active || !payload || payload.length === 0) return null;
                        const row = payload[0]?.payload as TimelineStatItem | undefined;
                        if (!row) return null;
                        return (
                          <div className="rounded-lg border border-[#263145] bg-[#0B0E14] px-3 py-2 text-xs text-slate-200 shadow-lg">
                            <div className="font-bold text-slate-100 mb-1">{row.label}</div>
                            <div className="font-mono text-red-400">
                              紅 K 機率：{row.red_k_prob_pct.toFixed(1)}%
                            </div>
                            <div className="font-mono text-emerald-400">
                              黑 K 機率：{row.black_k_prob_pct.toFixed(1)}%
                            </div>
                            <div className="text-[11px] text-slate-400 font-mono mt-1">
                              實際樣本：{row.sample_size} 筆
                            </div>
                          </div>
                        );
                      }}
                    />
                    <Legend
                      wrapperStyle={{ fontSize: "12px", paddingTop: "8px" }}
                    />
                    <Bar
                      dataKey="red_k_prob_pct"
                      name="紅 K 機率 (%)"
                      stackId="k"
                      fill="#EF4444"
                    />
                    <Bar
                      dataKey="black_k_prob_pct"
                      name="黑 K 機率 (%)"
                      stackId="k"
                      fill="#10B981"
                      radius={[4, 4, 0, 0]}
                    />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>

          {/* 個案明細表 */}
          <section className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
            <div className="px-4 py-3 border-b border-[#1F2737] bg-[#161B26] flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <h3 className="text-xs font-bold text-slate-100">
                  歷史處置個案明細表
                </h3>
                <span className="text-[11px] font-mono text-slate-400">
                  {filteredCases.length !== stats.recent_cases.length
                    ? `顯示 ${filteredCases.length} / ${stats.recent_cases.length} 筆`
                    : `共 ${stats.recent_cases.length} 筆樣本`}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setOnlyReleased((prev) => !prev)}
                  title="僅篩選下方明細表（不影響上方統計圖表）"
                  className={`px-2.5 py-1 rounded-lg text-[11px] font-medium border transition-colors cursor-pointer ${
                    onlyReleased
                      ? "bg-amber-500/20 text-amber-300 border-amber-500/50"
                      : "bg-[#0B0E14] text-slate-400 border-[#1F2737] hover:text-slate-200"
                  }`}
                >
                  僅看已出關
                </button>
                <input
                  type="text"
                  value={caseSearch}
                  onChange={(e) => setCaseSearch(e.target.value)}
                  placeholder="搜尋代碼或名稱..."
                  className="w-36 sm:w-44 bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2.5 py-1 text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none focus:border-amber-500/50"
                />
                <select
                  value={casePageSize}
                  onChange={(e) => setCasePageSize(Number(e.target.value))}
                  className="bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2 py-1 text-[11px] text-slate-300 focus:outline-none focus:border-amber-500/50"
                >
                  <option value={30}>每頁 30 筆</option>
                  <option value={50}>每頁 50 筆</option>
                  <option value={100}>每頁 100 筆</option>
                  <option value={0}>全部</option>
                </select>
                {casePageSize > 0 && filteredCases.length > 0 && (
                  <div className="flex items-center gap-1 text-[11px] font-mono text-slate-400">
                    <button
                      type="button"
                      disabled={safeCasePage <= 1}
                      onClick={() => setCasePage((p) => Math.max(1, p - 1))}
                      className="px-2 py-1 rounded border border-[#1F2737] bg-[#0B0E14] text-slate-300 disabled:opacity-40 hover:bg-[#1A2130] cursor-pointer disabled:cursor-not-allowed"
                    >
                      上一頁
                    </button>
                    <span className="px-1.5">
                      {safeCasePage} / {totalCasePages}
                    </span>
                    <button
                      type="button"
                      disabled={safeCasePage >= totalCasePages}
                      onClick={() => setCasePage((p) => Math.min(totalCasePages, p + 1))}
                      className="px-2 py-1 rounded border border-[#1F2737] bg-[#0B0E14] text-slate-300 disabled:opacity-40 hover:bg-[#1A2130] cursor-pointer disabled:cursor-not-allowed"
                    >
                      下一頁
                    </button>
                  </div>
                )}
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-[#1F2737] bg-[#141923] text-[11px] text-slate-400 uppercase">
                    <th className="py-3 px-4 sticky left-0 z-10 bg-[#141923] whitespace-nowrap">股票名稱 / 代碼</th>
                    <th className="py-3 px-3">分盤 / 犯次</th>
                    <th className="py-3 px-3">處置期間</th>
                    <th className="py-3 px-2.5 text-right">處前2日</th>
                    <th className="py-3 px-2.5 text-right">處前1日</th>
                    <th className="py-3 px-2.5 text-right">處置第1天</th>
                    <th className="py-3 px-2.5 text-right">處置第2天</th>
                    <th className="py-3 px-2.5 text-right">處置第3天</th>
                    <th className="py-3 px-2.5 text-right">處置第4天</th>
                    <th className="py-3 px-2.5 text-right">處置第5天</th>
                    <th className="py-3 px-2.5 text-right">處置第6天</th>
                    <th className="py-3 px-2.5 text-right">處置第7天</th>
                    <th className="py-3 px-2.5 text-right">出關第1天</th>
                    <th className="py-3 px-4 text-right">出關第2天</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1F2737] text-xs font-mono tabular-nums">
                  {pagedCases.length === 0 ? (
                    <tr>
                      <td
                        colSpan={14}
                        className="py-10 text-center font-sans text-slate-500"
                      >
                        查無符合篩選條件的歷史個案
                      </td>
                    </tr>
                  ) : (
                    pagedCases.map((c, idx) => (
                      <tr
                        key={`${c.stock_id}-${c.period}-${idx}`}
                        onDoubleClick={() => onSelectStock?.(c.stock_id)}
                        className="hover:bg-[#181D29]"
                      >
                        <td className="py-2.5 px-4 font-sans whitespace-nowrap sticky left-0 z-10 bg-[#12161F]">
                          <button
                            type="button"
                            onClick={() => onSelectStock?.(c.stock_id)}
                            className="inline-flex items-center gap-1.5 text-left group cursor-pointer mr-1.5"
                          >
                            <span className="font-bold text-slate-100 group-hover:text-amber-300 transition-colors">
                              {c.stock_name}
                            </span>
                            <span className="font-mono text-slate-400 group-hover:text-amber-300 transition-colors">
                              {c.stock_id}
                            </span>
                          </button>
                          <span className="text-[10px] px-1 py-0.5 rounded bg-slate-800 text-slate-400">
                            {formatMarketLabel(c.market)}
                          </span>
                        </td>
                        <td className="py-2.5 px-3 font-sans whitespace-nowrap">
                          <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-400 border border-amber-500/30 font-mono text-[11px] mr-1">
                            {c.matching_interval_min}分盤
                          </span>
                          <span className="text-slate-300">{c.offense_type}</span>
                        </td>
                        <td className="py-2.5 px-3 text-slate-300 whitespace-nowrap">{c.period}</td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.pre_2d_pct)}`}>
                          {formatSignedPct(c.pre_2d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.pre_1d_pct)}`}>
                          {formatSignedPct(c.pre_1d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.disp_1d_pct)}`}>
                          {formatSignedPct(c.disp_1d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.disp_2d_pct)}`}>
                          {formatSignedPct(c.disp_2d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.disp_3d_pct)}`}>
                          {formatSignedPct(c.disp_3d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.disp_4d_pct)}`}>
                          {formatSignedPct(c.disp_4d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.disp_5d_pct)}`}>
                          {formatSignedPct(c.disp_5d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.disp_6d_pct)}`}>
                          {formatSignedPct(c.disp_6d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.disp_7d_pct)}`}>
                          {formatSignedPct(c.disp_7d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-2.5 text-right ${getTwColorClass(c.post_1d_pct)}`}>
                          {formatSignedPct(c.post_1d_pct, 1)}
                        </td>
                        <td className={`py-2.5 px-4 text-right ${getTwColorClass(c.post_2d_pct)}`}>
                          {formatSignedPct(c.post_2d_pct, 1)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </>
      ) : null}
        </>
      )}
    </div>
  );
}
