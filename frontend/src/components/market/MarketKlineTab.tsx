"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Chart, Crosshair, KLineData } from "klinecharts";
import { ChevronDown, RefreshCw, X } from "lucide-react";
import type { DataSourceMode } from "@/lib/api";
import { getMarketKline } from "@/lib/marketApi";
import type { MarketKlineItem } from "@/types/market";

type SubIndicatorKey =
  | "VOL_MA50"
  | "FOREIGN"
  | "TRUST"
  | "DEALER_SELF"
  | "DEALER_HEDGE"
  | "THREE_INST"
  | "MARGIN"
  | "SHORT"
  | "SHORT_MARGIN_RATIO"
  | "DAY_TRADE"
  | "KD"
  | "MACD"
  | "RSI";

interface IndicatorOption {
  key: SubIndicatorKey;
  label: string;
  shortLabel: string;
}

const INDICATOR_OPTIONS: IndicatorOption[] = [
  { key: "VOL_MA50", label: "成交量 (含50MA均量)", shortLabel: "成交量" },
  { key: "FOREIGN", label: "外資", shortLabel: "外資" },
  { key: "TRUST", label: "投信", shortLabel: "投信" },
  { key: "DEALER_SELF", label: "自營商", shortLabel: "自營商" },
  { key: "DEALER_HEDGE", label: "自營商(避險)", shortLabel: "自營(避)" },
  { key: "THREE_INST", label: "三大法人", shortLabel: "三大法人" },
  { key: "MARGIN", label: "融資", shortLabel: "融資" },
  { key: "SHORT", label: "融券", shortLabel: "融券" },
  { key: "SHORT_MARGIN_RATIO", label: "券資比", shortLabel: "券資比" },
  { key: "DAY_TRADE", label: "當沖", shortLabel: "當沖" },
  { key: "KD", label: "KD", shortLabel: "KD" },
  { key: "MACD", label: "MACD", shortLabel: "MACD" },
  { key: "RSI", label: "RSI", shortLabel: "RSI" },
];

const MA_CONFIGS = [
  { key: "ma10", period: 10, label: "10MA", color: "#22c55e" },
  { key: "ma20", period: 20, label: "20MA", color: "#facc15" },
  { key: "ma50", period: 50, label: "50MA", color: "#ef4444" },
  { key: "ma200", period: 200, label: "200MA", color: "#a855f7" },
] as const;

function createDualScaleDraw<D extends Record<string, number | undefined>>(
  barKey: keyof D & string,
  lineKey: keyof D & string,
  lineColor: string
) {
  return ({
    ctx,
    chart,
    indicator,
    bounding,
    xAxis,
  }: import("klinecharts").IndicatorDrawParams<D, unknown, unknown>): boolean => {
    const result = indicator.result;
    if (!result || result.length === 0) return true;
    const range = chart.getVisibleRange();
    const from = Math.max(0, Math.floor(range?.from ?? Math.max(0, result.length - 120)));
    const to = Math.min(result.length - 1, Math.ceil(range?.to ?? result.length - 1));
    if (to < from) return true;

    let maxAbsBar = 0;
    let minLine = Infinity;
    let maxLine = -Infinity;
    for (let i = from; i <= to; i += 1) {
      const row = result[i];
      if (!row) continue;
      const bv = row[barKey];
      if (typeof bv === "number" && Number.isFinite(bv)) {
        const abs = Math.abs(bv);
        if (abs > maxAbsBar) maxAbsBar = abs;
      }
      const lv = row[lineKey];
      if (typeof lv === "number" && Number.isFinite(lv)) {
        if (lv < minLine) minLine = lv;
        if (lv > maxLine) maxLine = lv;
      }
    }

    const { height, width } = bounding;
    const headerReserve = 24;
    const drawTop = headerReserve;
    const drawHeight = Math.max(20, height - headerReserve);
    const midY = drawTop + drawHeight / 2;
    const halfH = Math.max(8, drawHeight * 0.42);
    const bs = chart.getBarSpace() as unknown as number | { bar?: number };
    const rawBarW = typeof bs === "number" ? bs : (bs?.bar ?? 6);
    const barW = Math.max(2, Math.floor((Number.isFinite(rawBarW) ? rawBarW : 6) * 0.65));

    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, width, height);
    ctx.clip();

    // Subtle 0-axis in vertical center
    ctx.strokeStyle = "rgba(148, 163, 184, 0.2)";
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(0, midY);
    ctx.lineTo(width, midY);
    ctx.stroke();
    ctx.setLineDash([]);

    // Independent bars centered around midY
    if (maxAbsBar > 0) {
      for (let i = from; i <= to; i += 1) {
        const row = result[i];
        const bv = row?.[barKey];
        if (typeof bv !== "number" || !Number.isFinite(bv) || bv === 0) continue;
        const x = xAxis.convertToPixel(i);
        if (!Number.isFinite(x)) continue;
        const h = Math.max(1.5, (Math.abs(bv) / maxAbsBar) * halfH);
        ctx.fillStyle = bv >= 0 ? "rgba(239, 68, 68, 0.82)" : "rgba(34, 197, 94, 0.82)";
        if (bv >= 0) {
          ctx.fillRect(x - barW / 2, midY - h, barW, h);
        } else {
          ctx.fillRect(x - barW / 2, midY, barW, h);
        }
      }
    }

    // Independent line mapped inside drawTop..drawTop+drawHeight
    if (minLine !== Infinity && maxLine !== -Infinity) {
      const padTop = drawTop + drawHeight * 0.1;
      const usableH = Math.max(10, drawHeight * 0.8);
      const span = maxLine - minLine;
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      let started = false;
      for (let i = from; i <= to; i += 1) {
        const lv = result[i]?.[lineKey];
        if (typeof lv !== "number" || !Number.isFinite(lv)) {
          started = false;
          continue;
        }
        const x = xAxis.convertToPixel(i);
        const y = span > 0 ? padTop + ((maxLine - lv) / span) * usableH : midY;
        if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      }
      ctx.stroke();
    }

    ctx.restore();
    return true;
  };
}

