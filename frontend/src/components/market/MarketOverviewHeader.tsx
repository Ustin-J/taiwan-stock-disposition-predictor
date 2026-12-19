"use client";

import React, { useId } from "react";
import { IndexOverviewCard, MarketOverviewResponse } from "@/types/market";

interface MarketOverviewHeaderProps {
  overview: MarketOverviewResponse | null;
  loading?: boolean;
}

function getDirectionalStyle(change: number | null | undefined) {
  if (change == null || change === 0) {
    return {
      text: "text-slate-200",
      subText: "text-slate-400",
      stroke: "#94a3b8",
      gradStart: "rgba(148, 163, 184, 0.28)",
      cardBg: "bg-gradient-to-br from-[#161a23] to-[#11141b]",
    };
  }
  if (change > 0) {
    return {
      text: "text-[#ef4444]",
      subText: "text-[#f87171]",
      stroke: "#ef4444",
      gradStart: "rgba(239, 68, 68, 0.30)",
      cardBg: "bg-gradient-to-br from-[#231114] to-[#151112]",
    };
  }
  return {
    text: "text-[#22c55e]",
    subText: "text-[#4ade80]",
    stroke: "#22c55e",
    gradStart: "rgba(34, 197, 94, 0.30)",
    cardBg: "bg-gradient-to-br from-[#0e1e17] to-[#111513]",
  };
}

function MiniSparkline({
  points,
  prevClose,
  stroke,
  gradStart,
}: {
  points: number[];
  prevClose?: number | null;
  stroke: string;
  gradStart: string;
}) {
  const gradId = useId();
  const width = 104;
  const height = 40;
  const padY = 3;

  const validPoints = (points || []).filter((v) => Number.isFinite(v) && v > 0);
  if (validPoints.length < 3) {
    return (
      <div className="w-[104px] h-[40px] flex items-center justify-end text-[11px] text-slate-500/80 tracking-tight select-none shrink-0">
        尚無分時資料
      </div>
    );
  }

  const refVal = prevClose && Number.isFinite(prevClose) && prevClose > 0 ? prevClose : null;
  const rawMin = refVal !== null ? Math.min(refVal, ...validPoints) : Math.min(...validPoints);
  const rawMax = refVal !== null ? Math.max(refVal, ...validPoints) : Math.max(...validPoints);
  const rawSpan = rawMax - rawMin || 1;
  const min = rawMin - rawSpan * 0.05;
  const max = rawMax + rawSpan * 0.05;
  const span = max - min || 1;

  const coords = validPoints.map((val, idx) => {
    const x = (idx / (validPoints.length - 1)) * width;
    const y = padY + (1 - (val - min) / span) * (height - padY * 2);
    return { x, y };
  });

  const refY =
    refVal !== null
      ? padY + (1 - (refVal - min) / span) * (height - padY * 2)
      : null;

  const linePath = coords
    .map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`)
    .join(" ");

  const areaPath = `${linePath} L${width},${height} L0,${height} Z`;

  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className="overflow-visible shrink-0"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={gradStart} />
          <stop offset="100%" stopColor="rgba(0,0,0,0)" />
        </linearGradient>
      </defs>
      <path d={areaPath} fill={`url(#${gradId})`} />
      {refY !== null && (
        <line
          x1={0}
          y1={refY.toFixed(1)}
          x2={width}
          y2={refY.toFixed(1)}
          stroke="rgba(148,163,184,0.5)"
          strokeDasharray="2 2"
          strokeWidth="1"
        />
      )}
      <path
        d={linePath}
        fill="none"
        stroke={stroke}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function IndexMiniCard({
  card,
  fallbackName,
  decimals,
}: {
  card: IndexOverviewCard | null | undefined;
  fallbackName: string;
  decimals: number;
}) {
  const style = getDirectionalStyle(card?.change);
  const priceText =
    card?.price != null
      ? card.price.toLocaleString("en-US", {
          minimumFractionDigits: decimals,
          maximumFractionDigits: decimals,
        })
      : "—";

  const changeText =
    card?.change != null
      ? `${card.change > 0 ? "+" : ""}${card.change.toFixed(2)}`
      : "—";
  const pctText =
    card?.change_pct != null
      ? `${card.change_pct > 0 ? "+" : ""}${card.change_pct.toFixed(2)}%`
      : "—";

  return (
    <div
      className={`w-full sm:w-[315px] rounded-xl border border-white/[0.06] ${style.cardBg} px-4 py-3 flex items-center justify-between gap-3`}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 mb-1">
          <span className="text-[12px] font-medium text-slate-300 truncate">
            {card?.name || fallbackName}
          </span>
          {card?.session_label && (
            <span
              className={`shrink-0 inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                card.session_label.includes("即時")
                  ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                  : "bg-slate-500/15 text-slate-300 border-slate-500/30"
              }`}
              title={card.contract_code ? `合約: ${card.contract_code}` : undefined}
            >
              {card.session_label.includes("即時") && (
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
              )}
              {card.session_label}
              {card.contract_code ? ` ${card.contract_code}` : ""}
            </span>
          )}
        </div>
        <div className="flex items-baseline gap-2 flex-wrap tabular-nums">
          <span className={`text-[21px] font-bold leading-none tracking-tight ${style.text}`}>
            {priceText}
          </span>
          <span className={`text-[12px] font-medium leading-none ${style.subText}`}>
            {changeText}
          </span>
          <span className={`text-[12px] font-medium leading-none ${style.subText}`}>
            {pctText}
          </span>
        </div>
      </div>

      <MiniSparkline
        points={card?.sparkline ?? []}
        prevClose={card?.prev_close}
        stroke={style.stroke}
        gradStart={style.gradStart}
      />
    </div>
  );
}

export function MarketOverviewHeader({
  overview,
  loading,
}: MarketOverviewHeaderProps) {
  if (!overview && loading) {
    return (
      <div className="flex flex-wrap gap-3">
        {[0, 1].map((i) => (
          <div
            key={i}
            className="w-full sm:w-[315px] h-[68px] rounded-xl border border-white/[0.06] bg-[#12161F] animate-pulse"
          />
        ))}
      </div>
    );
  }

  return (
    <div className="flex flex-wrap gap-3">
      <IndexMiniCard
        card={overview?.taiex}
        fallbackName="加權指數"
        decimals={2}
      />
      <IndexMiniCard
        card={overview?.txf}
        fallbackName="台指近月"
        decimals={0}
      />
    </div>
  );
}

export default MarketOverviewHeader;
