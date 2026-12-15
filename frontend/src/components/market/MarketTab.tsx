"use client";

import React, { useCallback, useEffect, useState } from "react";
import { MarketGlobalTab } from "@/components/market/MarketGlobalTab";
import { MarketIntradayTab } from "@/components/market/MarketIntradayTab";
import { MarketKlineTab } from "@/components/market/MarketKlineTab";
import { MarketOverviewHeader } from "@/components/market/MarketOverviewHeader";
import { MarketSectorsTab } from "@/components/market/MarketSectorsTab";
import type { DataSourceMode } from "@/lib/api";
import { getMarketOverview } from "@/lib/marketApi";
import type { MarketOverviewResponse } from "@/types/market";

interface MarketTabProps {
  onDataSourceChange?: (source: DataSourceMode) => void;
}

type MarketSubTab = "intraday" | "kline" | "sectors" | "global";

const SUB_TABS: { id: MarketSubTab; label: string }[] = [
  { id: "intraday", label: "走勢" },
  { id: "kline", label: "K線" },
  { id: "sectors", label: "類股漲跌" },
  { id: "global", label: "國際股市" },
];

export function MarketTab({ onDataSourceChange }: MarketTabProps) {
  const [subTab, setSubTab] = useState<MarketSubTab>("intraday");
  const [overview, setOverview] = useState<MarketOverviewResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const fetchOverview = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const res = await getMarketOverview();
        setOverview(res);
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
    fetchOverview(false);
    const timer = setInterval(() => {
      fetchOverview(true);
    }, 15000);
    return () => clearInterval(timer);
  }, [fetchOverview]);

  return (
    <div className="space-y-4">
      <MarketOverviewHeader overview={overview} loading={loading} />

      {error && (
        <div className="px-4 py-2.5 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
          大盤概覽載入失敗：{error}
        </div>
      )}

      {/* Sub-tabs */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="inline-flex items-center gap-1 bg-[#12161F] p-1 rounded-lg border border-[#1F2737]">
          {SUB_TABS.map((tab) => {
            const isActive = subTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setSubTab(tab.id)}
                className={`px-3.5 py-1.5 rounded-md text-xs font-medium transition-all cursor-pointer ${
                  isActive
                    ? "bg-amber-500/20 text-amber-400 border border-amber-500/40 shadow-sm"
                    : "text-slate-400 hover:text-slate-200 hover:bg-[#181D29] border border-transparent"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {overview?.last_updated && (
          <div className="text-[11px] font-mono tabular-nums text-slate-500">
            {overview.data_date ? `${overview.data_date} · ` : ""}
            最後更新 {overview.last_updated}
          </div>
        )}
      </div>

      {/* Active Sub-tab Content */}
      {subTab === "intraday" && (
        <MarketIntradayTab onDataSourceChange={onDataSourceChange} />
      )}
      {subTab === "kline" && (
        <MarketKlineTab onDataSourceChange={onDataSourceChange} />
      )}
      {subTab === "sectors" && (
        <MarketSectorsTab onDataSourceChange={onDataSourceChange} />
      )}
      {subTab === "global" && (
        <MarketGlobalTab onDataSourceChange={onDataSourceChange} />
      )}
    </div>
  );
}
