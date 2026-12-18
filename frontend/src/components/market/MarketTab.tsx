"use client";

import React, { useCallback, useEffect, useState } from "react";
import { MarketGlobalTab } from "@/components/market/MarketGlobalTab";
import { MarketIntradayTab } from "@/components/market/MarketIntradayTab";
import { MarketKlineTab } from "@/components/market/MarketKlineTab";
import { MarketOverviewHeader } from "@/components/market/MarketOverviewHeader";
import { MarketSectorsTab } from "@/components/market/MarketSectorsTab";
import type { DataSourceMode } from "@/lib/api";
import { getMarketOverview, getMarketTxfLive } from "@/lib/marketApi";
import type { MarketOverviewResponse } from "@/types/market";

interface MarketTabProps {
  onDataSourceChange?: (source: DataSourceMode) => void;
  onLastPolledChange?: (timeStr: string) => void;
  refreshSignal?: number;
}

type MarketSubTab = "intraday" | "kline" | "sectors" | "global";

const SUB_TABS: { id: MarketSubTab; label: string }[] = [
  { id: "intraday", label: "走勢" },
  { id: "kline", label: "K線" },
  { id: "sectors", label: "類股漲跌" },
  { id: "global", label: "國際股市" },
];

export function MarketTab({
  onDataSourceChange,
  onLastPolledChange,
  refreshSignal = 0,
}: MarketTabProps) {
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
        onLastPolledChange?.(
          new Date().toLocaleTimeString("zh-TW", {
            hour12: false,
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
          })
        );
      } catch (err) {
        onDataSourceChange?.("error");
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [onDataSourceChange, onLastPolledChange]
  );

  useEffect(() => {
    if (refreshSignal > 0) {
      fetchOverview(true);
    }
  }, [refreshSignal, fetchOverview]);

  useEffect(() => {
    fetchOverview(false);
    const timer = setInterval(() => {
      fetchOverview(true);
    }, 15000);
    return () => clearInterval(timer);
  }, [fetchOverview]);

  useEffect(() => {
    if (overview?.provider !== "yuanta") return;
    let inFlight = false;
    const timer = setInterval(async () => {
      if (typeof document !== "undefined" && document.hidden) return;
      if (inFlight) return;
      inFlight = true;
      try {
        const live = await getMarketTxfLive();
        if (live?.txf) {
          setOverview((prev) =>
            prev
              ? {
                  ...prev,
                  last_updated: live.last_updated || prev.last_updated,
                  txf: live.txf ?? prev.txf,
                }
              : prev
          );
          onLastPolledChange?.(
            new Date().toLocaleTimeString("zh-TW", {
              hour12: false,
              hour: "2-digit",
              minute: "2-digit",
              second: "2-digit",
            })
          );
        }
      } catch {
        // silent background poll
      } finally {
        inFlight = false;
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [overview?.provider]);

  return (
    <div className="space-y-4">
      <MarketOverviewHeader overview={overview} loading={loading} />

      {error && (
        <div className="px-4 py-2.5 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
          大盤概覽載入失敗：{error}
        </div>
      )}

      {/* Sub-tabs */}
      <div className="flex items-center justify-between gap-3 border-b border-white/10">
        <div className="flex items-center gap-6">
          {SUB_TABS.map((tab) => {
            const isActive = subTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setSubTab(tab.id)}
                className={`pb-2.5 text-sm font-medium transition-colors cursor-pointer -mb-px ${
                  isActive
                    ? "text-amber-300 border-b-2 border-amber-400"
                    : "text-slate-400 hover:text-slate-200 border-b-2 border-transparent"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {(() => {
          const raw = overview?.last_updated;
          if (!raw) return null;
          let clean = "";
          const d = new Date(raw);
          if (!Number.isNaN(d.getTime())) {
            const mm = String(d.getMonth() + 1).padStart(2, "0");
            const dd = String(d.getDate()).padStart(2, "0");
            const hh = String(d.getHours()).padStart(2, "0");
            const mi = String(d.getMinutes()).padStart(2, "0");
            clean = `${mm}/${dd} ${hh}:${mi} 更新`;
          } else {
            const m = raw.match(/(\d{2})-(\d{2})[T ](\d{2}:\d{2})/);
            if (m) clean = `${m[1]}/${m[2]} ${m[3]} 更新`;
          }
          return clean ? (
            <div className="pb-2 text-[11px] font-mono tabular-nums text-slate-500">
              {clean}
            </div>
          ) : null;
        })()}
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
