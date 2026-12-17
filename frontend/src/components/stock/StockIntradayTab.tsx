"use client";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getStockIntraday } from "@/lib/stockApi";
import { formatPrice, isValidNumber } from "@/lib/format";
import type { OrderbookLevel, StockIntradayPoint, StockIntradayResponse } from "@/types/stock";

interface StockIntradayTabProps {
  stockId: string;
  initialData?: StockIntradayResponse | null;
  onDataUpdate?: (data: StockIntradayResponse) => void;
}

const SESSION_START_MIN = 9 * 60; // 09:00
const SESSION_END_MIN = 13 * 60 + 30; // 13:30
const TOTAL_SESSION_MIN = SESSION_END_MIN - SESSION_START_MIN; // 270 mins

const TIME_TICKS = ["09:00", "10:00", "11:00", "12:00", "13:00", "13:30"];

function parseTimeToMinutes(timeStr: string): number | null {
  const m = /^(\d{1,2}):(\d{2})/.exec(timeStr.trim());
  if (!m) return null;
  const hh = Number(m[1]);
  const mm = Number(m[2]);
  if (!Number.isFinite(hh) || !Number.isFinite(mm)) return null;
  return hh * 60 + mm;
}

function formatInt(val: number | null | undefined): string {
  if (!isValidNumber(val)) return "—";
  return Math.round(val).toLocaleString("en-US");
}

function getPriceTextColor(price: number | null | undefined, prevClose: number): string {
  if (!isValidNumber(price) || !isValidNumber(prevClose) || prevClose <= 0) {
    return "text-slate-200";
  }
  if (price > prevClose) return "text-red-500";
  if (price < prevClose) return "text-emerald-400";
  return "text-slate-200";
}

