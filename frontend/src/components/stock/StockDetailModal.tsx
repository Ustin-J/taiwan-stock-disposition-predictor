"use client";

import React, { useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { isTdrStock } from "@/lib/api";
import { formatMarketLabel, formatPrice, getTwColorClass, isValidNumber } from "@/lib/format";
import { getStockIntraday } from "@/lib/stockApi";
import { StockAttentionMonitorTab } from "@/components/stock/StockAttentionMonitorTab";
import { StockIntradayTab } from "@/components/stock/StockIntradayTab";
import { StockKlineTab } from "@/components/stock/StockKlineTab";
import type { StockDispositionStatus, StockIntradayResponse } from "@/types/stock";

export type StockDetailSubTab = "intraday" | "kline" | "attention";

interface StockDetailModalProps {
  stockId: string | null;
  onClose: () => void;
}

const FLAG_STYLE_MAP: Record<string, string> = {
  資: "text-rose-400 bg-rose-500/15 border-rose-500/40",
  券: "text-emerald-400 bg-emerald-500/15 border-emerald-500/40",
  沖: "text-cyan-300 bg-cyan-500/15 border-cyan-400/40",
  期: "text-amber-300 bg-amber-500/15 border-amber-400/40",
};

function getDispositionBannerStyle(ds: StockDispositionStatus) {
  if (ds.status === "active" || ds.badge_color === "red") {
    return {
      dot: "bg-red-500",
      wrap: "bg-red-500/10 border-red-500/35 text-red-200",
    };
  }
  if (ds.status === "upcoming" || ds.badge_color === "amber") {
    return {
      dot: "bg-amber-400",
      wrap: "bg-amber-500/10 border-amber-500/35 text-amber-200",
    };
  }
  if (ds.status === "tingpai" || ds.badge_color === "green") {
    return {
      dot: "bg-emerald-400",
      wrap: "bg-emerald-500/10 border-emerald-500/35 text-emerald-200",
    };
  }
  return {
    dot: "bg-slate-400",
    wrap: "bg-slate-800/60 border-slate-700/60 text-slate-300",
  };
}

export function StockDetailModal({ stockId, onClose }: StockDetailModalProps) {
  const [activeSubTab, setActiveSubTab] = useState<StockDetailSubTab>("intraday");
  const [headerData, setHeaderData] = useState<StockIntradayResponse | null>(null);

  // Reset sub-tab & fetch header data when stockId changes
  useEffect(() => {
    if (!stockId) {
      setHeaderData(null);
      return;
    }
    setActiveSubTab("intraday");
    let cancelled = false;
    getStockIntraday(stockId)
      .then((res) => {
        if (!cancelled) setHeaderData(res.data);
      })
      .catch(() => {
        // Error state is handled inside StockIntradayTab
      });
    return () => {
      cancelled = true;
    };
  }, [stockId]);

  // Esc key closes modal
  useEffect(() => {
    if (!stockId) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [stockId, onClose]);

  // Prevent background body scroll while keeping underlying scroll position intact
  useEffect(() => {
    if (!stockId) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [stockId]);

  if (!stockId) return null;

  const currentPrice = headerData?.current_price;
  const change = headerData?.change;
  const changePct = headerData?.change_pct;
  const priceColor = getTwColorClass(change);
  const showTdr = isTdrStock(stockId, headerData?.is_tdr);
  const ds = headerData?.disposition_status;

  const subTabs: Array<{ key: StockDetailSubTab; label: string }> = [
    { key: "intraday", label: "即時" },
    { key: "kline", label: "K線" },
    { key: "attention", label: "注意監控" },
  ];

  return (
    <div
      className="fixed inset-0 z-50 bg-[#0B0E14] overflow-y-auto"
      role="dialog"
      aria-modal="true"
      aria-label={headerData ? `${headerData.stock_name} ${stockId}` : stockId}
    >
      <div className="max-w-[1600px] w-full mx-auto px-4 sm:px-6 py-4 space-y-4">
        {/* Top Bar */}
        <div className="rounded-xl bg-[#131722] border border-[#1F2737] px-4 pt-3.5 pb-0">
          <div className="flex flex-wrap items-center justify-between gap-3 pb-3">
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1A202E] hover:bg-[#232B3D] border border-[#2A3449] text-xs font-medium text-slate-200 transition-colors"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              返回列表
            </button>

            {ds && ds.status !== "none" && (
              <div
                className={`inline-flex items-center gap-2 px-3 py-1 rounded-full border text-xs font-medium ${
                  getDispositionBannerStyle(ds).wrap
                }`}
              >
                <span
                  className={`w-2 h-2 rounded-full ${getDispositionBannerStyle(ds).dot}`}
                />
                <span>{ds.summary_text}</span>
              </div>
            )}
          </div>

          {/* Stock Identity + Price + Attributes */}
          <div className="flex flex-wrap items-end justify-between gap-4 pb-3 border-b border-[#1F2737]">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-xl sm:text-2xl font-bold text-slate-100 tracking-tight">
                  {headerData?.stock_name || "載入中..."}
                </h2>
                <span className="text-base sm:text-lg font-mono font-semibold text-slate-400">
                  {stockId}
                </span>

                {headerData?.market && (
                  <span className="inline-flex items-center px-2 py-0.5 rounded bg-[#1A202E] border border-[#2A3449] text-[11px] font-medium text-slate-300">
                    {formatMarketLabel(headerData.market)}
                  </span>
                )}

                {headerData?.provider && (
                  <span
                    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-medium ${
                      headerData.provider === "yuanta"
                        ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-300"
                        : "bg-slate-800/70 border-slate-700 text-slate-400"
                    }`}
                  >
                    <span
                      className={`w-1.5 h-1.5 rounded-full ${
                        headerData.provider === "yuanta" ? "bg-emerald-400" : "bg-slate-500"
                      }`}
                    />
                    {headerData.provider === "yuanta" ? "元大即時" : "公開來源"}
                  </span>
                )}

                {showTdr && (
                  <span className="inline-flex items-center px-1.5 py-0.5 rounded bg-violet-500/15 border border-violet-500/40 text-[11px] font-semibold text-violet-300">
                    DR
                  </span>
                )}

                {headerData?.trading_flags?.map((flag) => (
                  <span
                    key={flag}
                    className={`inline-flex items-center px-1.5 py-0.5 text-[11px] font-semibold rounded border leading-none ${
                      FLAG_STYLE_MAP[flag] ??
                      "bg-slate-700/40 text-slate-300 border-slate-600/40"
                    }`}
                  >
                    {flag}
                  </span>
                ))}
              </div>

              <div className="flex flex-wrap items-baseline gap-3 tabular-nums">
                <span className={`text-2xl sm:text-3xl font-bold font-mono ${priceColor}`}>
                  {formatPrice(currentPrice)}
                </span>
                {isValidNumber(change) && isValidNumber(changePct) && (
                  <span className={`text-sm sm:text-base font-mono font-semibold ${priceColor}`}>
                    {change > 0 ? "▲" : change < 0 ? "▼" : ""}{" "}
                    {change > 0 ? "+" : ""}
                    {change.toFixed(2)} ({changePct > 0 ? "+" : ""}
                    {changePct.toFixed(2)}%)
                  </span>
                )}
              </div>
            </div>

            {/* 單量 & 總量 */}
            <div className="flex items-center gap-6 text-xs font-mono tabular-nums">
              <div>
                <div className="text-slate-400 text-[11px]">單量</div>
                <div className="text-sm font-semibold text-slate-200 mt-0.5">
                  {isValidNumber(headerData?.single_volume)
                    ? `${Math.round(headerData!.single_volume).toLocaleString("en-US")} 張`
                    : "—"}
                </div>
              </div>
              <div>
                <div className="text-slate-400 text-[11px]">總量</div>
                <div className="text-sm font-semibold text-slate-200 mt-0.5">
                  {isValidNumber(headerData?.total_volume)
                    ? `${Math.round(headerData!.total_volume).toLocaleString("en-US")} 張`
                    : "—"}
                </div>
              </div>
            </div>
          </div>

          {/* Underline Sub-tabs */}
          <div className="flex items-center gap-6 pt-1">
            {subTabs.map((tab) => {
              const active = activeSubTab === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setActiveSubTab(tab.key)}
                  className={`relative py-2.5 text-sm font-medium transition-colors ${
                    active ? "text-amber-300" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {tab.label}
                  {active && (
                    <span className="absolute inset-x-0 bottom-0 h-0.5 bg-amber-400 rounded-full" />
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Sub-tab Body */}
        <div>
          {activeSubTab === "intraday" && (
            <StockIntradayTab
              stockId={stockId}
              initialData={headerData}
              onDataUpdate={setHeaderData}
            />
          )}
          {activeSubTab === "kline" && <StockKlineTab stockId={stockId} />}
          {activeSubTab === "attention" && <StockAttentionMonitorTab stockId={stockId} />}
        </div>
      </div>
    </div>
  );
}