function createSingleLineDraw<D extends Record<string, unknown>>(
  lineKey: keyof D,
  lineColor: string
) {
  return ({
    ctx,
    chart,
    indicator,
    bounding,
    xAxis,
  }: import("klinecharts").IndicatorDrawParams<D, unknown, unknown>): boolean => {
    const result = indicator.result;
    if (!result || result.length === 0) return true;
    const range = chart.getVisibleRange();
    const from = Math.max(0, Math.floor(range?.from ?? Math.max(0, result.length - 120)));
    const to = Math.min(result.length - 1, Math.ceil(range?.to ?? result.length - 1));
    if (to < from) return true;

    let minLine = Infinity;
    let maxLine = -Infinity;
    for (let i = from; i <= to; i += 1) {
      const lv = result[i]?.[lineKey];
      if (typeof lv === "number" && Number.isFinite(lv)) {
        if (lv < minLine) minLine = lv;
        if (lv > maxLine) maxLine = lv;
      }
    }
    if (minLine === Infinity || maxLine === -Infinity) return true;

    const { height, width } = bounding;
    const headerReserve = 24;
    const drawTop = headerReserve;
    const drawHeight = Math.max(20, height - headerReserve);
    const padTop = drawTop + drawHeight * 0.1;
    const usableH = Math.max(10, drawHeight * 0.8);
    const midY = drawTop + drawHeight / 2;
    const span = maxLine - minLine;

    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, width, height);
    ctx.clip();

    ctx.strokeStyle = lineColor;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    let started = false;
    for (let i = from; i <= to; i += 1) {
      const lv = result[i]?.[lineKey];
      // Bridge across rare single-day gaps without fragmenting the curve
      if (typeof lv !== "number" || !Number.isFinite(lv)) continue;
      const x = xAxis.convertToPixel(i);
      const y = span > 0 ? padTop + ((maxLine - lv) / span) * usableH : midY;
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();

    ctx.restore();
    return true;
  };
}

let customIndicatorsRegistered = false;

