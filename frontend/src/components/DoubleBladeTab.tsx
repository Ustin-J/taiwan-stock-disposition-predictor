"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Calculator,
  RefreshCw,
  Search,
  Swords,
  TrendingUp,
} from "lucide-react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { InitializingCard } from "@/components/InitializingCard";
import { getDoubleBladeDetail, getDoubleBladePairs } from "@/lib/api";
import type { DataSourceMode } from "@/lib/api";
import {
  formatFixed,
  formatMarketLabel,
  formatPrice,
  formatSignedPct,
  getTwColorClass,
} from "@/lib/format";
import type {
  DoubleBladeDetailResponse,
  DoubleBladePairItem,
  DoubleBladeSeriesPoint,
  DoubleBladeStockInfo,
} from "@/types/api";

interface DoubleBladeTabProps {
  onDataSourceChange: (source: DataSourceMode) => void;
  onStrictCountChange?: (count: number) => void;
  onSelectStock?: (stockId: string) => void;
}

const CONTRACT_SHARES = 2000; // 1 口股期 = 2,000 股（2 張）

function formatTwd(val: number): string {
  if (!Number.isFinite(val)) return "-";
  return Math.round(val).toLocaleString("en-US");
}

function FuturesBadge({
  hasFutures,
  futureName,
}: {
  hasFutures: boolean;
  futureName?: string | null;
}) {
  if (!hasFutures) return null;
  return (
    <span
      title={futureName ? `股票期貨：${futureName}` : "有股票期貨"}
      className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold bg-purple-500/15 text-purple-300 border border-purple-500/40"
    >
      期
    </span>
  );
}

function DispositionStatusTag({
  stock,
  side,
}: {
  stock: DoubleBladeStockInfo;
  side: "long" | "short";
}) {
  if (side === "long") {
    if (stock.remaining_days !== undefined && stock.remaining_days !== null) {
      return (
        <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/35">
          剩 {stock.remaining_days} 日出關
        </span>
      );
    }
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] bg-slate-800 text-slate-300 border border-slate-700">
        {stock.disposition_status || "非處置"}
      </span>
    );
  }

  if (
    stock.days_to_disposition !== undefined &&
    stock.days_to_disposition !== null
  ) {
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-red-500/15 text-red-300 border border-red-500/35">
        最快 {stock.days_to_disposition} 日被關
      </span>
    );
  }
  return (
    <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] bg-slate-800 text-slate-300 border border-slate-700">
      {stock.disposition_status || "正常"}
    </span>
  );
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: DoubleBladeSeriesPoint }>;
}

function RatioChartTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0].payload;
  const isNegDev = pt.deviation_pct < 0;
  return (
    <div className="rounded-lg bg-[#0B0E14]/95 border border-[#263145] px-3 py-2 shadow-xl text-xs">
      <div className="font-mono text-slate-400 mb-1">{pt.date}</div>
      <div className="flex items-center justify-between gap-4">
        <span className="text-slate-300">股價比值</span>
        <span className="font-mono font-semibold text-amber-300">
          {formatFixed(pt.ratio, 4)}
        </span>
      </div>
      <div className="flex items-center justify-between gap-4 mt-0.5">
        <span className="text-slate-300">偏差率</span>
        <span
          className={`font-mono font-semibold ${
            isNegDev ? "text-emerald-400" : "text-red-400"
          }`}
        >
          {formatSignedPct(pt.deviation_pct, 2)}
        </span>
      </div>
      {(pt.long_in_disposition || pt.short_in_disposition) && (
        <div className="mt-1.5 pt-1.5 border-t border-[#1F2737] flex flex-wrap gap-1.5">
          {pt.long_in_disposition && (
            <span className="px-1.5 py-0.5 rounded bg-red-500/20 text-red-300 border border-red-500/40 text-[10px] font-semibold">
              多方處置中
            </span>
          )}
          {pt.short_in_disposition && (
            <span className="px-1.5 py-0.5 rounded bg-purple-500/20 text-purple-300 border border-purple-500/40 text-[10px] font-semibold">
              空方處置中
            </span>
          )}
        </div>
      )}
    </div>
  );
}

