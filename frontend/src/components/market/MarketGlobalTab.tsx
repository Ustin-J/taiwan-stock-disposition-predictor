"use client";

import React, { useCallback, useEffect, useState } from "react";
import type { DataSourceMode } from "@/lib/api";
import { formatSignedPct, getTwColorClass, isValidNumber } from "@/lib/format";
import { getMarketGlobal } from "@/lib/marketApi";
import type { MarketGlobalItem, MarketGlobalResponse } from "@/types/market";

interface MarketGlobalTabProps {
  onDataSourceChange?: (source: DataSourceMode) => void;
}

const COUNTRY_BADGE_STYLES: Record<string, string> = {
  US: "bg-sky-500/15 text-sky-300 border-sky-500/35",
  JP: "bg-rose-500/15 text-rose-300 border-rose-500/35",
  KR: "bg-indigo-500/15 text-indigo-300 border-indigo-500/35",
  HK: "bg-amber-500/15 text-amber-300 border-amber-500/35",
  CN: "bg-red-500/15 text-red-300 border-red-500/35",
  DE: "bg-yellow-500/15 text-yellow-300 border-yellow-500/35",
  FR: "bg-blue-500/15 text-blue-300 border-blue-500/35",
};

function formatIndexPrice(val: number | null | undefined): string {
  if (!isValidNumber(val)) return "—";
  return val.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function formatSignedChange(val: number | null | undefined): string {
  if (!isValidNumber(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function MarketGlobalTab({ onDataSourceChange }: MarketGlobalTabProps) {
  const [data, setData] = useState<MarketGlobalResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const fetchGlobal = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const res = await getMarketGlobal();
        setData(res);
        setError(null);
        onDataSourceChange?.("live");
      } catch (err) {
        onDataSourceChange?.("error");
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [onDataSourceChange]
  );

  useEffect(() => {
    fetchGlobal(false);
    const timer = setInterval(() => {
      fetchGlobal(true);
    }, 30000);
    return () => clearInterval(timer);
  }, [fetchGlobal]);

  const items: MarketGlobalItem[] = data?.items ?? [];

  return (
    <div className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 px-4 py-3 border-b border-[#1F2737] bg-[#151A25]">
        <div className="flex items-center gap-2.5">
          <h3 className="text-sm font-semibold text-slate-100">
            國際主要股市與美指期貨
          </h3>
          <span className="text-[11px] font-mono tabular-nums px-2 py-0.5 rounded bg-[#0B0E14] text-slate-400 border border-[#1F2737]">
            {items.length} 項指數
          </span>
        </div>
        {data?.last_updated && (
          <span className="text-[11px] font-mono tabular-nums text-slate-500">
            每 30 秒更新 · {data.last_updated}
          </span>
        )}
      </div>

      {error && (
        <div className="px-4 py-2.5 bg-red-500/10 border-b border-red-500/30 text-xs font-mono text-red-300">
          國際股市資料載入失敗：{error}
        </div>
      )}

      {/* Table */}
      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-[#1F2737] bg-[#0B0E14]/60 text-[11px] font-medium text-slate-400">
              <th className="py-2.5 px-4">市場 / 指數名稱</th>
              <th className="py-2.5 px-4 text-right">價格</th>
              <th className="py-2.5 px-4 text-right">漲跌</th>
              <th className="py-2.5 px-4 text-right">漲跌幅</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1F2737]/80 text-xs">
            {loading && !data ? (
              Array.from({ length: 8 }).map((_, idx) => (
                <tr key={idx} className="animate-pulse">
                  <td className="py-3 px-4">
                    <div className="h-3.5 w-36 bg-slate-800 rounded mb-1.5" />
                    <div className="h-2.5 w-16 bg-slate-800/70 rounded" />
                  </td>
                  <td className="py-3 px-4 text-right">
                    <div className="h-3.5 w-20 bg-slate-800 rounded ml-auto" />
                  </td>
                  <td className="py-3 px-4 text-right">
                    <div className="h-3.5 w-16 bg-slate-800 rounded ml-auto" />
                  </td>
                  <td className="py-3 px-4 text-right">
                    <div className="h-3.5 w-14 bg-slate-800 rounded ml-auto" />
                  </td>
                </tr>
              ))
            ) : items.length === 0 ? (
              <tr>
                <td
                  colSpan={4}
                  className="py-10 text-center text-xs text-slate-500"
                >
                  目前無國際指數資料
                </td>
              </tr>
            ) : (
              items.map((item) => {
                const badgeStyle =
                  COUNTRY_BADGE_STYLES[item.country] ||
                  "bg-slate-700/40 text-slate-300 border-slate-600/40";
                const colorClass = getTwColorClass(item.change_pct);

                return (
                  <tr
                    key={`${item.country}-${item.code}`}
                    className="hover:bg-[#171C28] transition-colors"
                  >
                    <td className="py-2.5 px-4">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span
                          className={`inline-flex items-center justify-center w-7 py-0.5 rounded text-[10px] font-mono font-semibold border ${badgeStyle}`}
                        >
                          {item.country}
                        </span>
                        <span className="font-medium text-slate-100">
                          {item.name}
                        </span>
                        {item.is_future && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35 font-medium">
                            期貨
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] font-mono text-slate-500 mt-0.5 pl-9">
                        {item.code}
                      </div>
                    </td>
                    <td className="py-2.5 px-4 text-right font-mono font-semibold tabular-nums text-slate-100">
                      {formatIndexPrice(item.price)}
                    </td>
                    <td
                      className={`py-2.5 px-4 text-right font-mono tabular-nums ${colorClass}`}
                    >
                      {formatSignedChange(item.change)}
                    </td>
                    <td
                      className={`py-2.5 px-4 text-right font-mono font-semibold tabular-nums ${colorClass}`}
                    >
                      {formatSignedPct(item.change_pct, 2)}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
