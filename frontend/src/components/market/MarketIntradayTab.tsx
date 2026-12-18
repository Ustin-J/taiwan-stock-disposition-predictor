"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Area,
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
import { RefreshCw } from "lucide-react";
import type { DataSourceMode } from "@/lib/api";
import { getMarketIntraday } from "@/lib/marketApi";
import type { IntradayPoint, MarketIntradayResponse } from "@/types/market";

interface MarketIntradayTabProps {
  active?: boolean;
  onDataSourceChange?: (source: DataSourceMode) => void;
}

function fmtNum(val: number | null | undefined, digits = 2): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  return val.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtUpdatedAt(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const tz = "Asia/Taipei";
    const dStr = d.toLocaleDateString("en-CA", { timeZone: tz });
    const tStr = d.toLocaleTimeString("zh-TW", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
    return `${dStr} ${tStr}`;
  } catch {
    return iso;
  }
}

const FIXED_DAY_SLOTS: string[] = (() => {
  const slots: string[] = [];
  for (let m = 8 * 60 + 45; m <= 13 * 60 + 45; m += 1) {
    const hh = String(Math.floor(m / 60)).padStart(2, "0");
    const mm = String(m % 60).padStart(2, "0");
    slots.push(`${hh}:${mm}`);
  }
  return slots;
})();

const FIXED_X_TICKS = [
  "08:45",
  "09:15",
  "09:45",
  "10:15",
  "10:45",
  "11:15",
  "11:45",
  "12:15",
  "12:45",
  "13:15",
  "13:45",
];

function fmtInt(val: number | null | undefined): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  return Math.round(val).toLocaleString("en-US");
}

function getPriceColor(val: number | null | undefined, ref: number | null | undefined): string {
  if (typeof val !== "number" || !Number.isFinite(val) || typeof ref !== "number" || !Number.isFinite(ref)) {
    return "text-slate-200";
  }
  if (val > ref) return "text-red-500";
  if (val < ref) return "text-emerald-400";
  return "text-slate-200";
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: IntradayPoint }>;
  prevClose: number;
}

