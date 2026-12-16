"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  BellRing,
  Calendar,
  Lock,
  Unlock,
} from "lucide-react";
import { getDailyReport, isTdrStock } from "@/lib/api";
import { InitializingCard } from "@/components/InitializingCard";
import { TradingFlagBadges } from "@/components/TradingFlagBadges";
import type { DataSourceMode } from "@/lib/api";
import {
  formatFixed,
  formatMarketLabel,
  formatPrice,
  formatSignedPct,
  getTwColorClass,
} from "@/lib/format";
import type { DailyReportResponse } from "@/types/api";

interface DailyReportTabProps {
  forceMock: boolean;
  onDataSourceChange: (source: DataSourceMode) => void;
  onSelectStock?: (stockId: string) => void;
}

export function DailyReportTab({
  forceMock,
  onDataSourceChange,
  onSelectStock,
}: DailyReportTabProps) {
  const [date, setDate] = useState<string>("");
  const [report, setReport] = useState<DailyReportResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [isInitializing, setIsInitializing] = useState(true);
  const [syncMessage, setSyncMessage] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  const fetchReport = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await getDailyReport({
        date: date || undefined,
      });
      setReport(res.data);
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
  }, [date, onDataSourceChange]);

  useEffect(() => {
    fetchReport();
  }, [fetchReport]);

  useEffect(() => {
    if (!isInitializing) return;
    const timer = setInterval(() => {
      fetchReport(true);
    }, 3000);
    return () => clearInterval(timer);
  }, [isInitializing, fetchReport]);

  if (error) {
    return (
      <div className="px-4 py-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
        ⚠️ 處置日報載入失敗：{error}
      </div>
    );
  }

  if ((loading && !report) || isInitializing) {
    return <InitializingCard message={syncMessage} />;
  }

  if (!report) return null;

  return (
    <div className="space-y-5">
      {/* Header & Date Filter */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-[#12161F] border border-[#1F2737] px-4 py-3">
        <div>
          <h2 className="text-sm font-bold text-slate-100">
            每日盤後處置與注意股戰情日報
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            報告日期：<span className="font-mono text-amber-400">{report.report_date}</span>
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Calendar className="w-4 h-4 text-slate-400" />
          <input
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
            className="bg-[#0B0E14] border border-[#1F2737] rounded-lg px-2.5 py-1.5 text-xs text-slate-200 font-mono focus:outline-none focus:border-amber-500/50"
          />
        </div>
      </div>

      {/* 4 Summary KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>今日新進處置</span>
            <Lock className="w-4 h-4 text-red-400" />
          </div>
          <div className="mt-2 text-2xl font-bold font-mono text-red-400 tabular-nums">
            {report.summary.new_dispositions_count}
            <span className="text-xs font-normal text-slate-500 ml-1">檔</span>
          </div>
        </div>

        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>明日即將出關</span>
            <Unlock className="w-4 h-4 text-emerald-400" />
          </div>
          <div className="mt-2 text-2xl font-bold font-mono text-emerald-400 tabular-nums">
            {report.summary.upcoming_releases_count}
            <span className="text-xs font-normal text-slate-500 ml-1">檔</span>
          </div>
        </div>

        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>今日新增注意股</span>
            <AlertCircle className="w-4 h-4 text-amber-400" />
          </div>
          <div className="mt-2 text-2xl font-bold font-mono text-amber-400 tabular-nums">
            {report.summary.new_attentions_count}
            <span className="text-xs font-normal text-slate-500 ml-1">檔</span>
          </div>
        </div>

        <div className="rounded-xl bg-[#12161F] border border-[#1F2737] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>今日觸發策略警示</span>
            <BellRing className="w-4 h-4 text-sky-400" />
          </div>
          <div className="mt-2 text-2xl font-bold font-mono text-sky-400 tabular-nums">
            {report.summary.triggered_alerts_count}
            <span className="text-xs font-normal text-slate-500 ml-1">則</span>
          </div>
        </div>
      </div>

      {/* Two-Column Grid: New Dispositions & Upcoming Releases */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* 今日新進處置 */}
        <section className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
          <div className="px-4 py-3 border-b border-[#1F2737] bg-[#161B26] flex items-center justify-between">
            <h3 className="text-xs font-bold text-slate-100 flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-red-500" />
              今日新進處置
            </h3>
            <span className="text-[11px] font-mono text-slate-400">
              {report.new_dispositions.length} 檔
            </span>
          </div>
          <div className="divide-y divide-[#1F2737]">
            {report.new_dispositions.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-500">
                今日無新進處置股
              </div>
            ) : (
              report.new_dispositions.map((item) => (
                <div
                  key={item.stock_id}
                  onDoubleClick={() => onSelectStock?.(item.stock_id)}
                  className="p-4 hover:bg-[#181D29]"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <button
                        type="button"
                        onClick={() => onSelectStock?.(item.stock_id)}
                        className="inline-flex items-center gap-1.5 text-left group cursor-pointer"
                      >
                        <span className="font-bold text-slate-100 text-sm whitespace-nowrap group-hover:text-amber-300 transition-colors">
                          {item.stock_name}
                        </span>
                        <span className="font-mono text-xs text-slate-400 whitespace-nowrap tabular-nums group-hover:text-amber-300 transition-colors">
                          {item.stock_id}
                        </span>
                      </button>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 leading-none whitespace-nowrap">
                        {formatMarketLabel(item.market)}
                      </span>
                      {isTdrStock(item.stock_id) && (
                        <span className="bg-indigo-500/20 text-indigo-300 border border-indigo-400/40 px-1 py-0.5 rounded text-[10px] font-semibold leading-none whitespace-nowrap">
                          DR
                        </span>
                      )}
                      <TradingFlagBadges flags={item.trading_flags} />
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-400 border border-amber-500/30 font-mono text-[11px]">
                        {item.matching_interval_min}分盤
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 text-[11px]">
                        {item.offense_type}
                      </span>
                    </div>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400 font-mono">
                    <span>
                      期間：{item.start_date} ~ {item.end_date}
                    </span>
                    <span>基準價：{formatPrice(item.base_close_price)}</span>
                  </div>
                  <p className="mt-1.5 text-xs text-slate-400">{item.reason}</p>
                </div>
              ))
            )}
          </div>
        </section>

        {/* 明日即將出關 */}
        <section className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
          <div className="px-4 py-3 border-b border-[#1F2737] bg-[#161B26] flex items-center justify-between">
            <h3 className="text-xs font-bold text-slate-100 flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-emerald-400" />
              明日即將出關
            </h3>
            <span className="text-[11px] font-mono text-slate-400">
              {report.upcoming_releases.length} 檔
            </span>
          </div>
          <div className="divide-y divide-[#1F2737]">
            {report.upcoming_releases.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-500">
                近期無即將出關個股
              </div>
            ) : (
              report.upcoming_releases.map((item) => (
                <div
                  key={item.stock_id}
                  onDoubleClick={() => onSelectStock?.(item.stock_id)}
                  className="p-4 hover:bg-[#181D29] flex items-center justify-between gap-3"
                >
                  <div>
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <button
                        type="button"
                        onClick={() => onSelectStock?.(item.stock_id)}
                        className="inline-flex items-center gap-1.5 text-left group cursor-pointer"
                      >
                        <span className="font-bold text-slate-100 text-sm whitespace-nowrap group-hover:text-amber-300 transition-colors">
                          {item.stock_name}
                        </span>
                        <span className="font-mono text-xs text-slate-400 whitespace-nowrap tabular-nums group-hover:text-amber-300 transition-colors">
                          {item.stock_id}
                        </span>
                      </button>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 leading-none whitespace-nowrap">
                        {formatMarketLabel(item.market)} · {item.matching_interval_min}分盤
                      </span>
                      {isTdrStock(item.stock_id) && (
                        <span className="bg-indigo-500/20 text-indigo-300 border border-indigo-400/40 px-1 py-0.5 rounded text-[10px] font-semibold leading-none whitespace-nowrap">
                          DR
                        </span>
                      )}
                      <TradingFlagBadges flags={item.trading_flags} />
                    </div>
                    <div className="mt-1 text-xs text-slate-400 font-mono">
                      出關日：{item.end_date}（剩 {item.remaining_days} 天）
                    </div>
                  </div>
                  <div className="text-right font-mono tabular-nums">
                    <div className="text-sm font-bold text-slate-200">
                      {formatPrice(item.current_price)}
                    </div>
                    <div
                      className={`text-xs font-semibold ${getTwColorClass(
                        item.cumulative_return_pct
                      )}`}
                    >
                      處置累計 {formatSignedPct(item.cumulative_return_pct)}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      {/* 今日新增注意股 (含條款) */}
      <section className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
        <div className="px-4 py-3 border-b border-[#1F2737] bg-[#161B26] flex items-center justify-between">
          <h3 className="text-xs font-bold text-slate-100 flex items-center gap-2">
            <span className="w-2 h-2 rounded-full bg-amber-400" />
            今日新增注意股（含條款）
          </h3>
          <span className="text-[11px] font-mono text-slate-400">
            {report.new_attentions.length} 檔
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[#1F2737] bg-[#141923] text-[11px] text-slate-400 uppercase">
                <th className="py-2.5 px-4">股票</th>
                <th className="py-2.5 px-3">注意條款</th>
                <th className="py-2.5 px-3 text-center">連續天數</th>
                <th className="py-2.5 px-3 text-right">收盤價 / 漲幅</th>
                <th className="py-2.5 px-3 text-right">週轉率</th>
                <th className="py-2.5 px-4">公告原因</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1F2737] text-xs">
              {report.new_attentions.map((item) => (
                <tr
                  key={item.stock_id}
                  onDoubleClick={() => onSelectStock?.(item.stock_id)}
                  className="hover:bg-[#181D29]"
                >
                  <td className="py-2.5 px-4 min-w-[220px]">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <button
                        type="button"
                        onClick={() => onSelectStock?.(item.stock_id)}
                        className="inline-flex items-center gap-1.5 text-left group cursor-pointer"
                      >
                        <span className="font-bold text-slate-100 whitespace-nowrap group-hover:text-amber-300 transition-colors">
                          {item.stock_name}
                        </span>
                        <span className="font-mono text-slate-400 whitespace-nowrap tabular-nums group-hover:text-amber-300 transition-colors">
                          {item.stock_id}
                        </span>
                      </button>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 leading-none whitespace-nowrap">
                        {formatMarketLabel(item.market)}
                      </span>
                      {isTdrStock(item.stock_id) && (
                        <span className="bg-indigo-500/20 text-indigo-300 border border-indigo-400/40 px-1 py-0.5 rounded text-[10px] font-semibold leading-none whitespace-nowrap">
                          DR
                        </span>
                      )}
                      <TradingFlagBadges flags={item.trading_flags} />
                    </div>
                  </td>
                  <td className="py-2.5 px-3">
                    <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-400 border border-amber-500/30 text-[11px]">
                      {item.clause}
                    </span>
                  </td>
                  <td className="py-2.5 px-3 text-center font-mono text-slate-200">
                    連 {item.consecutive_days} 天
                  </td>
                  <td className="py-2.5 px-3 text-right font-mono tabular-nums">
                    <span className={getTwColorClass(item.change_pct)}>
                      {formatPrice(item.close_price)} (
                      {formatSignedPct(item.change_pct)})
                    </span>
                  </td>
                  <td className="py-2.5 px-3 text-right font-mono text-slate-300">
                    {formatFixed(item.turnover_rate, 2, "%")}
                  </td>
                  <td className="py-2.5 px-4 text-slate-400 max-w-md">
                    {item.reason}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 今日觸發策略警示摘要 */}
      <section className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
        <div className="px-4 py-3 border-b border-[#1F2737] bg-[#161B26] flex items-center justify-between">
          <h3 className="text-xs font-bold text-slate-100 flex items-center gap-2">
            <span className="w-2 h-2 rounded-full bg-sky-400" />
            今日觸發策略警示摘要
          </h3>
          <span className="text-[11px] font-mono text-slate-400">
            {report.triggered_alerts_summary.length} 則
          </span>
        </div>
        <div className="divide-y divide-[#1F2737]">
          {report.triggered_alerts_summary.map((a) => (
            <div
              key={a.id}
              className="p-4 hover:bg-[#181D29] flex flex-col sm:flex-row sm:items-center justify-between gap-2"
            >
              <div>
                <span className="inline-block text-xs font-bold text-amber-400">
                  {a.title}
                </span>
                <p className="text-xs text-slate-300 mt-1">{a.message}</p>
              </div>
              <span className="text-[11px] font-mono text-slate-500 shrink-0">
                {new Date(a.triggered_at).toLocaleTimeString("zh-TW", {
                  hour: "2-digit",
                  minute: "2-digit",
                  hour12: false,
                })}
              </span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