export function StockIntradayTab({
  stockId,
  initialData = null,
  onDataUpdate,
}: StockIntradayTabProps) {
  const [data, setData] = useState<StockIntradayResponse | null>(initialData);
  const [loading, setLoading] = useState<boolean>(!initialData);
  const [error, setError] = useState<string | null>(null);
  const [limitLock, setLimitLock] = useState<boolean>(true);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const svgRef = useRef<SVGSVGElement | null>(null);
  const uid = useId().replace(/:/g, "");
  const aboveClipId = `above-clip-${uid}`;
  const belowClipId = `below-clip-${uid}`;
  const redGradId = `red-grad-${uid}`;
  const greenGradId = `green-grad-${uid}`;

  useEffect(() => {
    if (initialData && initialData.stock_id === stockId) {
      setData(initialData);
      setLoading(false);
    }
  }, [initialData, stockId]);

  const fetchIntraday = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const res = await getStockIntraday(stockId);
        setData(res.data);
        setError(null);
        onDataUpdate?.(res.data);
      } catch (err) {
        if (!silent) {
          setError(err instanceof Error ? err.message : "無法取得個股即時走勢");
        }
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [stockId, onDataUpdate]
  );

  useEffect(() => {
    setHoverIdx(null);
    setLimitLock(true);
    fetchIntraday(Boolean(initialData && initialData.stock_id === stockId));
  }, [stockId, fetchIntraday]);

  // Silent 15s polling during market hours
  useEffect(() => {
    if (!data?.is_market_open) return;
    const intervalMs = data.provider === "yuanta" ? 1000 : 15000;
    const timer = setInterval(() => {
      if (!document.hidden) {
        fetchIntraday(true);
      }
    }, intervalMs);
    const handleVisibility = () => {
      if (!document.hidden) {
        fetchIntraday(true);
      }
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [data?.is_market_open, data?.provider, fetchIntraday]);

  const hasValidLimits =
    isValidNumber(data?.limit_up) &&
    isValidNumber(data?.limit_down) &&
    (data?.limit_up as number) > (data?.limit_down as number);

  // Chart geometry constants
  const W = 800;
  const H = 370;
  const PAD_L = 58;
  const PAD_R = 16;
  const PAD_T = 18;
  const PRICE_BOTTOM = 248;
  const VOL_TOP = 268;
  const VOL_BOTTOM = 342;
  const CHART_W = W - PAD_L - PAD_R;
  const PRICE_H = PRICE_BOTTOM - PAD_T;
  const VOL_H = VOL_BOTTOM - VOL_TOP;

  const prevClose = data?.prev_close ?? 0;
  const points = data?.points ?? [];

  const { minY, maxY, maxVol, plottedPoints } = useMemo(() => {
    const validPrices: number[] = [];
    let maxV = 0;

    if (isValidNumber(prevClose) && prevClose > 0) {
      validPrices.push(prevClose);
    }

    const mapped = points.map((pt) => {
      const mins = parseTimeToMinutes(pt.time);
      const clampedMin =
        mins === null
          ? 0
          : Math.max(0, Math.min(TOTAL_SESSION_MIN, mins - SESSION_START_MIN));
      const x = PAD_L + (clampedMin / TOTAL_SESSION_MIN) * CHART_W;

      if (isValidNumber(pt.price)) validPrices.push(pt.price);
      if (isValidNumber(pt.avg_price)) validPrices.push(pt.avg_price);
      if (isValidNumber(pt.volume_lots) && pt.volume_lots > maxV) {
        maxV = pt.volume_lots;
      }
      return { ...pt, x };
    });

    let lo: number;
    let hi: number;

    if (limitLock && hasValidLimits) {
      lo = data!.limit_down as number;
      hi = data!.limit_up as number;
    } else if (validPrices.length > 0) {
      const rawMin = Math.min(...validPrices);
      const rawMax = Math.max(...validPrices);
      const spread = rawMax - rawMin;
      const pad = spread > 0 ? spread * 0.12 : Math.max(rawMax * 0.02, 0.5);
      lo = Math.max(0, rawMin - pad);
      hi = rawMax + pad;
      if (hasValidLimits) {
        lo = Math.max(data!.limit_down as number, lo);
        hi = Math.min(data!.limit_up as number, hi);
      }
      if (hi <= lo) {
        lo = hasValidLimits ? (data!.limit_down as number) : Math.max(0, prevClose * 0.98);
        hi = hasValidLimits ? (data!.limit_up as number) : (prevClose * 1.02 || 100);
      }
    } else {
      lo = 0;
      hi = 100;
    }

    return {
      minY: lo,
      maxY: hi,
      maxVol: maxV > 0 ? maxV : 1,
      plottedPoints: mapped,
    };
  }, [points, prevClose, limitLock, hasValidLimits, data, CHART_W]);

  const yFromPrice = useCallback(
    (price: number): number => {
      const ratio = (price - minY) / (maxY - minY || 1);
      const clamped = Math.max(0, Math.min(1, ratio));
      return PRICE_BOTTOM - clamped * PRICE_H;
    },
    [minY, maxY, PRICE_BOTTOM, PRICE_H]
  );

  const prevCloseY = useMemo(() => {
    if (!isValidNumber(prevClose) || prevClose <= 0) return PRICE_BOTTOM;
    return yFromPrice(prevClose);
  }, [prevClose, yFromPrice, PRICE_BOTTOM]);

  const { priceLinePath, priceAreaPath, avgLinePath } = useMemo(() => {
    const priceCoords: Array<{ x: number; y: number }> = [];
    const avgCoords: Array<{ x: number; y: number }> = [];

    for (const pt of plottedPoints) {
      if (isValidNumber(pt.price)) {
        priceCoords.push({ x: pt.x, y: yFromPrice(pt.price) });
      }
      if (isValidNumber(pt.avg_price)) {
        avgCoords.push({ x: pt.x, y: yFromPrice(pt.avg_price) });
      }
    }

    const line =
      priceCoords.length > 0
        ? priceCoords
            .map((c, idx) => `${idx === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`)
            .join(" ")
        : "";

    const area =
      priceCoords.length > 1
        ? `${line} L${priceCoords[priceCoords.length - 1].x.toFixed(1)},${prevCloseY.toFixed(
            1
          )} L${priceCoords[0].x.toFixed(1)},${prevCloseY.toFixed(1)} Z`
        : "";

    const avg =
      avgCoords.length > 0
        ? avgCoords
            .map((c, idx) => `${idx === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`)
            .join(" ")
        : "";

    return { priceLinePath: line, priceAreaPath: area, avgLinePath: avg };
  }, [plottedPoints, yFromPrice, prevCloseY]);

  const yTicks = useMemo(() => {
    const count = 4;
    const ticks: number[] = [];
    for (let i = 0; i <= count; i += 1) {
      ticks.push(minY + ((maxY - minY) * i) / count);
    }
    return ticks;
  }, [minY, maxY]);

  const handleMouseMove = useCallback(
    (e: React.MouseEvent<SVGSVGElement>) => {
      if (!svgRef.current || plottedPoints.length === 0) return;
      const rect = svgRef.current.getBoundingClientRect();
      if (rect.width <= 0) return;
      const svgX = ((e.clientX - rect.left) / rect.width) * W;
      if (svgX < PAD_L || svgX > W - PAD_R) {
        setHoverIdx(null);
        return;
      }

      let bestIdx = -1;
      let bestDist = Infinity;
      for (let i = 0; i < plottedPoints.length; i += 1) {
        const pt = plottedPoints[i];
        if (!isValidNumber(pt.price)) continue;
        const d = Math.abs(pt.x - svgX);
        if (d < bestDist) {
          bestDist = d;
          bestIdx = i;
        }
      }
      setHoverIdx(bestIdx >= 0 ? bestIdx : null);
    },
    [plottedPoints]
  );

  const hoverPoint: (StockIntradayPoint & { x: number }) | null =
    hoverIdx !== null && plottedPoints[hoverIdx] ? plottedPoints[hoverIdx] : null;

  // Orderbook calculations
  const bids: OrderbookLevel[] = useMemo(() => {
    const raw = data?.orderbook?.bids ?? [];
    return Array.from({ length: 5 }, (_, i) => raw[i] ?? { price: null, volume: null });
  }, [data?.orderbook?.bids]);

  const asks: OrderbookLevel[] = useMemo(() => {
    const raw = data?.orderbook?.asks ?? [];
    return Array.from({ length: 5 }, (_, i) => raw[i] ?? { price: null, volume: null });
  }, [data?.orderbook?.asks]);

  const maxOrderbookVol = useMemo(() => {
    let m = 0;
    for (const b of bids) {
      if (isValidNumber(b.volume) && b.volume > m) m = b.volume;
    }
    for (const a of asks) {
      if (isValidNumber(a.volume) && a.volume > m) m = a.volume;
    }
    return m > 0 ? m : 1;
  }, [bids, asks]);

  const ratioDisplay = useMemo(() => {
    if (isValidNumber(data?.inner_pct) && isValidNumber(data?.outer_pct)) {
      const inner = Math.max(0, Math.min(100, data!.inner_pct as number));
      const outer = Math.max(0, Math.min(100, data!.outer_pct as number));
      return {
        leftLabel: `外盤 ${outer.toFixed(1)}%`,
        rightLabel: `內盤 ${inner.toFixed(1)}%`,
        leftPct: outer,
        rightPct: inner,
      };
    }
    const bidSum = bids.reduce((acc, b) => acc + (isValidNumber(b.volume) ? b.volume : 0), 0);
    const askSum = asks.reduce((acc, a) => acc + (isValidNumber(a.volume) ? a.volume : 0), 0);
    const total = bidSum + askSum;
    const bidPct = total > 0 ? (bidSum / total) * 100 : 50;
    const askPct = total > 0 ? (askSum / total) * 100 : 50;
    return {
      leftLabel: `委買總量 ${bidSum.toLocaleString("en-US")} 張 (${bidPct.toFixed(1)}%)`,
      rightLabel: `委賣總量 ${askSum.toLocaleString("en-US")} 張 (${askPct.toFixed(1)}%)`,
      leftPct: bidPct,
      rightPct: askPct,
    };
  }, [data, bids, asks]);

  const highLowDiff = useMemo(() => {
    if (isValidNumber(data?.high_low_diff)) return data!.high_low_diff as number;
    if (isValidNumber(data?.high) && isValidNumber(data?.low)) {
      return (data!.high as number) - (data!.low as number);
    }
    return null;
  }, [data]);

  const amplitudePct = useMemo(() => {
    if (isValidNumber(data?.amplitude_pct)) return data!.amplitude_pct as number;
    if (isValidNumber(highLowDiff) && isValidNumber(prevClose) && prevClose > 0) {
      return (highLowDiff / prevClose) * 100;
    }
    return null;
  }, [data, highLowDiff, prevClose]);

  if (loading && !data) {
    return (
      <div className="rounded-xl bg-[#131722] border border-[#1F2737] p-8 text-center text-xs font-mono text-slate-400">
        載入個股即時走勢與五檔報價中...
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="rounded-xl bg-[#131722] border border-red-500/30 p-6 text-center space-y-3">
        <p className="text-xs font-mono text-red-400">{error}</p>
        <button
          type="button"
          onClick={() => fetchIntraday(false)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1F2737] hover:bg-[#2A3449] text-xs text-slate-200 transition-colors"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          重新載入
        </button>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Left: 個股走勢 */}
      <div className="lg:col-span-8 rounded-xl bg-[#131722] border border-[#1F2737] p-4 flex flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-3">
            <h3 className="text-sm font-semibold text-slate-100">個股走勢</h3>
            {data?.data_date && (
              <span className="text-[11px] font-mono text-slate-400">
                {data.data_date} {data.is_market_open ? "· 盤中即時" : "· 已收盤"}
              </span>
            )}
            {data?.is_market_open && data?.is_delayed && data?.last_point_time && (
              <span className="px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/35 text-[10px] font-mono text-amber-300">
                分時延遲至 {data.last_point_time}（免費源）
              </span>
            )}
          </div>

          <div className="flex items-center gap-3">
            <div className="hidden sm:flex items-center gap-3 text-[11px] text-slate-400">
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-0.5 bg-red-500 inline-block" />
                平盤上
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-0.5 bg-emerald-400 inline-block" />
                平盤下
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-0.5 bg-slate-100 inline-block" />
                均價
              </span>
            </div>

            <button
              type="button"
              disabled={!hasValidLimits}
              onClick={() => setLimitLock((v) => !v)}
              title={
                hasValidLimits
                  ? `鎖定漲跌停座標 (${formatPrice(data?.limit_down)} ~ ${formatPrice(
                      data?.limit_up
                    )})`
                  : "無漲跌停價資料"
              }
              className={`px-2.5 py-1 rounded-md text-xs font-medium border transition-colors ${
                limitLock
                  ? "bg-amber-500/20 text-amber-300 border-amber-500/50"
                  : "bg-[#1A202E] text-slate-300 border-[#2A3449] hover:bg-[#232B3D]"
              } disabled:opacity-40 disabled:cursor-not-allowed`}
            >
              漲跌停
            </button>
          </div>
        </div>

        <div className="relative w-full">
          {plottedPoints.length === 0 ? (
            <div className="h-[320px] flex items-center justify-center text-xs font-mono text-slate-500 border border-dashed border-[#1F2737] rounded-lg">
              暫無分時走勢資料
            </div>
          ) : (
            <>
              <svg
                ref={svgRef}
                viewBox={`0 0 ${W} ${H}`}
                className="w-full h-auto select-none cursor-crosshair"
                onMouseMove={handleMouseMove}
                onMouseLeave={() => setHoverIdx(null)}
              >
                <defs>
                  <linearGradient id={redGradId} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#EF4444" stopOpacity="0.35" />
                    <stop offset="100%" stopColor="#EF4444" stopOpacity="0.03" />
                  </linearGradient>
                  <linearGradient id={greenGradId} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#10B981" stopOpacity="0.03" />
                    <stop offset="100%" stopColor="#10B981" stopOpacity="0.35" />
                  </linearGradient>
                  <clipPath id={aboveClipId}>
                    <rect
                      x={PAD_L}
                      y={PAD_T}
                      width={CHART_W}
                      height={Math.max(0, prevCloseY - PAD_T)}
                    />
                  </clipPath>
                  <clipPath id={belowClipId}>
                    <rect
                      x={PAD_L}
                      y={prevCloseY}
                      width={CHART_W}
                      height={Math.max(0, PRICE_BOTTOM - prevCloseY)}
                    />
                  </clipPath>
                </defs>

                {/* Horizontal price grid + Y-axis labels */}
                {yTicks.map((val, idx) => {
                  const y = yFromPrice(val);
                  return (
                    <g key={idx}>
                      <line
                        x1={PAD_L}
                        y1={y}
                        x2={W - PAD_R}
                        y2={y}
                        stroke="#1E2636"
                        strokeWidth="1"
                      />
                      <text
                        x={PAD_L - 8}
                        y={y + 3.5}
                        textAnchor="end"
                        className="fill-slate-400 text-[10px] font-mono tabular-nums"
                      >
                        {formatPrice(val)}
                      </text>
                    </g>
                  );
                })}

                {/* Vertical time grid + X-axis labels */}
                {TIME_TICKS.map((tick) => {
                  const mins = parseTimeToMinutes(tick) ?? SESSION_START_MIN;
                  const x = PAD_L + ((mins - SESSION_START_MIN) / TOTAL_SESSION_MIN) * CHART_W;
                  return (
                    <g key={tick}>
                      <line
                        x1={x}
                        y1={PAD_T}
                        x2={x}
                        y2={VOL_BOTTOM}
                        stroke="#1A2130"
                        strokeWidth="1"
                      />
                      <text
                        x={x}
                        y={H - 8}
                        textAnchor="middle"
                        className="fill-slate-400 text-[10px] font-mono tabular-nums"
                      >
                        {tick}
                      </text>
                    </g>
                  );
                })}

                {/* Area fills split at prevCloseY */}
                {priceAreaPath && (
                  <>
                    <path
                      d={priceAreaPath}
                      fill={`url(#${redGradId})`}
                      clipPath={`url(#${aboveClipId})`}
                    />
                    <path
                      d={priceAreaPath}
                      fill={`url(#${greenGradId})`}
                      clipPath={`url(#${belowClipId})`}
                    />
                  </>
                )}

                {/* Prev close dashed reference line */}
                {isValidNumber(prevClose) && prevClose > 0 && (
                  <g>
                    <line
                      x1={PAD_L}
                      y1={prevCloseY}
                      x2={W - PAD_R}
                      y2={prevCloseY}
                      stroke="#64748B"
                      strokeWidth="1.2"
                      strokeDasharray="4 4"
                    />
                    <rect
                      x={W - PAD_R - 74}
                      y={Math.max(PAD_T, prevCloseY - 17)}
                      width={72}
                      height={15}
                      rx={3}
                      fill="#0B0E14"
                      fillOpacity="0.85"
                    />
                    <text
                      x={W - PAD_R - 4}
                      y={Math.max(PAD_T + 11, prevCloseY - 6)}
                      textAnchor="end"
                      className="fill-slate-300 text-[10px] font-mono tabular-nums"
                    >
                      昨收 {formatPrice(prevClose)}
                    </text>
                  </g>
                )}

                {/* VWAP (avg_price) curve */}
                {avgLinePath && (
                  <path
                    d={avgLinePath}
                    fill="none"
                    stroke="#F8FAFC"
                    strokeWidth="1.25"
                    strokeOpacity="0.85"
                  />
                )}

                {/* Price line split at prevCloseY */}
                {priceLinePath && (
                  <>
                    <path
                      d={priceLinePath}
                      fill="none"
                      stroke="#EF4444"
                      strokeWidth="1.8"
                      clipPath={`url(#${aboveClipId})`}
                    />
                    <path
                      d={priceLinePath}
                      fill="none"
                      stroke="#10B981"
                      strokeWidth="1.8"
                      clipPath={`url(#${belowClipId})`}
                    />
                  </>
                )}

                {/* Volume panel separator & bars */}
                <line
                  x1={PAD_L}
                  y1={VOL_TOP - 4}
                  x2={W - PAD_R}
                  y2={VOL_TOP - 4}
                  stroke="#1E2636"
                  strokeWidth="1"
                />
                <text
                  x={PAD_L - 8}
                  y={VOL_TOP + 10}
                  textAnchor="end"
                  className="fill-slate-500 text-[10px] font-mono"
                >
                  量
                </text>
                {plottedPoints.map((pt, idx) => {
                  if (!isValidNumber(pt.volume_lots) || pt.volume_lots <= 0) return null;
                  const barH = Math.max(1, (pt.volume_lots / maxVol) * VOL_H);
                  const barW = Math.max(1.5, CHART_W / 270 - 0.5);
                  const isUp =
                    isValidNumber(pt.price) && isValidNumber(prevClose)
                      ? pt.price >= prevClose
                      : true;
                  return (
                    <rect
                      key={`${pt.time}-${idx}`}
                      x={pt.x - barW / 2}
                      y={VOL_BOTTOM - barH}
                      width={barW}
                      height={barH}
                      fill={isUp ? "#EF4444" : "#10B981"}
                      fillOpacity="0.7"
                    />
                  );
                })}

                {/* Hover crosshair */}
                {hoverPoint && isValidNumber(hoverPoint.price) && (
                  <g>
                    <line
                      x1={hoverPoint.x}
                      y1={PAD_T}
                      x2={hoverPoint.x}
                      y2={VOL_BOTTOM}
                      stroke="#94A3B8"
                      strokeWidth="1"
                      strokeDasharray="3 3"
                    />
                    <line
                      x1={PAD_L}
                      y1={yFromPrice(hoverPoint.price)}
                      x2={W - PAD_R}
                      y2={yFromPrice(hoverPoint.price)}
                      stroke="#94A3B8"
                      strokeWidth="1"
                      strokeDasharray="3 3"
                    />
                    <circle
                      cx={hoverPoint.x}
                      cy={yFromPrice(hoverPoint.price)}
                      r={4}
                      fill={hoverPoint.price >= prevClose ? "#EF4444" : "#10B981"}
                      stroke="#0B0E14"
                      strokeWidth="1.5"
                    />
                  </g>
                )}
              </svg>

              {/* Floating tooltip */}
              {hoverPoint && isValidNumber(hoverPoint.price) && (
                <div
                  className="pointer-events-none absolute top-2 z-10 rounded-lg bg-[#0B0E14]/95 border border-[#2A3449] px-3 py-2 shadow-xl text-xs tabular-nums min-w-[168px]"
                  style={{
                    left: hoverPoint.x > W * 0.6 ? "16px" : "auto",
                    right: hoverPoint.x > W * 0.6 ? "auto" : "16px",
                  }}
                >
                  <div className="flex items-center justify-between border-b border-[#1F2737] pb-1 mb-1">
                    <span className="font-mono font-semibold text-slate-200">
                      {hoverPoint.time}
                    </span>
                    {prevClose > 0 && (
                      <span className={getPriceTextColor(hoverPoint.price, prevClose)}>
                        {hoverPoint.price - prevClose > 0 ? "+" : ""}
                        {(hoverPoint.price - prevClose).toFixed(2)} (
                        {(((hoverPoint.price - prevClose) / prevClose) * 100) > 0 ? "+" : ""}
                        {(((hoverPoint.price - prevClose) / prevClose) * 100).toFixed(2)}%)
                      </span>
                    )}
                  </div>
                  <div className="space-y-0.5">
                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">成交價</span>
                      <span
                        className={`font-semibold ${getPriceTextColor(
                          hoverPoint.price,
                          prevClose
                        )}`}
                      >
                        {formatPrice(hoverPoint.price)}
                      </span>
                    </div>
                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">均價</span>
                      <span className="text-slate-200">{formatPrice(hoverPoint.avg_price)}</span>
                    </div>
                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">分時量</span>
                      <span className="text-sky-300">
                        {formatInt(hoverPoint.volume_lots)} 張
                      </span>
                    </div>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {/* Right: 五檔報價 (NO 明細 tab) */}
      <div className="lg:col-span-4 rounded-xl bg-[#131722] border border-[#1F2737] p-4 flex flex-col">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-semibold text-slate-100">五檔報價</h3>
          {hasValidLimits && (
            <div className="flex items-center gap-2 text-[11px] font-mono tabular-nums">
              <span className="text-red-400">漲停 {formatPrice(data?.limit_up)}</span>
              <span className="text-emerald-400">跌停 {formatPrice(data?.limit_down)}</span>
            </div>
          )}
        </div>

        {/* Summary header */}
        <div className="grid grid-cols-3 gap-2 rounded-lg bg-[#0E121B] border border-[#1F2737] p-2.5 mb-3 text-xs tabular-nums">
          <div>
            <div className="text-[11px] text-slate-400">高低價差</div>
            <div className="font-mono font-semibold text-slate-200 mt-0.5">
              {isValidNumber(highLowDiff) ? highLowDiff.toFixed(2) : "—"}
            </div>
          </div>
          <div>
            <div className="text-[11px] text-slate-400">振幅</div>
            <div className="font-mono font-semibold text-slate-200 mt-0.5">
              {isValidNumber(amplitudePct) ? `${amplitudePct.toFixed(2)}%` : "—"}
            </div>
          </div>
          <div>
            <div className="text-[11px] text-slate-400">昨量</div>
            <div className="font-mono font-semibold text-slate-200 mt-0.5">
              {formatInt(data?.prev_volume)}
            </div>
          </div>
        </div>

        {/* Inner / Outer or Bid / Ask Ratio Bar */}
        <div className="mb-3">
          <div className="flex items-center justify-between text-[11px] font-mono tabular-nums mb-1">
            <span className="text-red-400">{ratioDisplay.leftLabel}</span>
            <span className="text-emerald-400">{ratioDisplay.rightLabel}</span>
          </div>
          <div className="h-2 w-full rounded-full overflow-hidden bg-[#1F2737] flex">
            <div
              className="h-full bg-red-500/80 transition-all duration-300"
              style={{ width: `${ratioDisplay.leftPct}%` }}
            />
            <div
              className="h-full bg-emerald-500/80 transition-all duration-300"
              style={{ width: `${ratioDisplay.rightPct}%` }}
            />
          </div>
        </div>

        {/* 5-row symmetric orderbook table */}
        <div className="flex-1 rounded-lg border border-[#1F2737] overflow-hidden">
          <table className="w-full text-xs font-mono tabular-nums border-collapse">
            <thead>
              <tr className="bg-[#0E121B] text-[11px] text-slate-400 border-b border-[#1F2737]">
                <th className="py-2 px-2 text-left font-medium">委買量</th>
                <th className="py-2 px-2 text-right font-medium">買價</th>
                <th className="py-2 px-2 text-left font-medium border-l border-[#1F2737]">賣價</th>
                <th className="py-2 px-2 text-right font-medium">委賣量</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1A202E]">
              {Array.from({ length: 5 }, (_, idx) => {
                const bid = bids[idx];
                const ask = asks[idx];
                const bidPct = isValidNumber(bid.volume)
                  ? Math.min(100, (bid.volume / maxOrderbookVol) * 100)
                  : 0;
                const askPct = isValidNumber(ask.volume)
                  ? Math.min(100, (ask.volume / maxOrderbookVol) * 100)
                  : 0;

                return (
                  <tr key={idx} className="hover:bg-[#181D29]">
                    {/* 委買量 (dark red depth bar right-to-left) */}
                    <td className="relative py-2.5 px-2 text-left text-slate-200">
                      <div
                        className="absolute inset-y-0.5 right-0 bg-red-500/20 pointer-events-none"
                        style={{ width: `${bidPct}%` }}
                      />
                      <span className="relative z-10">{formatInt(bid.volume)}</span>
                    </td>

                    {/* 買價 */}
                    <td
                      className={`py-2.5 px-2 text-right font-semibold ${getPriceTextColor(
                        bid.price,
                        prevClose
                      )}`}
                    >
                      {formatPrice(bid.price)}
                    </td>

                    {/* 賣價 */}
                    <td
                      className={`py-2.5 px-2 text-left font-semibold border-l border-[#1F2737] ${getPriceTextColor(
                        ask.price,
                        prevClose
                      )}`}
                    >
                      {formatPrice(ask.price)}
                    </td>

                    {/* 委賣量 (dark green depth bar left-to-right) */}
                    <td className="relative py-2.5 px-2 text-right text-slate-200">
                      <div
                        className="absolute inset-y-0.5 left-0 bg-emerald-500/20 pointer-events-none"
                        style={{ width: `${askPct}%` }}
                      />
                      <span className="relative z-10">{formatInt(ask.volume)}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
