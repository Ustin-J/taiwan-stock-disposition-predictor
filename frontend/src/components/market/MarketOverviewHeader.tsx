"use client";

import React from "react";
import type { IndexOverviewCard, MarketOverviewResponse } from "@/types/market";

interface MarketOverviewHeaderProps {
  overview?: MarketOverviewResponse | null;
  data?: MarketOverviewResponse | null;
  loading?: boolean;
}

function getColorClasses(val: number) {
  if (val > 0) {
    return {
      text: "text-red-500",
      stroke: "#EF4444",
      fill: "rgba(239, 68, 68, 0.16)",
      badgeBg: "bg-red-500/10 border-red-500/25 text-red-400",
    };
  }
  if (val < 0) {
    return {
      text: "text-emerald-400",
      stroke: "#10B981",
      fill: "rgba(16, 185, 129, 0.16)",
      badgeBg: "bg-emerald-500/10 border-emerald-500/25 text-emerald-400",
    };
  }
  return {
    text: "text-slate-300",
    stroke: "#94A3B8",
    fill: "rgba(148, 163, 184, 0.12)",
    badgeBg: "bg-slate-700/30 border-slate-600/30 text-slate-300",
  };
}

function formatIndexNumber(val: number | null | undefined, digits = 2): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  return val.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function MiniSparkline({
  values,
  prevClose,
  stroke,
  fill,
  id,
}: {
  values: number[];
  prevClose: number;
  stroke: string;
  fill: string;
  id: string;
}) {
  const width = 128;
  const height = 42;
  const padY = 4;

  const validValues = values.filter((v) => typeof v === "number" && Number.isFinite(v));
  if (validValues.length < 2) {
    return (
      <div className="w-32 h-[42px] flex items-center justify-center text-[11px] text-slate-600 border border-dashed border-[#1F2737] rounded">
        暫無走勢
      </div>
    );
  }

  const allPoints = Number.isFinite(prevClose) && prevClose > 0 ? [...validValues, prevClose] : validValues;
  const minVal = Math.min(...allPoints);
  const maxVal = Math.max(...allPoints);
  const span = maxVal - minVal || 1;

  const toY = (v: number) =>
    height - padY - ((v - minVal) / span) * (height - padY * 2);

  const coords = validValues.map((v, i) => {
    const x = (i / (validValues.length - 1)) * width;
    const y = toY(v);
    return { x, y };
  });

  const linePath = coords
    .map((pt, idx) => `${idx === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`)
    .join(" ");

  const areaPath = `${linePath} L${width},${height} L0,${height} Z`;
  const prevY = Number.isFinite(prevClose) && prevClose > 0 ? toY(prevClose) : null;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="w-28 sm:w-32 h-[42px] shrink-0 overflow-visible"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`spark-grad-${id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={fill} stopOpacity={1} />
          <stop offset="100%" stopColor={fill} stopOpacity={0} />
        </linearGradient>
      </defs>
      {prevY !== null && (
        <line
          x1={0}
          y1={prevY}
          x2={width}
          y2={prevY}
          stroke="#475569"
          strokeWidth={1}
          strokeDasharray="2 2"
        />
      )}
      <path d={areaPath} fill={`url(#spark-grad-${id})`} />
      <path
        d={linePath}
        fill="none"
        stroke={stroke}
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function IndexMiniCard({
  card,
  id,
  subtitle,
}: {
  card: IndexOverviewCard | null;
  id: string;
  subtitle: string;
}) {
  if (!card) {
    return (
      <div className="rounded-lg bg-[#12161F] border border-[#1F2737] px-4 py-3 animate-pulse">
        <div className="h-4 w-24 bg-[#1F2737] rounded mb-2" />
        <div className="h-7 w-36 bg-[#1F2737] rounded" />
      </div>
    );
  }

  const colors = getColorClasses(card.change);
  const sign = card.change > 0 ? "+" : "";
  const pctSign = card.change_pct > 0 ? "+" : "";

  return (
    <div className="rounded-lg bg-[#12161F] border border-[#1F2737] px-4 py-3 flex items-center justify-between gap-4 hover:border-[#2C374E] transition-colors">
      <div className="min-w-0">
        <div className="flex items-center gap-2 mb-1">
          <span className="text-xs font-medium text-slate-200 tracking-wide">
            {card.name}
          </span>
          <span className="text-[10px] font-mono text-slate-500">{subtitle}</span>
        </div>
        <div className="flex items-baseline gap-2.5 flex-wrap tabular-nums">
          <span className={`text-xl sm:text-2xl font-bold tracking-tight ${colors.text}`}>
            {formatIndexNumber(card.price)}
          </span>
          <div className={`flex items-center gap-1.5 text-xs font-semibold ${colors.text}`}>
            <span>
              {card.change > 0 ? "▲" : card.change < 0 ? "▼" : ""}
              {sign}
              {formatIndexNumber(card.change)}
            </span>
            <span className={`px-1.5 py-0.5 rounded border text-[11px] ${colors.badgeBg}`}>
              {pctSign}
              {card.change_pct.toFixed(2)}%
            </span>
          </div>
        </div>
        <div className="mt-1 text-[11px] text-slate-500 tabular-nums">
          昨收 {formatIndexNumber(card.prev_close)}
        </div>
      </div>

      <MiniSparkline
        id={id}
        values={card.sparkline ?? []}
        prevClose={card.prev_close}
        stroke={colors.stroke}
        fill={colors.fill}
      />
    </div>
  );
}

export function MarketOverviewHeader({ overview, data, loading }: MarketOverviewHeaderProps) {
  const resolvedData = overview ?? data ?? null;
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-xs text-slate-400 px-0.5">
        <div className="flex items-center gap-2">
          <span className="font-medium text-slate-300">大盤即時概況</span>
          {resolvedData?.data_date && (
            <span className="font-mono text-slate-500">{resolvedData.data_date}</span>
          )}
          {resolvedData && (
            <span
              className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                resolvedData.is_market_open
                  ? "bg-red-500/10 border-red-500/30 text-red-400"
                  : "bg-slate-800/80 border-slate-700 text-slate-400"
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  resolvedData.is_market_open ? "bg-red-500 animate-pulse" : "bg-slate-500"
                }`}
              />
              {resolvedData.is_market_open ? "盤中交易" : "已收盤"}
            </span>
          )}
        </div>
        {resolvedData?.last_updated && (
          <span className="font-mono text-[11px] text-slate-500 tabular-nums">
            更新 {resolvedData.last_updated}
            {loading ? " · 同步中" : ""}
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <IndexMiniCard
          card={resolvedData?.taiex ?? null}
          id="taiex"
          subtitle="TAIEX"
        />
        <IndexMiniCard
          card={resolvedData?.txf ?? null}
          id="txf"
          subtitle="TXF"
        />
      </div>
    </div>
  );
}
