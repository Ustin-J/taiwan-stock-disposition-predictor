"use client";

import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getStockAttentionMonitor } from "@/lib/stockApi";
import type {
  MonitoringDayProgress,
  StockAttentionMonitorResponse,
  StockClauseStatus,
} from "@/types/stock";

interface StockAttentionMonitorTabProps {
  stockId: string;
}

const CLAUSE_BADGE_MAP: Record<
  StockClauseStatus["status"],
  { label: string; badgeClass: string; cardBorder: string }
> = {
  safe: {
    label: "未觸發",
    badgeClass: "bg-slate-700/50 text-slate-300 border-slate-600/50",
    cardBorder: "border-[#1F2737]",
  },
  warning: {
    label: "聽牌警戒",
    badgeClass: "bg-amber-500/15 text-amber-300 border-amber-500/40",
    cardBorder: "border-amber-500/35",
  },
  triggered: {
    label: "已觸發",
    badgeClass: "bg-red-500/15 text-red-300 border-red-500/40",
    cardBorder: "border-red-500/40",
  },
};

function ProgressRow({
  label,
  progress,
}: {
  label: string;
  progress: MonitoringDayProgress;
}) {
  const target = Math.max(1, progress.target || 1);
  const current = Math.max(0, progress.current || 0);
  const pct = Math.min(100, (current / target) * 100);
  const isNearOrFull = current >= target;

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="text-slate-300 font-medium">{label}</span>
        <span
          className={`font-mono tabular-nums font-semibold ${
            isNearOrFull ? "text-amber-300" : "text-slate-200"
          }`}
        >
          {current} / {target} 日
        </span>
      </div>
      <div className="h-2.5 w-full rounded-full bg-[#0B0E14] border border-[#1F2737] overflow-hidden">
        <div
          className="h-full rounded-full bg-gradient-to-r from-amber-500 to-orange-500 transition-all duration-300"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export function StockAttentionMonitorTab({ stockId }: StockAttentionMonitorTabProps) {
  const [data, setData] = useState<StockAttentionMonitorResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const fetchMonitor = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getStockAttentionMonitor(stockId);
      setData(res.data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "無法取得注意股監控資料");
    } finally {
      setLoading(false);
    }
  }, [stockId]);

  useEffect(() => {
    fetchMonitor();
  }, [fetchMonitor]);

  if (loading && !data) {
    return (
      <div className="rounded-xl bg-[#131722] border border-[#1F2737] p-8 text-center text-xs font-mono text-slate-400">
        載入注意交易資訊監控中...
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="rounded-xl bg-[#131722] border border-red-500/30 p-6 text-center space-y-3">
        <p className="text-xs font-mono text-red-400">{error}</p>
        <button
          type="button"
          onClick={fetchMonitor}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1F2737] hover:bg-[#2A3449] text-xs text-slate-200 transition-colors"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          重新載入
        </button>
      </div>
    );
  }

  if (!data) return null;

  const days = data.monitoring_days;
  const clauses = [...(data.clauses ?? [])].sort((a, b) => a.clause_no - b.clause_no);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Left (4 cols): 監控天數 */}
      <div className="lg:col-span-4 rounded-xl bg-[#131722] border border-[#1F2737] p-4 flex flex-col gap-4 h-fit">
        <div className="flex items-center justify-between border-b border-[#1F2737] pb-3">
          <h3 className="text-sm font-semibold text-slate-100">監控天數</h3>
          {data.data_date && (
            <span className="text-[11px] font-mono text-slate-400">{data.data_date}</span>
          )}
        </div>

        <div className="space-y-4">
          <ProgressRow label="連續3日(第一款)" progress={days.consecutive_clause1} />
          <ProgressRow label="連續5日" progress={days.consecutive_5d} />
          <ProgressRow label="10日內" progress={days.within_10d} />
          <ProgressRow label="30日內" progress={days.within_30d} />
        </div>

        <p className="text-[11px] text-slate-500 leading-relaxed pt-2 border-t border-[#1F2737]">
          依證交所／櫃買中心公布注意交易資訊累計達標條件追蹤：連續3日第一款、連續5日、10日內達6次或30日內達12次將進入處置。
        </p>
      </div>

      {/* Right (8 cols): 八款條款 */}
      <div className="lg:col-span-8 rounded-xl bg-[#131722] border border-[#1F2737] p-4">
        <div className="flex items-center justify-between border-b border-[#1F2737] pb-3 mb-3">
          <h3 className="text-sm font-semibold text-slate-100">注意條款（第一～八款 ＋ 第十三款當沖）</h3>
          <span className="text-[11px] text-slate-400">
            即時風險與近期觸發紀錄
          </span>
        </div>

        <div className="space-y-2.5">
          {clauses.map((clause) => {
            const style = CLAUSE_BADGE_MAP[clause.status] ?? CLAUSE_BADGE_MAP.safe;
            const badgeText = clause.status_label || style.label;
            const detailText =
              clause.detail_text && clause.detail_text.trim().length > 0
                ? clause.detail_text
                : clause.status === "safe"
                ? "暫無風險"
                : "—";

            return (
              <div
                key={clause.clause_no}
                className={`rounded-lg bg-[#0E121B] border ${style.cardBorder} p-3.5 transition-colors`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-slate-100">
                      {clause.title}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    {clause.last_triggered_date && (
                      <span className="text-[11px] font-mono text-slate-400">
                        最近觸發：{clause.last_triggered_date}
                      </span>
                    )}
                    <span
                      className={`inline-flex items-center px-2 py-0.5 rounded border text-[11px] font-semibold ${style.badgeClass}`}
                    >
                      {badgeText}
                    </span>
                  </div>
                </div>
                <p
                  className={`text-xs leading-relaxed ${
                    clause.status === "safe" ? "text-slate-400" : "text-slate-200"
                  }`}
                >
                  {detailText}
                </p>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