function IntradayTooltip({ active, payload, prevClose }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0].payload;
  const hasTaiex = typeof pt.taiex === "number" && Number.isFinite(pt.taiex);
  const diff = hasTaiex && prevClose > 0 ? (pt.taiex as number) - prevClose : null;
  const diffPct = diff !== null && prevClose > 0 ? (diff / prevClose) * 100 : null;
  const diffColor =
    diff === null
      ? "text-slate-300"
      : diff > 0
      ? "text-red-500"
      : diff < 0
      ? "text-emerald-400"
      : "text-slate-300";

  return (
    <div className="rounded-lg bg-[#0B0E14]/95 border border-[#2A3449] px-3 py-2.5 shadow-xl text-xs tabular-nums min-w-[190px]">
      <div className="flex items-center justify-between border-b border-[#1F2737] pb-1.5 mb-1.5">
        <span className="font-mono text-slate-300 font-semibold">{pt.time}</span>
        {diff !== null && diffPct !== null && (
          <span className={`font-semibold ${diffColor}`}>
            {diff > 0 ? "+" : ""}
            {diff.toFixed(2)} ({diffPct > 0 ? "+" : ""}
            {diffPct.toFixed(2)}%)
          </span>
        )}
      </div>
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-4">
          <span className="text-slate-400">加權指數</span>
          <span className={`font-semibold ${diffColor}`}>{fmtNum(pt.taiex)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="text-slate-400">加權均價</span>
          <span className="text-slate-200">{fmtNum(pt.avg_price)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="text-slate-400">台指近月</span>
          <span className="text-amber-400 font-medium">{fmtNum(pt.txf, 0)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="text-slate-400">成交額(億)</span>
          <span className="text-sky-300">{fmtNum(pt.volume_billion)}</span>
        </div>
      </div>
    </div>
  );
}

export function MarketIntradayTab({ active = true, onDataSourceChange }: MarketIntradayTabProps) {
  const [data, setData] = useState<MarketIntradayResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [showTaiex, setShowTaiex] = useState(true);
  const [showAvg, setShowAvg] = useState(true);
  const [showTxf, setShowTxf] = useState(true);
  const [showVol, setShowVol] = useState(true);

  const fetchIntraday = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await getMarketIntraday();
      setData(res);
      setError(null);
      onDataSourceChange?.("live");
    } catch (err) {
      onDataSourceChange?.("error");
      if (!silent) {
        setError(err instanceof Error ? err.message : "無法取得分時走勢資料");
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, [onDataSourceChange]);

  useEffect(() => {
    if (!active) return;
    fetchIntraday(false);
    const timer = setInterval(() => {
      fetchIntraday(true);
    }, 15000);
    return () => clearInterval(timer);
  }, [active, fetchIntraday]);

  const rawPoints = data?.points ?? [];
  const points = useMemo(() => {
    if (rawPoints.length === 0) return [];
    const byTime = new Map<string, IntradayPoint>();
    for (const p of rawPoints) {
      if (p.time) byTime.set(p.time, p);
    }
    return FIXED_DAY_SLOTS.map((tm) => {
      const hit = byTime.get(tm);
      return (
        hit ?? {
          time: tm,
          taiex: null,
          avg_price: null,
          txf: null,
          volume_billion: null,
        }
      );
    });
  }, [rawPoints]);
  const prevClose = data?.prev_close ?? 0;

  const latestTaiex = useMemo(() => {
    for (let i = points.length - 1; i >= 0; i -= 1) {
      const v = points[i].taiex;
      if (typeof v === "number" && Number.isFinite(v)) return v;
    }
    return prevClose;
  }, [points, prevClose]);

  const isUp = prevClose > 0 ? latestTaiex >= prevClose : true;
  const taiexColor = isUp ? "#EF4444" : "#10B981";

  const { priceDomain, maxVol } = useMemo(() => {
    const vals: number[] = [];
    if (prevClose > 0) vals.push(prevClose);
    let mVol = 0;

    for (const p of points) {
      if (showTaiex && typeof p.taiex === "number" && Number.isFinite(p.taiex)) {
        vals.push(p.taiex);
      }
      if (showAvg && typeof p.avg_price === "number" && Number.isFinite(p.avg_price)) {
        vals.push(p.avg_price);
      }
      if (showTxf && typeof p.txf === "number" && Number.isFinite(p.txf)) {
        vals.push(p.txf);
      }
      if (typeof p.volume_billion === "number" && Number.isFinite(p.volume_billion)) {
        if (p.volume_billion > mVol) mVol = p.volume_billion;
      }
    }

    if (vals.length === 0) {
      return { priceDomain: [0, 100] as [number, number], maxVol: 10 };
    }

    const minV = Math.min(...vals);
    const maxV = Math.max(...vals);
    const span = Math.max(maxV - minV, prevClose * 0.002 || 10);
    const pad = span * 0.14;
    return {
      priceDomain: [Math.floor(minV - pad), Math.ceil(maxV + pad)] as [number, number],
      maxVol: mVol > 0 ? mVol : 10,
    };
  }, [points, prevClose, showTaiex, showAvg, showTxf]);

  const info = data?.info;
  const refClose = info?.prev_close ?? prevClose;

  const infoCells = [
    {
      label: "開盤",
      value: fmtNum(info?.open),
      colorClass: getPriceColor(info?.open, refClose),
    },
    {
      label: "昨收",
      value: fmtNum(info?.prev_close),
      colorClass: "text-slate-200",
    },
    {
      label: "最高",
      value: fmtNum(info?.high),
      colorClass: getPriceColor(info?.high, refClose),
    },
    {
      label: "最低",
      value: fmtNum(info?.low),
      colorClass: getPriceColor(info?.low, refClose),
    },
    {
      label: "上漲家數",
      value: fmtInt(info?.up_count),
      colorClass: "text-red-400",
    },
    {
      label: "漲停家數",
      value: fmtInt(info?.limit_up_count),
      colorClass: "text-red-500 font-semibold",
    },
    {
      label: "下跌家數",
      value: fmtInt(info?.down_count),
      colorClass: "text-emerald-400",
    },
    {
      label: "跌停家數",
      value: fmtInt(info?.limit_down_count),
      colorClass: "text-emerald-500 font-semibold",
    },
    {
      label: "成交金額(億)",
      value: fmtNum(info?.volume_billion),
      colorClass: "text-sky-300",
    },
    {
      label: "昨量(億)",
      value: fmtNum(info?.prev_volume_billion),
      colorClass: "text-slate-300",
    },
    {
      label: "委買張數(萬)",
      value: fmtNum(info?.bid_lots_10k),
      colorClass: "text-red-400",
    },
    {
      label: "委賣張數(萬)",
      value: fmtNum(info?.ask_lots_10k),
      colorClass: "text-emerald-400",
    },
  ];

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Left: Intraday Chart */}
      <div className="lg:col-span-8 rounded-lg bg-[#12161F] border border-[#1F2737] p-4 flex flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3 mb-2 border-b border-[#1F2737]">
          <div className="flex items-center gap-2.5">
            <h3 className="text-sm font-semibold text-slate-100">分時走勢</h3>
            {data?.last_updated && (
              <span className="text-[11px] font-mono text-slate-500 tabular-nums">
                {fmtUpdatedAt(data.last_updated)}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <button
              type="button"
              onClick={() => setShowTaiex((v) => !v)}
              className={`px-2 py-1 rounded border flex items-center gap-1.5 transition-colors cursor-pointer ${
                showTaiex
                  ? "bg-[#181D29] border-[#2D384F] text-slate-200"
                  : "bg-transparent border-[#1F2737] text-slate-500 opacity-60"
              }`}
            >
              <span
                className="w-2.5 h-0.5 rounded-full"
                style={{ backgroundColor: taiexColor }}
              />
              加權指數
            </button>
            <button
              type="button"
              onClick={() => setShowAvg((v) => !v)}
              className={`px-2 py-1 rounded border flex items-center gap-1.5 transition-colors cursor-pointer ${
                showAvg
                  ? "bg-[#181D29] border-[#2D384F] text-slate-200"
                  : "bg-transparent border-[#1F2737] text-slate-500 opacity-60"
              }`}
            >
              <span className="w-2.5 h-0.5 rounded-full bg-slate-300" />
              加權均價
            </button>
            <button
              type="button"
              onClick={() => setShowTxf((v) => !v)}
              className={`px-2 py-1 rounded border flex items-center gap-1.5 transition-colors cursor-pointer ${
                showTxf
                  ? "bg-[#181D29] border-[#2D384F] text-slate-200"
                  : "bg-transparent border-[#1F2737] text-slate-500 opacity-60"
              }`}
            >
              <span className="w-2.5 h-0.5 rounded-full bg-amber-400" />
              台指近月
            </button>
            <button
              type="button"
              onClick={() => setShowVol((v) => !v)}
              className={`px-2 py-1 rounded border flex items-center gap-1.5 transition-colors cursor-pointer ${
                showVol
                  ? "bg-[#181D29] border-[#2D384F] text-slate-200"
                  : "bg-transparent border-[#1F2737] text-slate-500 opacity-60"
              }`}
            >
              <span className="w-2 h-2 rounded-xs bg-sky-500/70" />
              成交量
            </button>
            <button
              type="button"
              onClick={() => fetchIntraday(false)}
              title="立即更新"
              className="p-1.5 rounded border border-[#1F2737] text-slate-400 hover:text-slate-200 hover:border-[#2D384F] transition-colors cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            </button>
          </div>
        </div>

        {error && !data ? (
          <div className="h-[360px] flex flex-col items-center justify-center text-sm text-rose-400 gap-2">
            <span>{error}</span>
            <button
              type="button"
              onClick={() => fetchIntraday(false)}
              className="px-3 py-1.5 rounded bg-[#181D29] border border-[#2A3449] text-slate-200 text-xs hover:bg-[#1F2737] cursor-pointer"
            >
              重試
            </button>
          </div>
        ) : points.length === 0 ? (
          <div className="h-[360px] flex items-center justify-center text-sm text-slate-500">
            {loading ? "載入分時走勢中..." : "暫無分時資料"}
          </div>
        ) : (
          <div className="h-[360px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart
                data={points}
                margin={{ top: 10, right: 8, left: 0, bottom: 0 }}
              >
                <defs>
                  <linearGradient id="taiexIntradayGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={taiexColor} stopOpacity={0.28} />
                    <stop offset="95%" stopColor={taiexColor} stopOpacity={0.0} />
                  </linearGradient>
                </defs>
                <CartesianGrid
                  stroke="#1F2737"
                  strokeDasharray="3 3"
                  vertical={true}
                  horizontal={true}
                />
                <XAxis
                  dataKey="time"
                  ticks={FIXED_X_TICKS}
                  stroke="#475569"
                  tick={{ fill: "#94A3B8", fontSize: 11 }}
                  tickLine={false}
                />
                <YAxis
                  yAxisId="price"
                  orientation="right"
                  domain={priceDomain}
                  stroke="#475569"
                  tick={{ fill: "#94A3B8", fontSize: 11 }}
                  tickLine={false}
                  width={62}
                  tickFormatter={(v: number) => v.toLocaleString("en-US")}
                />
                <YAxis
                  yAxisId="vol"
                  orientation="left"
                  domain={[0, maxVol * 4.2]}
                  hide
                />
                <Tooltip
                  content={<IntradayTooltip prevClose={prevClose} />}
                  cursor={{ stroke: "#64748B", strokeDasharray: "3 3" }}
                />
                {prevClose > 0 && (
                  <ReferenceLine
                    yAxisId="price"
                    y={prevClose}
                    stroke="#64748B"
                    strokeDasharray="4 4"
                    label={{
                      value: `昨收 ${prevClose.toLocaleString("en-US")}`,
                      position: "insideTopLeft",
                      fill: "#94A3B8",
                      fontSize: 11,
                    }}
                  />
                )}
                {showVol && (
                  <Bar
                    yAxisId="vol"
                    dataKey="volume_billion"
                    fill="#38BDF8"
                    fillOpacity={0.32}
                    barSize={2}
                    isAnimationActive={false}
                  />
                )}
                {showTaiex && (
                  <Area
                    yAxisId="price"
                    type="monotone"
                    dataKey="taiex"
                    stroke={taiexColor}
                    strokeWidth={1.8}
                    fill="url(#taiexIntradayGrad)"
                    connectNulls
                    dot={false}
                    isAnimationActive={false}
                  />
                )}
                {showAvg && (
                  <Line
                    yAxisId="price"
                    type="monotone"
                    dataKey="avg_price"
                    stroke="#CBD5E1"
                    strokeWidth={1.2}
                    connectNulls
                    dot={false}
                    isAnimationActive={false}
                  />
                )}
                {showTxf && (
                  <Line
                    yAxisId="price"
                    type="monotone"
                    dataKey="txf"
                    stroke="#FACC15"
                    strokeWidth={1.5}
                    connectNulls
                    dot={false}
                    isAnimationActive={false}
                  />
                )}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>

      {/* Right: 4x3 Realtime Info Grid */}
      <div className="lg:col-span-4 rounded-lg bg-[#12161F] border border-[#1F2737] p-4 flex flex-col">
        <div className="flex items-center justify-between pb-3 mb-3 border-b border-[#1F2737]">
          <h3 className="text-sm font-semibold text-slate-100">即時資訊</h3>
          {data?.data_date && (
            <span className="text-[11px] font-mono text-slate-500">
              {data.data_date}
            </span>
          )}
        </div>

        <div className="grid grid-cols-3 gap-2.5 flex-1 content-start">
          {infoCells.map((cell) => (
            <div
              key={cell.label}
              className="rounded-md bg-[#0B0E14] border border-[#1F2737] px-3 py-2.5 flex flex-col justify-between"
            >
              <span className="text-[11px] text-slate-400 mb-1 truncate">
                {cell.label}
              </span>
              <span className={`text-sm font-semibold tabular-nums ${cell.colorClass}`}>
                {cell.value}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
