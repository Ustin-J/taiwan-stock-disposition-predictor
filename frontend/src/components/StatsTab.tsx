"use client";

import React, { useCallback, useEffect, useState } from "react";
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
import { getDispositionStats } from "@/lib/api";
import { InitializingCard } from "@/components/InitializingCard";
import type { DataSourceMode } from "@/lib/api";
import {
  formatMarketLabel,
  formatSignedPct,
  getTwColorClass,
} from "@/lib/format";
import type {
  DispositionStatsResponse,
  DispositionTotalDays,
  MarketType,
  OffenseTypeFilter,
} from "@/types/api";

interface StatsTabProps {
  forceMock: boolean;
  onDataSourceChange: (source: DataSourceMode) => void;
}

export function StatsTab({ forceMock, onDataSourceChange }: StatsTabProps) {
  const [market, setMarket] = useState<MarketType>("ALL");
  const [totalDaysFilter, setTotalDaysFilter] = useState<DispositionTotalDays>("ALL");
  const [offenseType, setOffenseType] = useState<OffenseTypeFilter>("ALL");
  const [lookbackDays, setLookbackDays] = useState<number>(60);
  const [stats, setStats] = useState<DispositionStatsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [isInitializing, setIsInitializing] = useState(true);
  const [syncMessage, setSyncMessage] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  const fetchStats = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await getDispositionStats({
        market,
        total_days: totalDaysFilter,
        offense_type: offenseType,
        lookback_days: lookbackDays,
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
  }, [market, totalDaysFilter, offenseType, lookbackDays, onDataSourceChange]);

  useEffect(() => {
    fetchStats();
  }, [fetchStats]);

  useEffect(() => {
    if (!isInitializing) return;
    const timer = setInterval(() => {
      fetchStats(true);
    }, 3000);
    return () => clearInterval(timer);
  }, [isInitializing, fetchStats]);

  return (
    <div className="space-y-5">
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

        <div className="flex items-center gap-3">
          <select
            value={lookbackDays}
            onChange={(e) => setLookbackDays(Number(e.target.value))}
            className="bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-amber-500/50"
          >
            <option value={30}>近 30 日樣本</option>
            <option value={60}>近 60 日樣本</option>
            <option value={90}>近 90 日樣本</option>
            <option value={180}>近 180 日樣本</option>
          </select>
          <div className="text-xs text-slate-400">
            有效樣本數：
            <span className="font-mono font-bold text-amber-400">
              {stats?.sample_count ?? 0}
            </span>{" "}
            筆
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
                      contentStyle={{
                        backgroundColor: "#0B0E14",
                        borderColor: "#263145",
                        borderRadius: "8px",
                        fontSize: "12px",
                        color: "#E2E8F0",
                      }}
                      formatter={(value: number) => [
                        typeof value === "number" ? `${value > 0 ? "+" : ""}${value.toFixed(2)}%` : "-",
                        "平均漲跌幅",
                      ]}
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
                      contentStyle={{
                        backgroundColor: "#0B0E14",
                        borderColor: "#263145",
                        borderRadius: "8px",
                        fontSize: "12px",
                        color: "#E2E8F0",
                      }}
                      formatter={(value: number, name: string) => [
                        typeof value === "number" ? `${value.toFixed(1)}%` : "-",
                        name,
                      ]}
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
            <div className="px-4 py-3 border-b border-[#1F2737] bg-[#161B26] flex items-center justify-between">
              <h3 className="text-xs font-bold text-slate-100">
                歷史處置個案明細表
              </h3>
              <span className="text-[11px] font-mono text-slate-400">
                共 {stats.recent_cases.length} 筆代表樣本
              </span>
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
                  {stats.recent_cases.length === 0 ? (
                    <tr>
                      <td
                        colSpan={14}
                        className="py-10 text-center font-sans text-slate-500"
                      >
                        查無符合篩選條件的歷史個案
                      </td>
                    </tr>
                  ) : (
                    stats.recent_cases.map((c) => (
                      <tr
                        key={`${c.stock_id}-${c.period}`}
                        className="hover:bg-[#181D29]"
                      >
                        <td className="py-2.5 px-4 font-sans whitespace-nowrap sticky left-0 z-10 bg-[#12161F]">
                          <span className="font-bold text-slate-100">
                            {c.stock_name}
                          </span>{" "}
                          <span className="font-mono text-slate-400">
                            {c.stock_id}
                          </span>{" "}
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
    </div>
  );
}