function ensureCustomIndicatorsRegistered(
  registerIndicator: typeof import("klinecharts").registerIndicator
) {
  if (customIndicatorsRegistered) return;
  customIndicatorsRegistered = true;

  // 1. Custom 4-line MA (10, 20, 50, 200) controlled by extendData boolean[]
  registerIndicator<Record<string, number | undefined>, number, boolean[]>({
    name: "TW_MA",
    shortName: "MA",
    series: "price",
    precision: 2,
    calcParams: [10, 20, 50, 200],
    extendData: [true, true, true, true],
    shouldOhlc: false,
    shouldUpdate: () => ({ calc: true, draw: true }),
    figures: [
      { key: "ma10", title: "MA10: ", type: "line" },
      { key: "ma20", title: "MA20: ", type: "line" },
      { key: "ma50", title: "MA50: ", type: "line" },
      { key: "ma200", title: "MA200: ", type: "line" },
    ],
    styles: {
      lines: [
        { color: "#22c55e", size: 1.4, style: "solid", smooth: false, dashedValue: [2, 2] },
        { color: "#facc15", size: 1.4, style: "solid", smooth: false, dashedValue: [2, 2] },
        { color: "#ef4444", size: 1.4, style: "solid", smooth: false, dashedValue: [2, 2] },
        { color: "#a855f7", size: 1.5, style: "solid", smooth: false, dashedValue: [2, 2] },
      ],
    },
    calc: (dataList, indicator) => {
      const periods = indicator.calcParams;
      const visible = Array.isArray(indicator.extendData)
        ? indicator.extendData
        : [true, true, true, true];
      const sums = [0, 0, 0, 0];
      return dataList.map((kline, i) => {
        const res: Record<string, number | undefined> = {};
        periods.forEach((p, idx) => {
          sums[idx] += kline.close;
          if (i >= p) {
            sums[idx] -= dataList[i - p].close;
          }
          if (visible[idx] && i >= p - 1) {
            res[`ma${p}`] = Number((sums[idx] / p).toFixed(2));
          }
        });
        return res;
      });
    },
  });

  // 2. Volume + 50MA average volume line
  registerIndicator<{ vol?: number; ma50?: number }>({
    name: "TW_VOL_MA50",
    shortName: "VOL",
    series: "volume",
    precision: 2,
    shouldFormatBigNumber: false,
    minValue: 0,
    figures: [
      {
        key: "vol",
        title: "成交量(億): ",
        type: "bar",
        baseValue: 0,
        styles: ({ data }) => {
          const cur = data.current as { vol?: number; _isUp?: boolean } | null;
          const color = cur?._isUp ? "rgba(239, 68, 68, 0.78)" : "rgba(34, 197, 94, 0.78)";
          return { color, borderColor: color };
        },
      },
      {
        key: "ma50",
        title: "50MA均量: ",
        type: "line",
        styles: () => ({ color: "#F59E0B", size: 1.4, style: "solid" }),
      },
    ],
    calc: (dataList) => {
      let sum50 = 0;
      return dataList.map((d, i) => {
        const v = typeof d.volume === "number" ? d.volume : 0;
        sum50 += v;
        if (i >= 50) {
          const oldV = typeof dataList[i - 50].volume === "number" ? (dataList[i - 50].volume as number) : 0;
          sum50 -= oldV;
        }
        return {
          vol: v,
          ma50: i >= 49 ? Number((sum50 / 50).toFixed(2)) : undefined,
          _isUp: d.close >= d.open,
        };
      });
    },
  });

  // 3. Taiwan KD (9, 3, 3)
  registerIndicator<{ k?: number; d?: number }>({
    name: "TW_KD",
    shortName: "KD(9,3,3)",
    series: "normal",
    precision: 2,
    minValue: 0,
    maxValue: 100,
    figures: [
      {
        key: "k",
        title: "K9: ",
        type: "line",
        styles: () => ({ color: "#F59E0B", size: 1.4, style: "solid" }),
      },
      {
        key: "d",
        title: "D9: ",
        type: "line",
        styles: () => ({ color: "#38BDF8", size: 1.4, style: "solid" }),
      },
    ],
    calc: (dataList) => {
      let prevK = 50;
      let prevD = 50;
      return dataList.map((item, i) => {
        const start = Math.max(0, i - 8);
        let highest = -Infinity;
        let lowest = Infinity;
        for (let j = start; j <= i; j += 1) {
          if (dataList[j].high > highest) highest = dataList[j].high;
          if (dataList[j].low < lowest) lowest = dataList[j].low;
        }
        const rsv = highest === lowest ? 50 : ((item.close - lowest) / (highest - lowest)) * 100;
        const k = (2 / 3) * prevK + (1 / 3) * rsv;
        const d = (2 / 3) * prevD + (1 / 3) * k;
        prevK = k;
        prevD = d;
        return {
          k: Number(k.toFixed(2)),
          d: Number(d.toFixed(2)),
        };
      });
    },
  });

  // 4. Institutional net buy/sell + cumulative helper (dual independent scales)
  const registerInstIndicator = (
    name: string,
    shortName: string,
    barField: keyof MarketKlineItem,
    cumField: keyof MarketKlineItem,
    cumColor: string
  ) => {
    registerIndicator<{ net?: number; cum?: number }>({
      name,
      shortName,
      series: "normal",
      precision: 2,
      figures: [
        {
          key: "cum",
          title: "累計(億): ",
          type: "line",
          styles: () => ({ color: cumColor, size: 1.5, style: "solid" }),
        },
      ],
      draw: createDualScaleDraw<{ net?: number; cum?: number }>("net", "cum", cumColor),
      calc: (dataList) =>
        dataList.map((d) => {
          const netRaw = d[barField as string];
          const cumRaw = d[cumField as string];
          return {
            net: typeof netRaw === "number" ? netRaw : undefined,
            cum: typeof cumRaw === "number" ? cumRaw : undefined,
          };
        }),
    });
  };

  registerInstIndicator("TW_INST_FOREIGN", "外資", "foreign", "foreign_cum", "#F59E0B");
  registerInstIndicator("TW_INST_TRUST", "投信", "trust", "trust_cum", "#38BDF8");
  registerInstIndicator("TW_INST_DEALER_SELF", "自營(自)", "dealer_self", "dealer_self_cum", "#A855F7");
  registerInstIndicator("TW_INST_DEALER_HEDGE", "自營(避)", "dealer_hedge", "dealer_hedge_cum", "#EC4899");
  registerInstIndicator("TW_INST_THREE", "三大法人", "three_inst_total", "three_inst_cum", "#FACC15");

  // 5. Margin & Short (dual independent scales)
  registerIndicator<{ balance?: number; change?: number }>({
    name: "TW_MARGIN",
    shortName: "融資",
    series: "normal",
    precision: 2,
    figures: [
      {
        key: "balance",
        title: "融資餘額(億): ",
        type: "line",
        styles: () => ({ color: "#F59E0B", size: 1.5, style: "solid" }),
      },
    ],
    draw: createDualScaleDraw<{ balance?: number; change?: number }>("change", "balance", "#F59E0B"),
    calc: (dataList) =>
      dataList.map((d) => ({
        balance: typeof d.margin_balance === "number" ? d.margin_balance : undefined,
        change: typeof d.margin_change === "number" ? d.margin_change : undefined,
      })),
  });

  registerIndicator<{ balance?: number; change?: number }>({
    name: "TW_SHORT",
    shortName: "融券",
    series: "normal",
    precision: 0,
    figures: [
      {
        key: "balance",
        title: "融券餘額(張): ",
        type: "line",
        styles: () => ({ color: "#38BDF8", size: 1.5, style: "solid" }),
      },
    ],
    draw: createDualScaleDraw<{ balance?: number; change?: number }>("change", "balance", "#38BDF8"),
    calc: (dataList) =>
      dataList.map((d) => ({
        balance: typeof d.short_balance === "number" ? d.short_balance : undefined,
        change: typeof d.short_change === "number" ? d.short_change : undefined,
      })),
  });

  // 6. Short/Margin Ratio & Day Trade Ratio
  registerIndicator<{ ratio?: number }>({
    name: "TW_SHORT_MARGIN_RATIO",
    shortName: "券資比",
    series: "normal",
    precision: 2,
    figures: [
      {
        key: "ratio",
        title: "券資比(%): ",
        type: "line",
        styles: () => ({ color: "#A855F7", size: 1.5, style: "solid" }),
      },
    ],
    calc: (dataList) =>
      dataList.map((d) => ({
        ratio: typeof d.short_margin_ratio === "number" ? d.short_margin_ratio : undefined,
      })),
    draw: createSingleLineDraw<{ ratio?: number }>("ratio", "#A855F7"),
  });

  registerIndicator<{ ratio?: number }>({
    name: "TW_DAY_TRADE",
    shortName: "當沖比",
    series: "normal",
    precision: 2,
    figures: [
      {
        key: "ratio",
        title: "當沖(%): ",
        type: "line",
        styles: () => ({ color: "#EC4899", size: 1.5, style: "solid" }),
      },
    ],
    calc: (dataList) =>
      dataList.map((d) => ({
        ratio: typeof d.day_trade_ratio === "number" ? d.day_trade_ratio : undefined,
      })),
    draw: createSingleLineDraw<{ ratio?: number }>("ratio", "#EC4899"),
  });
}

