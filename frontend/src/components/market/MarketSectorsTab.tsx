"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, Search } from "lucide-react";
import type { DataSourceMode } from "@/lib/api";
import { formatSignedPct, getTwColorClass, isValidNumber } from "@/lib/format";
import { getMarketSectors } from "@/lib/marketApi";
import type { MarketSectorItem, MarketSectorsResponse } from "@/types/market";

interface MarketSectorsTabProps {
  onDataSourceChange?: (source: DataSourceMode) => void;
}

type SortKey = "change_pct" | "amount_billion" | "weight_pct";
type SortDir = "asc" | "desc";

function formatNumber(val: number | null | undefined, digits = 2): string {
  if (!isValidNumber(val)) return "—";
  return val.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function SortIcon({
  column,
  activeKey,
  dir,
}: {
  column: SortKey;
  activeKey: SortKey;
  dir: SortDir;
}) {
  if (column !== activeKey) {
    return <ArrowUpDown className="w-3.5 h-3.5 text-slate-600" />;
  }
  return dir === "desc" ? (
    <ArrowDown className="w-3.5 h-3.5 text-amber-400" />
  ) : (
    <ArrowUp className="w-3.5 h-3.5 text-amber-400" />
  );
}

export function MarketSectorsTab({ onDataSourceChange }: MarketSectorsTabProps) {
  const [data, setData] = useState<MarketSectorsResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState<string>("");
  const [sortKey, setSortKey] = useState<SortKey>("change_pct");
  const [sortDir, setSortDir] = useState<SortDir>("desc");

  const fetchSectors = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const res = await getMarketSectors();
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
    fetchSectors(false);
  }, [fetchSectors]);

  const isMarketOpen = data?.is_market_open ?? false;

  useEffect(() => {
    if (!isMarketOpen) return;
    const timer = setInterval(() => {
      fetchSectors(true);
    }, 15000);
    return () => clearInterval(timer);
  }, [isMarketOpen, fetchSectors]);

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((prev) => (prev === "desc" ? "asc" : "desc"));
    } else {
      setSortKey(key);
      setSortDir("desc");
    }
  };

  const filteredAndSorted = useMemo(() => {
    const items: MarketSectorItem[] = data?.items ?? [];
    const q = search.trim().toLowerCase();
    const filtered = q
      ? items.filter(
          (item) =>
            item.name.toLowerCase().includes(q) ||
            item.code.toLowerCase().includes(q)
        )
      : items;

    return [...filtered].sort((a, b) => {
      const av = a[sortKey] ?? 0;
      const bv = b[sortKey] ?? 0;
      return sortDir === "desc" ? bv - av : av - bv;
    });
  }, [data, search, sortKey, sortDir]);

  return (
    <div className="rounded-xl bg-[#12161F] border border-[#1F2737] overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-4 py-3 border-b border-[#1F2737] bg-[#151A25]">
        <div className="flex items-center gap-2.5 flex-wrap">
          <h3 className="text-sm font-semibold text-slate-100">
            上市類股漲跌統計
          </h3>
          <span className="text-[11px] font-mono tabular-nums px-2 py-0.5 rounded bg-[#0B0E14] text-slate-400 border border-[#1F2737]">
            {filteredAndSorted.length} / {data?.items?.length ?? 0} 類股
          </span>
          {data?.data_date && (
            <span className="text-[11px] font-mono text-slate-500">
              資料日期 {data.data_date}
            </span>
          )}
        </div>

        <div className="flex items-center gap-3">
          {data?.last_updated && (
            <span className="hidden md:inline text-[11px] font-mono tabular-nums text-slate-500">
              更新 {data.last_updated}
            </span>
          )}
          <div className="relative w-full sm:w-56">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜尋產業名稱或代碼..."
              className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-[#0B0E14] border border-[#1F2737] focus:border-amber-500/50 focus:outline-none text-xs text-slate-200 placeholder:text-slate-600"
            />
          </div>
        </div>
      </div>

      {error && (
        <div className="px-4 py-2.5 bg-red-500/10 border-b border-red-500/30 text-xs font-mono text-red-300">
          類股資料載入失敗：{error}
        </div>
      )}

      {/* Table */}
      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-[#1F2737] bg-[#0B0E14]/60 text-[11px] font-medium text-slate-400">
              <th className="py-2.5 px-4">產業名稱</th>
              <th className="py-2.5 px-4 text-right">
                <button
                  type="button"
                  onClick={() => handleSort("change_pct")}
                  className="inline-flex items-center justify-end gap-1 hover:text-slate-200 transition-colors cursor-pointer"
                >
                  <span>漲跌幅</span>
                  <SortIcon column="change_pct" activeKey={sortKey} dir={sortDir} />
                </button>
              </th>
              <th className="py-2.5 px-4 text-right">
                <button
                  type="button"
                  onClick={() => handleSort("amount_billion")}
                  className="inline-flex items-center justify-end gap-1 hover:text-slate-200 transition-colors cursor-pointer"
                >
                  <span>成交金額(億)</span>
                  <SortIcon
                    column="amount_billion"
                    activeKey={sortKey}
                    dir={sortDir}
                  />
                </button>
              </th>
              <th className="py-2.5 px-4 text-right">
                <button
                  type="button"
                  onClick={() => handleSort("weight_pct")}
                  className="inline-flex items-center justify-end gap-1 hover:text-slate-200 transition-colors cursor-pointer"
                >
                  <span>今日比重(%)</span>
                  <SortIcon column="weight_pct" activeKey={sortKey} dir={sortDir} />
                </button>
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1F2737]/80 text-xs">
            {loading && !data ? (
              Array.from({ length: 8 }).map((_, idx) => (
                <tr key={idx} className="animate-pulse">
                  <td className="py-3 px-4">
                    <div className="h-3.5 w-24 bg-slate-800 rounded mb-1.5" />
                    <div className="h-2.5 w-14 bg-slate-800/70 rounded" />
                  </td>
                  <td className="py-3 px-4 text-right">
                    <div className="h-3.5 w-14 bg-slate-800 rounded ml-auto" />
                  </td>
                  <td className="py-3 px-4 text-right">
                    <div className="h-3.5 w-16 bg-slate-800 rounded ml-auto" />
                  </td>
                  <td className="py-3 px-4 text-right">
                    <div className="h-3.5 w-12 bg-slate-800 rounded ml-auto" />
                  </td>
                </tr>
              ))
            ) : filteredAndSorted.length === 0 ? (
              <tr>
                <td
                  colSpan={4}
                  className="py-10 text-center text-xs text-slate-500"
                >
                  {search ? "找不到符合搜尋條件的類股" : "目前無類股資料"}
                </td>
              </tr>
            ) : (
              filteredAndSorted.map((item) => (
                <tr
                  key={item.code}
                  className="hover:bg-[#171C28] transition-colors"
                >
                  <td className="py-2.5 px-4">
                    <div className="font-medium text-slate-100">{item.name}</div>
                    <div className="text-[11px] font-mono text-slate-500 mt-0.5">
                      {item.code}
                    </div>
                  </td>
                  <td
                    className={`py-2.5 px-4 text-right font-mono font-semibold tabular-nums ${getTwColorClass(
                      item.change_pct
                    )}`}
                  >
                    {formatSignedPct(item.change_pct, 2)}
                  </td>
                  <td className="py-2.5 px-4 text-right font-mono tabular-nums text-slate-200">
                    {formatNumber(item.amount_billion, 2)}
                  </td>
                  <td className="py-2.5 px-4 text-right font-mono tabular-nums text-slate-300">
                    {isValidNumber(item.weight_pct)
                      ? `${item.weight_pct.toFixed(2)}%`
                      : "—"}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