export function DoubleBladeTab({
  onDataSourceChange,
  onStrictCountChange,
  onSelectStock,
}: DoubleBladeTabProps) {
  const [strictOnly, setStrictOnly] = useState<boolean>(true);
  const [pairs, setPairs] = useState<DoubleBladePairItem[]>([]);
  const [strictCount, setStrictCount] = useState<number>(0);
  const [totalCount, setTotalCount] = useState<number>(0);
  const [dataDate, setDataDate] = useState<string>("");
  const [loadingPairs, setLoadingPairs] = useState<boolean>(true);
  const [isInitializing, setIsInitializing] = useState<boolean>(false);
  const [syncMessage, setSyncMessage] = useState<string>("");
  const [pairsError, setPairsError] = useState<string | null>(null);

  const [manualLongId, setManualLongId] = useState<string>("");
  const [manualShortId, setManualShortId] = useState<string>("");
  const [selectedPairKey, setSelectedPairKey] = useState<string>("");

  const [detail, setDetail] = useState<DoubleBladeDetailResponse | null>(null);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // Equal-value stock futures calculator state
  const [calcMode, setCalcMode] = useState<"long_lots" | "target_amount">(
    "long_lots"
  );
  const [longLotsInput, setLongLotsInput] = useState<string>("1");
  const [targetAmountInput, setTargetAmountInput] = useState<string>("500000");

  const fetchPairs = useCallback(
    async (silent = false) => {
      if (!silent) setLoadingPairs(true);
      try {
        const res = await getDoubleBladePairs(strictOnly);
        setPairs(res.data.pairs || []);
        setStrictCount(res.data.strict_count ?? 0);
        setTotalCount(res.data.total_count ?? 0);
        setDataDate(res.data.data_date || "");
        setIsInitializing(Boolean(res.data.is_initializing));
        setSyncMessage(res.data.sync_message || "");
        onStrictCountChange?.(res.data.strict_count ?? 0);
        onDataSourceChange(res.source);
        setPairsError(null);
      } catch (err) {
        onDataSourceChange("error");
        setPairsError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoadingPairs(false);
      }
    },
    [strictOnly, onDataSourceChange, onStrictCountChange]
  );

  useEffect(() => {
    fetchPairs();
  }, [fetchPairs]);

  useEffect(() => {
    if (!isInitializing) return;
    const timer = setInterval(() => {
      fetchPairs(true);
    }, 3000);
    return () => clearInterval(timer);
  }, [isInitializing, fetchPairs]);

  const loadDetail = useCallback(
    async (longId: string, shortId: string) => {
      const cleanLong = longId.trim();
      const cleanShort = shortId.trim();
      if (!cleanLong || !cleanShort) {
        setDetailError("請輸入多方代號與空方代號");
        return;
      }
      setSelectedPairKey(`${cleanLong}/${cleanShort}`);
      setLoadingDetail(true);
      setDetailError(null);
      try {
        const res = await getDoubleBladeDetail(cleanLong, cleanShort);
        setDetail(res.data);
        onDataSourceChange(res.source);
      } catch (err) {
        setDetailError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoadingDetail(false);
      }
    },
    [onDataSourceChange]
  );

  const handleSelectPair = (pair: DoubleBladePairItem) => {
    const lId = pair.long_id;
    const sId = pair.short_id;
    setManualLongId(lId);
    setManualShortId(sId);
    loadDetail(lId, sId);
  };

  const handleQuickExample = (lId: string, sId: string) => {
    setManualLongId(lId);
    setManualShortId(sId);
    loadDetail(lId, sId);
  };

  // Chart derived data & disposition bands
  const chartModel = useMemo(() => {
    if (!detail || !detail.series || detail.series.length === 0) {
      return null;
    }
    const sortedSeries = [...detail.series]
      .sort((a, b) => a.date.localeCompare(b.date))
      .slice(-60)
      .map((pt) => ({
        ...pt,
        long_band: pt.long_in_disposition ? [5.2, 9.5] : null,
        short_band: pt.short_in_disposition ? [0.5, 4.8] : null,
      }));
    const ratios = sortedSeries.map((s) => s.ratio);
    const minVal = Math.min(...ratios, detail.avg_ratio);
    const maxVal = Math.max(...ratios, detail.avg_ratio);
    const span = Math.max(maxVal - minVal, 0.005);

    // 底部保留 16% 空間給多方／空方處置期獨立色帶，避免與折線重疊
    const yBottom = minVal - span * 0.18;
    const yMax = maxVal + span * 0.08;

    return {
      series: sortedSeries,
      yDomain: [yBottom, yMax] as [number, number],
    };
  }, [detail]);

  // Recent 20 trading days (newest to oldest)
  const recent20Rows = useMemo(() => {
    if (!detail) return [];
    if (detail.recent_table && detail.recent_table.length > 0) {
      return detail.recent_table.slice(0, 20);
    }
    if (!detail.series) return [];
    return [...detail.series]
      .sort((a, b) => b.date.localeCompare(a.date))
      .slice(0, 20);
  }, [detail]);

  // Equal-value stock futures calculator
  const calcResult = useMemo(() => {
    if (!detail) return null;
    const longPrice = detail.long_stock.current_price;
    const shortPrice = detail.short_stock.current_price;
    if (!longPrice || !shortPrice || longPrice <= 0 || shortPrice <= 0) {
      return null;
    }
    const longContractUnit = longPrice * CONTRACT_SHARES;
    const shortContractUnit = shortPrice * CONTRACT_SHARES;

    let longLots = 1;
    let shortLots = 1;

    if (calcMode === "long_lots") {
      const parsed = Math.max(1, Math.round(Number(longLotsInput) || 1));
      longLots = parsed;
      const longVal = longLots * longContractUnit;
      shortLots = Math.max(1, Math.round(longVal / shortContractUnit));
    } else {
      const target = Math.max(1000, Number(targetAmountInput) || 500000);
      longLots = Math.max(1, Math.round(target / longContractUnit));
      shortLots = Math.max(1, Math.round(target / shortContractUnit));
    }

    const longValue = longLots * longContractUnit;
    const shortValue = shortLots * shortContractUnit;
    const diffValue = longValue - shortValue;
    const diffPct =
      longValue > 0 ? (Math.abs(diffValue) / longValue) * 100 : 0;

    return {
      longLots,
      shortLots,
      longValue,
      shortValue,
      diffValue,
      diffPct,
    };
  }, [detail, calcMode, longLotsInput, targetAmountInput]);

  return (
    <div className="space-y-5">
      {/* 口訣提醒條 */}
      <div className="rounded-xl bg-gradient-to-r from-amber-500/10 via-[#12161F] to-purple-500/10 border border-amber-500/30 px-4 py-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5 text-xs sm:text-sm text-amber-200 font-medium">
          <Swords className="w-4 h-4 text-amber-400 shrink-0" />
          <span>
            處置中找多方（快出關／拉回月線）× 快進處置找空方（最快1~2日且有股期）｜配不到不硬配
          </span>
        </div>
        {dataDate && (
          <span className="text-[11px] font-mono text-slate-400">
            資料基準日：{dataDate}
          </span>
        )}
      </div>

      {pairsError && (
        <div className="px-4 py-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
          ⚠️ 雙刀配對資料載入失敗：{pairsError}
        </div>
      )}

      {/* 篩選切換列 */}
      <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
            <button
              onClick={() => setStrictOnly(true)}
              className={`px-3 py-1.5 rounded text-xs font-medium transition-colors cursor-pointer ${
                strictOnly
                  ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                  : "text-slate-400 hover:text-slate-200 border border-transparent"
              }`}
            >
              僅看嚴格推薦（相似度≥90%＋負偏差＋空方有股期）
              <span className="ml-1.5 font-mono text-[11px] opacity-80">
                ({strictCount})
              </span>
            </button>
            <button
              onClick={() => setStrictOnly(false)}
              className={`px-3 py-1.5 rounded text-xs font-medium transition-colors cursor-pointer ${
                !strictOnly
                  ? "bg-amber-500/20 text-amber-400 border border-amber-500/40"
                  : "text-slate-400 hover:text-slate-200 border border-transparent"
              }`}
            >
              顯示全部同族群配對
              <span className="ml-1.5 font-mono text-[11px] opacity-80">
                ({totalCount})
              </span>
            </button>
          </div>
        </div>

        <button
          onClick={() => fetchPairs()}
          disabled={loadingPairs}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#0B0E14] hover:bg-[#181D29] text-slate-300 border border-[#1F2737] text-xs font-medium transition-colors cursor-pointer disabled:opacity-50"
        >
          <RefreshCw
            className={`w-3.5 h-3.5 ${loadingPairs ? "animate-spin" : ""}`}
          />
          <span>重新整理</span>
        </button>
      </div>

      {/* 推薦配對列表 */}
      {isInitializing ? (
        <InitializingCard message={syncMessage || "正在初始化產業對照與雙刀配對資料..."} />
      ) : loadingPairs ? (
        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-8 text-center text-xs font-mono text-slate-400">
          掃描同族群雙刀配對中...
        </div>
      ) : pairs.length === 0 ? (
        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-8 text-center space-y-2">
          <div className="text-sm font-semibold text-slate-200">
            今日無符合條件之雙刀組合（配不到不硬配）
          </div>
          <p className="text-xs text-slate-400">
            可切換「顯示全部同族群配對」放寬條件，或使用下方「手動自選雙刀比對」直接輸入任意兩檔股票進行走勢與股期口數分析。
          </p>
        </div>
      ) : (
        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-[#1F2737] bg-[#0F131C] text-[11px] font-medium text-slate-400 uppercase tracking-wider">
                  <th className="py-2.5 px-3">多方（處置中）</th>
                  <th className="py-2.5 px-3">空方（快進處置）</th>
                  <th className="py-2.5 px-3">產業族群</th>
                  <th className="py-2.5 px-3 text-right">相似度</th>
                  <th className="py-2.5 px-3 text-right">平均比值</th>
                  <th className="py-2.5 px-3 text-right">當前比值</th>
                  <th className="py-2.5 px-3 text-right">偏差率</th>
                  <th className="py-2.5 px-3 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1F2737] text-xs">
                {pairs.map((pair) => {
                  const key = `${pair.long_id}/${pair.short_id}`;
                  const isSelected = selectedPairKey === key;
                  const isNegDeviation = pair.deviation_pct < 0;
                  const isExtremeDrop = pair.is_extreme_warning || pair.deviation_pct <= -40;

                  return (
                    <tr
                      key={key}
                      onClick={() => handleSelectPair(pair)}
                      className={`transition-colors cursor-pointer ${
                        isSelected
                          ? "bg-amber-500/10 hover:bg-amber-500/15"
                          : "hover:bg-[#171D2B]"
                      }`}
                    >
                      {/* 多方 */}
                      <td
                        className="py-3 px-3"
                        onDoubleClick={(e) => {
                          e.stopPropagation();
                          onSelectStock?.(pair.long_id);
                        }}
                      >
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onSelectStock?.(pair.long_id);
                            }}
                            className="inline-flex items-center gap-1.5 text-left group cursor-pointer"
                          >
                            <span className="font-mono font-bold text-slate-100 group-hover:text-amber-300 transition-colors">
                              {pair.long_id}
                            </span>
                            <span className="text-slate-200 font-medium group-hover:text-amber-300 transition-colors">
                              {pair.long_name}
                            </span>
                          </button>
                          <FuturesBadge hasFutures={pair.long_has_futures} />
                        </div>
                        <div className="mt-1 flex items-center gap-2 flex-wrap">
                          <span className="font-mono text-slate-200">
                            {formatPrice(pair.long_price)}
                          </span>
                          <span
                            className={`font-mono text-[11px] ${getTwColorClass(
                              pair.long_change_pct
                            )}`}
                          >
                            {formatSignedPct(pair.long_change_pct)}
                          </span>
                          <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/35">
                            剩 {pair.long_remaining_days} 日出關
                          </span>
                        </div>
                      </td>

                      {/* 空方 */}
                      <td
                        className="py-3 px-3"
                        onDoubleClick={(e) => {
                          e.stopPropagation();
                          onSelectStock?.(pair.short_id);
                        }}
                      >
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onSelectStock?.(pair.short_id);
                            }}
                            className="inline-flex items-center gap-1.5 text-left group cursor-pointer"
                          >
                            <span className="font-mono font-bold text-slate-100 group-hover:text-amber-300 transition-colors">
                              {pair.short_id}
                            </span>
                            <span className="text-slate-200 font-medium group-hover:text-amber-300 transition-colors">
                              {pair.short_name}
                            </span>
                          </button>
                          <FuturesBadge hasFutures={pair.short_has_futures} />
                        </div>
                        <div className="mt-1 flex items-center gap-2 flex-wrap">
                          <span className="font-mono text-slate-200">
                            {formatPrice(pair.short_price)}
                          </span>
                          <span
                            className={`font-mono text-[11px] ${getTwColorClass(
                              pair.short_change_pct
                            )}`}
                          >
                            {formatSignedPct(pair.short_change_pct)}
                          </span>
                          <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-red-500/15 text-red-300 border border-red-500/35">
                            最快 {pair.short_days_to_disposition} 日被關
                          </span>
                        </div>
                      </td>

                      {/* 產業族群 */}
                      <td className="py-3 px-3 text-slate-300">
                        <span className="px-2 py-0.5 rounded bg-[#0B0E14] border border-[#1F2737] text-[11px]">
                          {pair.industry || "-"}
                        </span>
                      </td>

                      {/* 相似度 */}
                      <td className="py-3 px-3 text-right font-mono">
                        <span
                          className={
                            pair.similarity_pct >= 90
                              ? "text-amber-300 font-semibold"
                              : "text-slate-300"
                          }
                        >
                          {formatFixed(pair.similarity_pct, 1, "%")}
                        </span>
                      </td>

                      {/* 平均比值 */}
                      <td className="py-3 px-3 text-right font-mono text-slate-300">
                        {formatFixed(pair.avg_ratio, 4)}
                      </td>

                      {/* 當前比值 */}
                      <td className="py-3 px-3 text-right font-mono text-slate-100 font-semibold">
                        {formatFixed(pair.current_ratio, 4)}
                      </td>

                      {/* 偏差率 */}
                      <td className="py-3 px-3 text-right font-mono">
                        <div className="inline-flex flex-col items-end gap-1">
                          <span
                            className={`font-semibold ${
                              isNegDeviation
                                ? "text-emerald-400"
                                : "text-red-400"
                            }`}
                          >
                            {formatSignedPct(pair.deviation_pct, 2)}
                          </span>
                          {isExtremeDrop && (
                            <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-sans font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/40">
                              <AlertTriangle className="w-3 h-3" />
                              怕一去不回頭
                            </span>
                          )}
                        </div>
                      </td>

                      {/* 操作 */}
                      <td className="py-3 px-3 text-right">
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            handleSelectPair(pair);
                          }}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 border border-amber-500/30 text-[11px] font-medium cursor-pointer"
                        >
                          <span>詳情</span>
                          <ArrowRight className="w-3 h-3" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 手動自選雙刀比對列 */}
      <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
              <Search className="w-3.5 h-3.5 text-amber-400" />
              手動自選雙刀比對
            </span>
            <input
              type="text"
              value={manualLongId}
              onChange={(e) => setManualLongId(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") loadDetail(manualLongId, manualShortId);
              }}
              placeholder="多方代號（主股，如 2455）"
              className="w-44 px-3 py-1.5 rounded-lg bg-[#0B0E14] border border-[#1F2737] focus:border-amber-500/50 focus:outline-none text-xs font-mono text-slate-100 placeholder:text-slate-500"
            />
            <span className="text-slate-500 font-mono text-xs">/</span>
            <input
              type="text"
              value={manualShortId}
              onChange={(e) => setManualShortId(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") loadDetail(manualLongId, manualShortId);
              }}
              placeholder="空方代號（副股，如 3105）"
              className="w-44 px-3 py-1.5 rounded-lg bg-[#0B0E14] border border-[#1F2737] focus:border-amber-500/50 focus:outline-none text-xs font-mono text-slate-100 placeholder:text-slate-500"
            />
            <button
              onClick={() => loadDetail(manualLongId, manualShortId)}
              disabled={loadingDetail}
              className="px-4 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold text-xs transition-colors cursor-pointer disabled:opacity-50"
            >
              {loadingDetail ? "分析中..." : "開始分析"}
            </button>
          </div>

          <div className="flex items-center gap-2 text-[11px] text-slate-400">
            <span>範例快速填入：</span>
            <button
              onClick={() => handleQuickExample("2455", "3105")}
              className="px-2 py-1 rounded bg-[#0B0E14] hover:bg-[#181D29] border border-[#1F2737] font-mono text-amber-300 cursor-pointer"
            >
              2455 / 3105
            </button>
            <button
              onClick={() => handleQuickExample("3532", "5483")}
              className="px-2 py-1 rounded bg-[#0B0E14] hover:bg-[#181D29] border border-[#1F2737] font-mono text-amber-300 cursor-pointer"
            >
              3532 / 5483
            </button>
          </div>
        </div>

        {detailError && (
          <div className="mt-3 px-3 py-2 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
            ⚠️ {detailError}
          </div>
        )}
      </div>

      {/* 雙刀詳情面板 */}
      {loadingDetail && (
        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-10 text-center text-xs font-mono text-slate-400">
          載入雙刀比值走勢與處置區間中（若為冷門自選股可能需擷取歷史資料）...
        </div>
      )}

      {!loadingDetail && detail && (
        <div className="space-y-5">
          {/* 多空雙方處置狀態對照卡 + 核心指標卡 */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            {/* 多方卡 */}
            <div
              onDoubleClick={() => onSelectStock?.(detail.long_stock.stock_id)}
              className="lg:col-span-4 rounded-xl bg-[#12161F] border border-[#1F2737] p-4 space-y-2.5"
            >
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold px-2 py-0.5 rounded bg-red-500/15 text-red-300 border border-red-500/30">
                  多方（主股）
                </span>
                <span className="text-[11px] text-slate-400">
                  {formatMarketLabel(detail.long_stock.market)} ·{" "}
                  {detail.long_stock.industry || "-"}
                </span>
              </div>
              <div className="flex items-baseline justify-between gap-2">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectStock?.(detail.long_stock.stock_id)}
                    className="inline-flex items-center gap-2 text-left group cursor-pointer"
                  >
                    <span className="text-lg font-bold font-mono text-slate-100 group-hover:text-amber-300 transition-colors">
                      {detail.long_stock.stock_id}
                    </span>
                    <span className="text-base font-semibold text-slate-200 group-hover:text-amber-300 transition-colors">
                      {detail.long_stock.stock_name}
                    </span>
                  </button>
                  <FuturesBadge
                    hasFutures={detail.long_stock.has_futures}
                    futureName={detail.long_stock.future_name}
                  />
                </div>
                <div className="text-right font-mono">
                  <div className="text-base font-bold text-slate-100">
                    {formatPrice(detail.long_stock.current_price)}
                  </div>
                  <div
                    className={`text-xs ${getTwColorClass(
                      detail.long_stock.change_pct
                    )}`}
                  >
                    {formatSignedPct(detail.long_stock.change_pct)}
                  </div>
                </div>
              </div>
              <div className="pt-1 flex items-center justify-between border-t border-[#1F2737]">
                <span className="text-[11px] text-slate-400">處置狀態</span>
                <DispositionStatusTag stock={detail.long_stock} side="long" />
              </div>
            </div>

            {/* 空方卡 */}
            <div
              onDoubleClick={() => onSelectStock?.(detail.short_stock.stock_id)}
              className="lg:col-span-4 rounded-xl bg-[#12161F] border border-[#1F2737] p-4 space-y-2.5"
            >
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                  空方（副股）
                </span>
                <span className="text-[11px] text-slate-400">
                  {formatMarketLabel(detail.short_stock.market)} ·{" "}
                  {detail.short_stock.industry || "-"}
                </span>
              </div>
              <div className="flex items-baseline justify-between gap-2">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectStock?.(detail.short_stock.stock_id)}
                    className="inline-flex items-center gap-2 text-left group cursor-pointer"
                  >
                    <span className="text-lg font-bold font-mono text-slate-100 group-hover:text-amber-300 transition-colors">
                      {detail.short_stock.stock_id}
                    </span>
                    <span className="text-base font-semibold text-slate-200 group-hover:text-amber-300 transition-colors">
                      {detail.short_stock.stock_name}
                    </span>
                  </button>
                  <FuturesBadge
                    hasFutures={detail.short_stock.has_futures}
                    futureName={detail.short_stock.future_name}
                  />
                </div>
                <div className="text-right font-mono">
                  <div className="text-base font-bold text-slate-100">
                    {formatPrice(detail.short_stock.current_price)}
                  </div>
                  <div
                    className={`text-xs ${getTwColorClass(
                      detail.short_stock.change_pct
                    )}`}
                  >
                    {formatSignedPct(detail.short_stock.change_pct)}
                  </div>
                </div>
              </div>
              <div className="pt-1 flex items-center justify-between border-t border-[#1F2737]">
                <span className="text-[11px] text-slate-400">處置狀態</span>
                <DispositionStatusTag stock={detail.short_stock} side="short" />
              </div>
            </div>

            {/* 核心指標卡 2x2 */}
            <div className="lg:col-span-4 grid grid-cols-2 gap-3">
              <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-3.5">
                <div className="text-[11px] text-slate-400">60日相似度</div>
                <div
                  className={`mt-1 text-xl font-bold font-mono ${
                    detail.similarity_pct >= 90
                      ? "text-amber-300"
                      : "text-slate-100"
                  }`}
                >
                  {formatFixed(detail.similarity_pct, 1, "%")}
                </div>
              </div>
              <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-3.5">
                <div className="text-[11px] text-slate-400">平均比值</div>
                <div className="mt-1 text-xl font-bold font-mono text-amber-400">
                  {formatFixed(detail.avg_ratio, 4)}
                </div>
              </div>
              <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-3.5">
                <div className="text-[11px] text-slate-400">當前比值</div>
                <div className="mt-1 text-xl font-bold font-mono text-slate-100">
                  {formatFixed(detail.current_ratio, 4)}
                </div>
              </div>
              <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-3.5">
                <div className="text-[11px] text-slate-400">當前偏差率</div>
                <div className="mt-1 flex items-center gap-1.5 flex-wrap">
                  <span
                    className={`text-xl font-bold font-mono ${
                      detail.deviation_pct < 0
                        ? "text-emerald-400"
                        : "text-red-400"
                    }`}
                  >
                    {formatSignedPct(detail.deviation_pct, 2)}
                  </span>
                  {(detail.is_extreme_warning || detail.deviation_pct <= -40) && (
                    <span className="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/40">
                      怕一去不回頭
                    </span>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Recharts 比值走勢圖 */}
          <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
              <div className="flex items-center gap-2">
                <TrendingUp className="w-4 h-4 text-amber-400" />
                <h3 className="text-sm font-semibold text-slate-100">
                  近 60 日股價比值走勢（{detail.long_stock.stock_id} ÷{" "}
                  {detail.short_stock.stock_id}）
                </h3>
              </div>
              <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-400">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-0.5 bg-sky-400 inline-block" />
                  股價比值
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-0.5 border-t border-dashed border-amber-400 inline-block" />
                  平均比值 ({formatFixed(detail.avg_ratio, 4)})
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-2 rounded-sm bg-red-500/60 inline-block" />
                  多方處置期
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-2 rounded-sm bg-purple-500/60 inline-block" />
                  空方處置期
                </span>
              </div>
            </div>

            {chartModel ? (
              <div className="h-[320px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart
                    data={chartModel.series}
                    margin={{ top: 10, right: 20, left: 4, bottom: 5 }}
                    barGap="-100%"
                  >
                    <CartesianGrid stroke="#1F2737" strokeDasharray="3 3" />
                    <XAxis
                      dataKey="date"
                      tick={{ fill: "#94A3B8", fontSize: 11 }}
                      tickLine={false}
                      axisLine={{ stroke: "#1F2737" }}
                      minTickGap={24}
                    />
                    <YAxis
                      yAxisId="ratio"
                      domain={chartModel.yDomain}
                      tick={{ fill: "#94A3B8", fontSize: 11 }}
                      tickLine={false}
                      axisLine={{ stroke: "#1F2737" }}
                      tickFormatter={(v: number) => v.toFixed(4)}
                      width={64}
                    />
                    <YAxis yAxisId="band" domain={[0, 100]} hide />
                    <Tooltip content={<RatioChartTooltip />} />
                    <ReferenceLine
                      yAxisId="ratio"
                      y={detail.avg_ratio}
                      stroke="#F59E0B"
                      strokeDasharray="5 5"
                      strokeWidth={1.5}
                    />
                    <Bar
                      yAxisId="band"
                      dataKey="long_band"
                      fill="#EF4444"
                      fillOpacity={0.8}
                      radius={[2, 2, 2, 2]}
                      barSize={12}
                      isAnimationActive={false}
                    />
                    <Bar
                      yAxisId="band"
                      dataKey="short_band"
                      fill="#A855F7"
                      fillOpacity={0.8}
                      radius={[2, 2, 2, 2]}
                      barSize={12}
                      isAnimationActive={false}
                    />
                    <Line
                      yAxisId="ratio"
                      type="monotone"
                      dataKey="ratio"
                      stroke="#38BDF8"
                      strokeWidth={2}
                      dot={false}
                      activeDot={{ r: 4, fill: "#F59E0B" }}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="h-[200px] flex items-center justify-center text-xs text-slate-500">
                尚無足夠比值走勢資料
              </div>
            )}
          </div>

          {/* 等金額股期口數計算機 */}
          <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <Calculator className="w-4 h-4 text-purple-400" />
                <h3 className="text-sm font-semibold text-slate-100">
                  等金額股期口數計算機
                </h3>
                <span className="text-[11px] text-slate-400">
                  （1 口股期 = 2,000 股 / 2 張）
                </span>
              </div>

              <div className="flex items-center bg-[#0B0E14] p-1 rounded-lg border border-[#1F2737]">
                <button
                  onClick={() => setCalcMode("long_lots")}
                  className={`px-3 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                    calcMode === "long_lots"
                      ? "bg-amber-500/20 text-amber-400"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  依多方口數試算
                </button>
                <button
                  onClick={() => setCalcMode("target_amount")}
                  className={`px-3 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                    calcMode === "target_amount"
                      ? "bg-amber-500/20 text-amber-400"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  依單邊目標金額試算
                </button>
              </div>
            </div>

            {!detail.short_stock.has_futures && (
              <div className="px-3 py-2 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-200 text-[11px]">
                提醒：空方標的 {detail.short_stock.stock_id}{" "}
                {detail.short_stock.stock_name} 目前無股票期貨，以下口數以 1 口 =
                2,000 股（2 張現股／融券）等值換算供參考。
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-5 gap-3 items-stretch">
              {/* Input Card */}
              <div className="rounded-lg bg-[#0B0E14] border border-[#1F2737] p-3 flex flex-col justify-between">
                {calcMode === "long_lots" ? (
                  <>
                    <label className="text-[11px] text-slate-400">
                      多方口數（預設 1 口）
                    </label>
                    <input
                      type="number"
                      min={1}
                      step={1}
                      value={longLotsInput}
                      onChange={(e) => setLongLotsInput(e.target.value)}
                      className="mt-1.5 w-full px-2.5 py-1.5 rounded bg-[#12161F] border border-[#263145] focus:border-amber-500/50 focus:outline-none text-sm font-mono font-bold text-slate-100"
                    />
                  </>
                ) : (
                  <>
                    <label className="text-[11px] text-slate-400">
                      單邊目標金額（元）
                    </label>
                    <input
                      type="number"
                      min={10000}
                      step={50000}
                      value={targetAmountInput}
                      onChange={(e) => setTargetAmountInput(e.target.value)}
                      className="mt-1.5 w-full px-2.5 py-1.5 rounded bg-[#12161F] border border-[#263145] focus:border-amber-500/50 focus:outline-none text-sm font-mono font-bold text-slate-100"
                    />
                  </>
                )}
              </div>

              {/* Result Cards */}
              <div className="rounded-lg bg-[#0B0E14] border border-[#1F2737] p-3">
                <div className="text-[11px] text-slate-400">
                  多方契約金額（{calcResult ? calcResult.longLots : "-"} 口）
                </div>
                <div className="mt-1.5 text-base font-bold font-mono text-red-400">
                  {calcResult ? `${formatTwd(calcResult.longValue)} 元` : "-"}
                </div>
              </div>

              <div className="rounded-lg bg-[#0B0E14] border border-purple-500/35 p-3">
                <div className="text-[11px] text-purple-300">
                  空方建議口數（至少 1 口）
                </div>
                <div className="mt-1.5 text-lg font-bold font-mono text-purple-300">
                  {calcResult ? `${calcResult.shortLots} 口` : "-"}
                </div>
              </div>

              <div className="rounded-lg bg-[#0B0E14] border border-[#1F2737] p-3">
                <div className="text-[11px] text-slate-400">空方契約金額</div>
                <div className="mt-1.5 text-base font-bold font-mono text-emerald-400">
                  {calcResult ? `${formatTwd(calcResult.shortValue)} 元` : "-"}
                </div>
              </div>

              <div className="rounded-lg bg-[#0B0E14] border border-[#1F2737] p-3">
                <div className="text-[11px] text-slate-400">
                  契約金額差額 / 差額%
                </div>
                <div className="mt-1.5 text-sm font-bold font-mono text-slate-200">
                  {calcResult
                    ? `${calcResult.diffValue >= 0 ? "+" : ""}${formatTwd(
                        calcResult.diffValue
                      )} 元`
                    : "-"}
                </div>
                <div className="text-[11px] font-mono text-amber-300">
                  {calcResult ? `差額 ${formatFixed(calcResult.diffPct, 2, "%")}` : ""}
                </div>
              </div>
            </div>
          </div>

          {/* 歷史比值對照表（近 20 日，由新到舊） */}
          <div className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
            <div className="px-4 py-3 border-b border-[#1F2737] bg-[#0F131C] flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-100">
                歷史比值對照表（近 20 日，由新到舊）
              </h3>
              <span className="text-[11px] font-mono text-slate-400">
                共 {recent20Rows.length} 筆
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-[#1F2737] bg-[#0B0E14] text-[11px] font-medium text-slate-400">
                    <th className="py-2.5 px-3">日期</th>
                    <th className="py-2.5 px-3 text-right">偏差率</th>
                    <th className="py-2.5 px-3 text-right">股價比值</th>
                    <th className="py-2.5 px-3 text-right">空方漲跌幅</th>
                    <th className="py-2.5 px-3 text-right">多方漲跌幅</th>
                    <th className="py-2.5 px-3 text-right">空方收盤價</th>
                    <th className="py-2.5 px-3 text-right">多方收盤價</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1F2737] text-xs font-mono">
                  {recent20Rows.map((row) => (
                    <tr
                      key={row.date}
                      className="hover:bg-[#171D2B] transition-colors"
                    >
                      <td className="py-2.5 px-3 text-slate-300">{row.date}</td>
                      <td
                        className={`py-2.5 px-3 text-right font-semibold ${
                          row.deviation_pct < 0
                            ? "text-emerald-400"
                            : "text-red-400"
                        }`}
                      >
                        {formatSignedPct(row.deviation_pct, 2)}
                      </td>
                      <td className="py-2.5 px-3 text-right text-amber-300 font-semibold">
                        {formatFixed(row.ratio, 4)}
                      </td>
                      <td
                        className={`py-2.5 px-3 text-right ${getTwColorClass(
                          row.short_chg_pct
                        )}`}
                      >
                        {formatSignedPct(row.short_chg_pct, 2)}
                      </td>
                      <td
                        className={`py-2.5 px-3 text-right ${getTwColorClass(
                          row.long_chg_pct
                        )}`}
                      >
                        {formatSignedPct(row.long_chg_pct, 2)}
                      </td>
                      <td className="py-2.5 px-3 text-right text-slate-200">
                        {formatPrice(row.short_close)}
                      </td>
                      <td className="py-2.5 px-3 text-right text-slate-200">
                        {formatPrice(row.long_close)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