function mapSubKeyToChartName(key: SubIndicatorKey): string {
  switch (key) {
    case "VOL_MA50":
      return "TW_VOL_MA50";
    case "FOREIGN":
      return "TW_INST_FOREIGN";
    case "TRUST":
      return "TW_INST_TRUST";
    case "DEALER_SELF":
      return "TW_INST_DEALER_SELF";
    case "DEALER_HEDGE":
      return "TW_INST_DEALER_HEDGE";
    case "THREE_INST":
      return "TW_INST_THREE";
    case "MARGIN":
      return "TW_MARGIN";
    case "SHORT":
      return "TW_SHORT";
    case "SHORT_MARGIN_RATIO":
      return "TW_SHORT_MARGIN_RATIO";
    case "DAY_TRADE":
      return "TW_DAY_TRADE";
    case "KD":
      return "TW_KD";
    case "MACD":
      return "MACD";
    case "RSI":
      return "RSI";
  }
}

function IndicatorPickerModal({
  title,
  value,
  onSelect,
  onClose,
}: {
  title: string;
  value: SubIndicatorKey;
  onSelect: (next: SubIndicatorKey) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-[1px] p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xs rounded-xl bg-[#12161F] border border-[#2A3449] shadow-2xl overflow-hidden flex flex-col max-h-[80vh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-4 py-3 border-b border-[#1F2737] flex items-center justify-between bg-[#161B26]">
          <span className="text-sm font-semibold text-slate-100">{title}</span>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 cursor-pointer"
            aria-label="關閉"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="overflow-y-auto divide-y divide-[#1A202E]">
          {INDICATOR_OPTIONS.map((opt) => {
            const isSelected = opt.key === value;
            return (
              <button
                key={opt.key}
                type="button"
                onClick={() => {
                  onSelect(opt.key);
                  onClose();
                }}
                className={`w-full px-4 py-2.5 text-center text-xs transition-colors cursor-pointer ${
                  isSelected
                    ? "bg-amber-500/20 text-amber-300 font-semibold"
                    : "text-slate-200 hover:bg-[#181D29]"
                }`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        <div className="border-t border-[#1F2737] p-2 bg-[#161B26]">
          <button
            type="button"
            onClick={onClose}
            className="w-full py-2 rounded-lg text-xs font-medium text-slate-300 hover:bg-[#1F2737] transition-colors cursor-pointer"
          >
            取消
          </button>
        </div>
      </div>
    </div>
  );
}

function fmtPrice(v: number | null | undefined, digits = 2): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return v.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function MarketKlineTab({
  active = true,
  onDataSourceChange,
}: {
  active?: boolean;
  onDataSourceChange?: (source: DataSourceMode) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const maIndicatorIdRef = useRef<string | null>(null);

  const [items, setItems] = useState<MarketKlineItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [maVisible, setMaVisible] = useState<[boolean, boolean, boolean, boolean]>([
    true,
    true,
    true,
    true,
  ]);
  const [pane1Indicator, setPane1Indicator] = useState<SubIndicatorKey>("VOL_MA50");
  const [pane2Indicator, setPane2Indicator] = useState<SubIndicatorKey>("KD");
  const [modalTarget, setModalTarget] = useState<1 | 2 | null>(null);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);
  const [panePositions, setPanePositions] = useState<{
    left: number;
    pane1Top: number;
    pane2Top: number;
  }>({ left: 64, pane1Top: 332, pane2Top: 448 });

  const syncPanePositions = useCallback((chart: Chart | null) => {
    if (!chart) return;
    try {
      const candleSize = chart.getSize("candle_pane", "root");
      const p1Size = chart.getSize("sub_pane_1", "root");
      const yAxisSize = chart.getSize("sub_pane_1", "yAxis") || chart.getSize("candle_pane", "yAxis");
      const left = Math.max(52, Math.round((yAxisSize?.width ?? 60) + 8));
      const pane1Top = Math.round((candleSize?.height ?? 325) + 4);
      const pane2Top = Math.round((candleSize?.height ?? 325) + (p1Size?.height ?? 115) + 6);
      setPanePositions({ left, pane1Top, pane2Top });
    } catch {
      // Ignore if chart is mid-dispose
    }
  }, []);

  const fetchKline = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getMarketKline("day", 800);
      setItems(res.items ?? []);
      setError(null);
      onDataSourceChange?.("live");
    } catch (err) {
      onDataSourceChange?.("error");
      setError(err instanceof Error ? err.message : "無法取得大盤 K 線資料");
    } finally {
      setLoading(false);
    }
  }, [onDataSourceChange]);

  useEffect(() => {
    fetchKline();
  }, [fetchKline]);

  const klineDataList = useMemo<KLineData[]>(() => {
    return items.map((item) => ({
      timestamp: item.timestamp,
      open: item.open,
      high: item.high,
      low: item.low,
      close: item.close,
      volume: item.volume_billion,
      date: item.date,
      foreign: item.foreign,
      trust: item.trust,
      dealer_self: item.dealer_self,
      dealer_hedge: item.dealer_hedge,
      three_inst_total: item.three_inst_total,
      foreign_cum: item.foreign_cum,
      trust_cum: item.trust_cum,
      dealer_self_cum: item.dealer_self_cum,
      dealer_hedge_cum: item.dealer_hedge_cum,
      three_inst_cum: item.three_inst_cum,
      margin_balance: item.margin_balance,
      margin_change: item.margin_change,
      short_balance: item.short_balance,
      short_change: item.short_change,
      short_margin_ratio: item.short_margin_ratio,
      day_trade_ratio: item.day_trade_ratio,
    }));
  }, [items]);

  // Precompute MA & sub-pane indicator values for live crosshair readout
  const maSeries = useMemo(() => {
    const periods = [10, 20, 50, 200];
    const result: Record<number, Array<number | null>> = {
      10: [],
      20: [],
      50: [],
      200: [],
    };
    periods.forEach((p) => {
      let sum = 0;
      const arr: Array<number | null> = [];
      for (let i = 0; i < items.length; i += 1) {
        sum += items[i].close;
        if (i >= p) sum -= items[i - p].close;
        arr.push(i >= p - 1 ? Number((sum / p).toFixed(2)) : null);
      }
      result[p] = arr;
    });
    return result;
  }, [items]);

  const subMetrics = useMemo(() => {
    const vol50: Array<number | null> = [];
    let volSum = 0;
    const kd: Array<{ k: number; d: number }> = [];
    let prevK = 50;
    let prevD = 50;
    const macd: Array<{ dif: number; dea: number; bar: number }> = [];
    let ema12 = 0;
    let ema26 = 0;
    let dea = 0;
    for (let i = 0; i < items.length; i += 1) {
      const it = items[i];
      const v = it.volume_billion || 0;
      volSum += v;
      if (i >= 50) volSum -= items[i - 50].volume_billion || 0;
      vol50.push(i >= 49 ? Number((volSum / 50).toFixed(2)) : null);

      const start = Math.max(0, i - 8);
      let hi = -Infinity;
      let lo = Infinity;
      for (let j = start; j <= i; j += 1) {
        if (items[j].high > hi) hi = items[j].high;
        if (items[j].low < lo) lo = items[j].low;
      }
      const rsv = hi === lo ? 50 : ((it.close - lo) / (hi - lo)) * 100;
      const k = (2 / 3) * prevK + (1 / 3) * rsv;
      const d = (2 / 3) * prevD + (1 / 3) * k;
      prevK = k;
      prevD = d;
      kd.push({ k: Number(k.toFixed(2)), d: Number(d.toFixed(2)) });

      if (i === 0) {
        ema12 = it.close;
        ema26 = it.close;
        dea = 0;
      } else {
        ema12 = (ema12 * 11 + it.close * 2) / 13;
        ema26 = (ema26 * 25 + it.close * 2) / 27;
      }
      const dif = ema12 - ema26;
      dea = i === 0 ? dif : (dea * 8 + dif * 2) / 10;
      macd.push({
        dif: Number(dif.toFixed(2)),
        dea: Number(dea.toFixed(2)),
        bar: Number(((dif - dea) * 2).toFixed(2)),
      });
    }
    return { vol50, kd, macd };
  }, [items]);

  // Initialize klinecharts v10 instance when data is ready (dynamic import avoids SSR window error)
  useEffect(() => {
    const el = containerRef.current;
    if (!el || klineDataList.length === 0) return;

    let cancelled = false;
    let disposeFn: typeof import("klinecharts").dispose | null = null;

    (async () => {
      const kc = await import("klinecharts");
      if (cancelled || !containerRef.current) return;

      disposeFn = kc.dispose;
      kc.registerIndicator && ensureCustomIndicatorsRegistered(kc.registerIndicator);

      if (chartRef.current) {
        kc.dispose(el);
        chartRef.current = null;
      }

      const chart = kc.init(el, {
      locale: "zh-TW",
      timezone: "Asia/Taipei",
      styles: {
        grid: {
          show: true,
          horizontal: {
            show: true,
            size: 1,
            color: "#1F2737",
            style: "dashed",
            dashedValue: [2, 2],
          },
          vertical: {
            show: true,
            size: 1,
            color: "#1F2737",
            style: "dashed",
            dashedValue: [2, 2],
          },
        },
        candle: {
          type: "candle_solid",
          bar: {
            compareRule: "current_open",
            upColor: "#EF4444",
            downColor: "#22C55E",
            noChangeColor: "#94A3B8",
            upBorderColor: "#EF4444",
            downBorderColor: "#22C55E",
            noChangeBorderColor: "#94A3B8",
            upWickColor: "#EF4444",
            downWickColor: "#22C55E",
            noChangeWickColor: "#94A3B8",
          },
          priceMark: {
            show: true,
            high: {
              show: true,
              color: "#E2E8F0",
              textOffset: 5,
              textSize: 11,
              textFamily: "monospace",
              textWeight: "normal",
            },
            low: {
              show: true,
              color: "#E2E8F0",
              textOffset: 5,
              textSize: 11,
              textFamily: "monospace",
              textWeight: "normal",
            },
            last: {
              show: true,
              compareRule: "previous_close",
              upColor: "#EF4444",
              downColor: "#22C55E",
              noChangeColor: "#94A3B8",
              line: {
                show: true,
                style: "dashed",
                dashedValue: [4, 4],
                size: 1,
              },
              text: {
                show: true,
                size: 11,
                paddingLeft: 4,
                paddingTop: 2,
                paddingRight: 4,
                paddingBottom: 2,
                borderRadius: 2,
                color: "#FFFFFF",
              },
            },
          },
          tooltip: {
            showRule: "none",
          },
        },
        indicator: {
          tooltip: {
            showRule: "none",
          },
          lastValueMark: {
            show: false,
          },
        },
        xAxis: {
          axisLine: { show: true, color: "#1F2737", size: 1 },
          tickLine: { show: true, color: "#1F2737", size: 1, length: 3 },
          tickText: { show: true, color: "#94A3B8", size: 11 },
        },
        yAxis: {
          axisLine: { show: true, color: "#1F2737", size: 1 },
          tickLine: { show: true, color: "#1F2737", size: 1, length: 3 },
          tickText: { show: true, color: "#94A3B8", size: 11 },
        },
        separator: {
          size: 1,
          color: "#1F2737",
          fill: true,
          activeBackgroundColor: "rgba(245, 158, 11, 0.25)",
        },
        crosshair: {
          show: true,
          horizontal: {
            show: true,
            line: {
              show: true,
              style: "dashed",
              dashedValue: [4, 2],
              size: 1,
              color: "#64748B",
            },
            text: {
              show: true,
              color: "#F8FAFC",
              size: 11,
              backgroundColor: "#1E293B",
              borderColor: "#334155",
              borderSize: 1,
            },
          },
          vertical: {
            show: true,
            line: {
              show: true,
              style: "dashed",
              dashedValue: [4, 2],
              size: 1,
              color: "#64748B",
            },
            text: {
              show: true,
              color: "#F8FAFC",
              size: 11,
              backgroundColor: "#1E293B",
              borderColor: "#334155",
              borderSize: 1,
            },
          },
        },
      },
    });

    if (!chart) return;
    chartRef.current = chart;

    chart.setSymbol({ ticker: "TAIEX", pricePrecision: 2, volumePrecision: 2 });
    chart.setPeriod({ type: "day", span: 1 });
    chart.setScrollEnabled(true);
    chart.setZoomEnabled(true);
    chart.setBarSpace(7);

    chart.setDataLoader({
      getBars: ({ type, callback }) => {
        if (type === "init") {
          callback(klineDataList, false);
        } else {
          callback([], false);
        }
      },
    });

    // Main pane MA overlay
    const maId = chart.createIndicator(
      {
        name: "TW_MA",
        paneId: "candle_pane",
        extendData: [...maVisible],
      },
      true
    );
    maIndicatorIdRef.current = maId;

    // Sub-pane 1 & Sub-pane 2
    chart.createIndicator({
      name: mapSubKeyToChartName(pane1Indicator),
      paneId: "sub_pane_1",
    });
    chart.createIndicator({
      name: mapSubKeyToChartName(pane2Indicator),
      paneId: "sub_pane_2",
    });

      chart.setPaneOptions({ id: "candle_pane", order: 0, minHeight: 220 });
      chart.setPaneOptions({ id: "sub_pane_1", order: 1, height: 115, minHeight: 80 });
      chart.setPaneOptions({ id: "sub_pane_2", order: 2, height: 115, minHeight: 80 });
      chart.getYAxes({}).forEach((ya) => ya.override({ position: "left", inside: false }));
      syncPanePositions(chart);

      chart.subscribeAction("onCrosshairChange", (payload) => {
        const ch = payload as { x?: number; y?: number; paneId?: string; dataIndex?: number } | undefined;
        if (ch && typeof ch.dataIndex === "number" && ch.dataIndex >= 0 && ch.dataIndex < klineDataList.length) {
          setHoverIndex(ch.dataIndex);
          return;
        }
        if (ch && typeof ch.x === "number" && Number.isFinite(ch.x) && ch.paneId) {
          const converted = chart.convertFromPixel([{ x: ch.x }], { paneId: ch.paneId || "candle_pane" });
          const pt = Array.isArray(converted) ? converted[0] : converted;
          const idx = pt && typeof pt.dataIndex === "number" ? pt.dataIndex : -1;
          if (idx >= 0 && idx < klineDataList.length) {
            setHoverIndex(idx);
            return;
          }
        }
        setHoverIndex(null);
      });
      chart.resize();
      requestAnimationFrame(() => syncPanePositions(chart));
    })();

    return () => {
      cancelled = true;
      if (disposeFn && el) {
        disposeFn(el);
      }
      chartRef.current = null;
      maIndicatorIdRef.current = null;
    };
    // Intentionally re-init only when klineDataList changes; MA & sub-panes update via chart API below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [klineDataList]);

  // Update MA visibility without recreating chart
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !maIndicatorIdRef.current) return;
    chart.overrideIndicator({
      id: maIndicatorIdRef.current,
      name: "TW_MA",
      paneId: "candle_pane",
      extendData: [...maVisible],
    });
  }, [maVisible]);

  // Update sub-pane 1 & sub-pane 2 indicators while preserving pane order
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeIndicator({ paneId: "sub_pane_1" });
    chart.removeIndicator({ paneId: "sub_pane_2" });
    chart.createIndicator({
      name: mapSubKeyToChartName(pane1Indicator),
      paneId: "sub_pane_1",
    });
    chart.createIndicator({
      name: mapSubKeyToChartName(pane2Indicator),
      paneId: "sub_pane_2",
    });
    chart.setPaneOptions({ id: "sub_pane_1", order: 1, height: 115, minHeight: 80 });
    chart.setPaneOptions({ id: "sub_pane_2", order: 2, height: 115, minHeight: 80 });
    chart.getYAxes({}).forEach((ya) => ya.override({ position: "left", inside: false }));
    requestAnimationFrame(() => syncPanePositions(chart));
  }, [pane1Indicator, pane2Indicator, syncPanePositions]);

  // Resize on window resize, ResizeObserver, and tab visibility
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const handleResize = () => {
      chartRef.current?.resize();
      syncPanePositions(chartRef.current);
    };

    window.addEventListener("resize", handleResize);
    const ro = new ResizeObserver(() => {
      chartRef.current?.resize();
      syncPanePositions(chartRef.current);
    });
    ro.observe(el);

    if (active) {
      requestAnimationFrame(handleResize);
    }

    return () => {
      window.removeEventListener("resize", handleResize);
      ro.disconnect();
    };
  }, [active, klineDataList.length, syncPanePositions]);

  const activeIdx =
    hoverIndex !== null && hoverIndex >= 0 && hoverIndex < items.length
      ? hoverIndex
      : items.length - 1;
  const activeBar = activeIdx >= 0 ? items[activeIdx] : null;
  const prevBar = activeIdx > 0 ? items[activeIdx - 1] : null;
  const barDiff =
    activeBar && prevBar ? activeBar.close - prevBar.close : null;
  const barDiffPct =
    barDiff !== null && prevBar && prevBar.close > 0
      ? (barDiff / prevBar.close) * 100
      : null;

  const isUp = barDiff !== null ? barDiff >= 0 : activeBar ? activeBar.close >= activeBar.open : true;
  const priceColorClass =
    barDiff === 0 ? "text-slate-200" : isUp ? "text-red-500" : "text-emerald-400";

  const toggleMa = (idx: number) => {
    setMaVisible((prev) => {
      const next: [boolean, boolean, boolean, boolean] = [...prev];
      next[idx] = !next[idx];
      return next;
    });
  };

  const formatSubPaneReadout = (key: SubIndicatorKey): string => {
    if (!activeBar) return "";
    if (key === "VOL_MA50") {
      const ma50v = subMetrics.vol50[activeIdx];
      return `量 ${fmtPrice(activeBar.volume_billion)} 億   50MA ${fmtPrice(ma50v)} 億`;
    }
    if (key === "FOREIGN") {
      return `外資 ${fmtPrice(activeBar.foreign)} 億   累計 ${fmtPrice(activeBar.foreign_cum)} 億`;
    }
    if (key === "TRUST") {
      return `投信 ${fmtPrice(activeBar.trust)} 億   累計 ${fmtPrice(activeBar.trust_cum)} 億`;
    }
    if (key === "DEALER_SELF") {
      return `自營商 ${fmtPrice(activeBar.dealer_self)} 億   累計 ${fmtPrice(activeBar.dealer_self_cum)} 億`;
    }
    if (key === "DEALER_HEDGE") {
      return `避險 ${fmtPrice(activeBar.dealer_hedge)} 億   累計 ${fmtPrice(activeBar.dealer_hedge_cum)} 億`;
    }
    if (key === "THREE_INST") {
      return `三大法人 ${fmtPrice(activeBar.three_inst_total)} 億   累計 ${fmtPrice(activeBar.three_inst_cum)} 億`;
    }
    if (key === "MARGIN") {
      return `融資餘額 ${fmtPrice(activeBar.margin_balance)} 億   增減 ${fmtPrice(activeBar.margin_change)} 億`;
    }
    if (key === "SHORT") {
      return `融券餘額 ${fmtPrice(activeBar.short_balance, 0)} 張   增減 ${fmtPrice(activeBar.short_change, 0)} 張`;
    }
    if (key === "SHORT_MARGIN_RATIO") {
      return `券資比 ${fmtPrice(activeBar.short_margin_ratio)}%`;
    }
    if (key === "DAY_TRADE") {
      return `當沖比 ${fmtPrice(activeBar.day_trade_ratio)}%`;
    }
    if (key === "KD") {
      const kd = subMetrics.kd[activeIdx];
      return kd ? `K(9) ${kd.k.toFixed(2)}   D(9) ${kd.d.toFixed(2)}` : "KD —";
    }
    if (key === "MACD") {
      const m = subMetrics.macd[activeIdx];
      return m ? `DIF ${m.dif.toFixed(2)}   DEA ${m.dea.toFixed(2)}   OSC ${m.bar.toFixed(2)}` : "MACD —";
    }
    return "RSI(6,12,24)";
  };

  const getShortLabel = (key: SubIndicatorKey): string =>
    INDICATOR_OPTIONS.find((o) => o.key === key)?.shortLabel ?? key;

  return (
    <div className="rounded-lg bg-[#12161F] border border-[#1F2737] p-3 sm:p-4 space-y-2.5">
      {/* Row 1: Fixed Top OHLCV + Change Header + Refresh */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#1F2737]">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums">
          <span className="font-semibold text-slate-100">加權指數日K</span>
          {activeBar ? (
            <>
              <span className="font-mono text-slate-400">{activeBar.date}</span>
              <span className="text-slate-400">
                開 <span className="text-slate-200">{fmtPrice(activeBar.open)}</span>
              </span>
              <span className="text-slate-400">
                高 <span className="text-red-400">{fmtPrice(activeBar.high)}</span>
              </span>
              <span className="text-slate-400">
                低 <span className="text-emerald-400">{fmtPrice(activeBar.low)}</span>
              </span>
              <span className="text-slate-400">
                收 <span className={`font-semibold ${priceColorClass}`}>{fmtPrice(activeBar.close)}</span>
              </span>
              {barDiff !== null && barDiffPct !== null && (
                <span className={`font-semibold ${priceColorClass}`}>
                  {barDiff > 0 ? "+" : ""}
                  {barDiff.toFixed(2)} ({barDiffPct > 0 ? "+" : ""}
                  {barDiffPct.toFixed(2)}%)
                </span>
              )}
              <span className="text-slate-400">
                量 <span className="text-sky-300">{fmtPrice(activeBar.volume_billion)}億</span>
              </span>
            </>
          ) : (
            <span className="text-slate-500">載入中...</span>
          )}
        </div>

        <button
          type="button"
          onClick={fetchKline}
          title="重新載入 K 線"
          className="p-1.5 rounded border border-[#1F2737] text-slate-400 hover:text-slate-200 hover:border-[#2E3A52] transition-colors cursor-pointer"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      {/* Row 2: 4 MA Checkboxes */}
      <div className="flex flex-wrap items-center gap-4 text-xs">
        {MA_CONFIGS.map((ma, idx) => {
          const val = activeIdx >= 0 ? maSeries[ma.period]?.[activeIdx] : null;
          return (
            <label
              key={ma.key}
              className="inline-flex items-center gap-1.5 cursor-pointer select-none tabular-nums"
            >
              <input
                type="checkbox"
                checked={maVisible[idx]}
                onChange={() => toggleMa(idx)}
                className="rounded border-slate-600 bg-[#0B0E14] accent-amber-500 cursor-pointer"
              />
              <span
                className="font-medium"
                style={{ color: maVisible[idx] ? ma.color : "#64748B" }}
              >
                {ma.label}
              </span>
              {maVisible[idx] && val !== null && (
                <span className="text-slate-300 font-mono text-[11px]">
                  {fmtPrice(val)}
                </span>
              )}
            </label>
          );
        })}
      </div>

      {/* Chart Canvas + Sub-pane Top-Left Overlay Controls */}
      {error && items.length === 0 ? (
        <div className="h-[540px] flex flex-col items-center justify-center text-sm text-rose-400 gap-2 bg-[#0B0E14] rounded border border-[#1F2737]">
          <span>{error}</span>
          <button
            type="button"
            onClick={fetchKline}
            className="px-3 py-1.5 rounded bg-[#181D29] border border-[#2A3449] text-slate-200 text-xs hover:bg-[#1F2737] cursor-pointer"
          >
            重試
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="h-[540px] flex items-center justify-center text-sm text-slate-500 bg-[#0B0E14] rounded border border-[#1F2737]">
          {loading ? "載入 3 年歷史 K 線與籌碼資料中..." : "暫無 K 線資料"}
        </div>
      ) : (
        <div className="relative rounded bg-[#0B0E14] border border-[#1F2737] overflow-hidden">
          <div ref={containerRef} className="w-full h-[580px]" onMouseLeave={() => setHoverIndex(null)} />

          {/* Sub-pane 1 top-left switcher + live value */}
          <div
            style={{ left: panePositions.left, top: panePositions.pane1Top }}
            className="absolute z-20 flex items-center gap-2 pointer-events-none"
          >
            <button
              type="button"
              onClick={() => setModalTarget(1)}
              className="pointer-events-auto inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#12161F]/90 border border-[#283247] text-[11px] font-medium text-slate-200 hover:border-amber-500/60 hover:text-amber-300 transition-colors cursor-pointer"
            >
              <span>{getShortLabel(pane1Indicator)}</span>
              <ChevronDown className="w-3 h-3 text-slate-400" />
            </button>
            <span className="text-[11px] font-mono tabular-nums text-slate-300 bg-[#0B0E14]/75 px-1.5 py-0.5 rounded truncate max-w-[60vw]">
              {formatSubPaneReadout(pane1Indicator)}
            </span>
          </div>

          {/* Sub-pane 2 top-left switcher + live value */}
          <div
            style={{ left: panePositions.left, top: panePositions.pane2Top }}
            className="absolute z-20 flex items-center gap-2 pointer-events-none"
          >
            <button
              type="button"
              onClick={() => setModalTarget(2)}
              className="pointer-events-auto inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#12161F]/90 border border-[#283247] text-[11px] font-medium text-slate-200 hover:border-amber-500/60 hover:text-amber-300 transition-colors cursor-pointer"
            >
              <span>{getShortLabel(pane2Indicator)}</span>
              <ChevronDown className="w-3 h-3 text-slate-400" />
            </button>
            <span className="text-[11px] font-mono tabular-nums text-slate-300 bg-[#0B0E14]/75 px-1.5 py-0.5 rounded truncate max-w-[60vw]">
              {formatSubPaneReadout(pane2Indicator)}
            </span>
          </div>
        </div>
      )}

      {modalTarget !== null && (
        <IndicatorPickerModal
          title={modalTarget === 1 ? "副圖一 — 切換指標" : "副圖二 — 切換指標"}
          value={modalTarget === 1 ? pane1Indicator : pane2Indicator}
          onSelect={(next) => {
            if (modalTarget === 1) {
              setPane1Indicator(next);
            } else {
              setPane2Indicator(next);
            }
          }}
          onClose={() => setModalTarget(null)}
        />
      )}
    </div>
  );
}
