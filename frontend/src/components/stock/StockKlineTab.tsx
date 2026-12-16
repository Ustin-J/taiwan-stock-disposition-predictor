"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Chart, KLineData } from "klinecharts";
import { ChevronDown, RefreshCw, X } from "lucide-react";
import type { DataSourceMode } from "@/lib/api";
import { getStockKline } from "@/lib/stockApi";
import type {
  StockAttentionMarker,
  StockDispositionPeriod,
  StockKlineItem,
  StockKlinePeriod,
  StockKlineResponse,
} from "@/types/stock";

type SubIndicatorKey =
  | "VOL_MA50"
  | "FOREIGN"
  | "TRUST"
  | "DEALER"
  | "DEALER_HEDGE"
  | "DEALER_SELF"
  | "THREE_INST"
  | "MARGIN"
  | "SHORT"
  | "SHORT_MARGIN_RATIO"
  | "SBL_SHORT_SELL"
  | "MAJOR_NET"
  | "DAY_TRADE"
  | "CHIP_CONCENTRATION"
  | "MAJOR_1000_PCT"
  | "MAJOR_400_PCT"
  | "RETAIL_100_PCT"
  | "KD"
  | "MACD"
  | "RSI";

interface IndicatorOption {
  key: SubIndicatorKey;
  label: string;
  shortLabel: string;
  dailyOnly?: boolean;
  aliases?: string[];
}

const INDICATOR_OPTIONS: IndicatorOption[] = [
  { key: "VOL_MA50", label: "成交量 (含50MA均量)", shortLabel: "成交量" },
  { key: "FOREIGN", label: "外資", shortLabel: "外資", dailyOnly: true, aliases: ["INSTITUTIONAL"] },
  { key: "TRUST", label: "投信", shortLabel: "投信", dailyOnly: true, aliases: ["INSTITUTIONAL"] },
  {
    key: "DEALER",
    label: "自營商",
    shortLabel: "自營商",
    dailyOnly: true,
    aliases: ["DEALER_TOTAL", "INSTITUTIONAL"],
  },
  { key: "DEALER_HEDGE", label: "自營商(避險)", shortLabel: "自營(避)", dailyOnly: true, aliases: ["INSTITUTIONAL"] },
  { key: "DEALER_SELF", label: "自營商(自有)", shortLabel: "自營(自)", dailyOnly: true, aliases: ["INSTITUTIONAL"] },
  { key: "THREE_INST", label: "三大法人", shortLabel: "三大法人", dailyOnly: true, aliases: ["INSTITUTIONAL"] },
  { key: "MARGIN", label: "融資", shortLabel: "融資", dailyOnly: true },
  { key: "SHORT", label: "融券", shortLabel: "融券", dailyOnly: true, aliases: ["MARGIN"] },
  { key: "SHORT_MARGIN_RATIO", label: "券資比", shortLabel: "券資比", dailyOnly: true, aliases: ["MARGIN"] },
  {
    key: "SBL_SHORT_SELL",
    label: "借券賣",
    shortLabel: "借券賣",
    dailyOnly: true,
    aliases: ["SBL"],
  },
  { key: "MAJOR_NET", label: "主力買賣超", shortLabel: "主力", dailyOnly: true },
  { key: "DAY_TRADE", label: "當沖", shortLabel: "當沖", dailyOnly: true },
  { key: "CHIP_CONCENTRATION", label: "籌碼集中", shortLabel: "籌碼集中", dailyOnly: true },
  {
    key: "MAJOR_1000_PCT",
    label: "大戶(1000張以上)持股比率",
    shortLabel: "大戶1000+",
    dailyOnly: true,
    aliases: ["MAJOR_1000"],
  },
  {
    key: "MAJOR_400_PCT",
    label: "大戶(400張以上)持股比率",
    shortLabel: "大戶400+",
    dailyOnly: true,
    aliases: ["MAJOR_400"],
  },
  {
    key: "RETAIL_100_PCT",
    label: "散戶(100張以下)持股比率",
    shortLabel: "散戶100-",
    dailyOnly: true,
    aliases: ["RETAIL_100"],
  },
  { key: "KD", label: "KD", shortLabel: "KD" },
  { key: "MACD", label: "MACD", shortLabel: "MACD" },
  { key: "RSI", label: "RSI", shortLabel: "RSI" },
];

const DAILY_ONLY_KEYS = new Set<SubIndicatorKey>(
  INDICATOR_OPTIONS.filter((o) => o.dailyOnly).map((o) => o.key)
);

const MA_CONFIGS = [
  { key: "ma10", period: 10, label: "10MA", color: "#22c55e" },
  { key: "ma20", period: 20, label: "20MA", color: "#facc15" },
  { key: "ma50", period: 50, label: "50MA", color: "#ef4444" },
  { key: "ma200", period: 200, label: "200MA", color: "#a855f7" },
] as const;

const INTRADAY_PERIODS: Array<{ value: StockKlinePeriod; label: string }> = [
  { value: "5m", label: "5分" },
  { value: "15m", label: "15分" },
  { value: "60m", label: "60分" },
];

interface MarkerOverlayConfig {
  showAttention: boolean;
  showDisposition: boolean;
  attentionDates: string[];
  dispositionPeriods: StockDispositionPeriod[];
}

function isDayLikePeriod(period: StockKlinePeriod): boolean {
  return period === "day" || period === "adj_day";
}

function toChartPeriod(period: StockKlinePeriod): {
  type: "day" | "week" | "month" | "minute";
  span: number;
} {
  switch (period) {
    case "week":
      return { type: "week", span: 1 };
    case "month":
      return { type: "month", span: 1 };
    case "5m":
      return { type: "minute", span: 5 };
    case "15m":
      return { type: "minute", span: 15 };
    case "60m":
      return { type: "minute", span: 60 };
    case "day":
    case "adj_day":
    default:
      return { type: "day", span: 1 };
  }
}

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

function createBottomBarDualDraw<D extends Record<string, number | undefined>>(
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

    let maxBar = 0;
    let minLine = Infinity;
    let maxLine = -Infinity;
    for (let i = from; i <= to; i += 1) {
      const row = result[i];
      if (!row) continue;
      const bv = row[barKey];
      if (typeof bv === "number" && Number.isFinite(bv) && bv > maxBar) {
        maxBar = bv;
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
    const yBottom = height - 2;
    const maxBarHeight = Math.max(10, drawHeight * 0.52);
    const bs = chart.getBarSpace() as unknown as number | { bar?: number };
    const rawBarW = typeof bs === "number" ? bs : (bs?.bar ?? 6);
    const barW = Math.max(2, Math.floor((Number.isFinite(rawBarW) ? rawBarW : 6) * 0.65));

    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, width, height);
    ctx.clip();

    // Mode B: Non-negative bars anchored at pane bottom, max ~52% height
    if (maxBar > 0) {
      ctx.fillStyle = "rgba(239, 68, 68, 0.55)";
      for (let i = from; i <= to; i += 1) {
        const bv = result[i]?.[barKey];
        if (typeof bv !== "number" || !Number.isFinite(bv) || bv <= 0) continue;
        const x = xAxis.convertToPixel(i);
        if (!Number.isFinite(x)) continue;
        const h = Math.max(1.5, (bv / maxBar) * maxBarHeight);
        ctx.fillRect(x - barW / 2, yBottom - h, barW, h);
      }
    }

    // Independent line mapped cleanly across drawHeight (bridging rare single-day gaps)
    if (minLine !== Infinity && maxLine !== -Infinity) {
      const padTop = drawTop + drawHeight * 0.1;
      const usableH = Math.max(10, drawHeight * 0.8);
      const midY = drawTop + drawHeight / 2;
      const span = maxLine - minLine;
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      let started = false;
      for (let i = from; i <= to; i += 1) {
        const lv = result[i]?.[lineKey];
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

let stockCustomIndicatorsRegistered = false;

function ensureStockCustomIndicatorsRegistered(
  registerIndicator: typeof import("klinecharts").registerIndicator
) {
  if (stockCustomIndicatorsRegistered) return;
  stockCustomIndicatorsRegistered = true;

  // 1. Custom 4-line MA (10, 20, 50, 200)
  registerIndicator<Record<string, number | undefined>, number, boolean[]>({
    name: "STK_MA",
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

  // 2. Bollinger Bands (20, 2)
  registerIndicator<{ upper?: number; mid?: number; lower?: number }, number, boolean>({
    name: "STK_BOLL",
    shortName: "BOLL(20,2)",
    series: "price",
    precision: 2,
    calcParams: [20, 2],
    extendData: true,
    shouldOhlc: false,
    shouldUpdate: () => ({ calc: true, draw: true }),
    figures: [
      { key: "upper", title: "2倍布林頂: ", type: "line" },
      { key: "mid", title: "2倍布林中: ", type: "line" },
      { key: "lower", title: "2倍布林底: ", type: "line" },
    ],
    styles: {
      lines: [
        { color: "#38bdf8", size: 1.2, style: "dashed", smooth: false, dashedValue: [3, 2] },
        { color: "#94a3b8", size: 1.2, style: "dashed", smooth: false, dashedValue: [3, 2] },
        { color: "#38bdf8", size: 1.2, style: "dashed", smooth: false, dashedValue: [3, 2] },
      ],
    },
    calc: (dataList, indicator) => {
      if (!indicator.extendData) {
        return dataList.map(() => ({}));
      }
      const period = indicator.calcParams[0] || 20;
      const mult = indicator.calcParams[1] || 2;
      let sum = 0;
      return dataList.map((kline, i) => {
        sum += kline.close;
        if (i >= period) {
          sum -= dataList[i - period].close;
        }
        if (i < period - 1) return {};
        const mid = sum / period;
        let sqSum = 0;
        for (let j = i - period + 1; j <= i; j += 1) {
          const diff = dataList[j].close - mid;
          sqSum += diff * diff;
        }
        const std = Math.sqrt(sqSum / period);
        return {
          upper: Number((mid + mult * std).toFixed(2)),
          mid: Number(mid.toFixed(2)),
          lower: Number((mid - mult * std).toFixed(2)),
        };
      });
    },
  });

  // 3. Attention dots & Disposition period bands overlay on candle_pane
  registerIndicator<Record<string, unknown>, number, MarkerOverlayConfig>({
    name: "STK_MARKERS",
    shortName: "",
    series: "price",
    zLevel: 10,
    shouldOhlc: false,
    shouldUpdate: () => ({ calc: false, draw: true }),
    figures: [
      {
        key: "m",
        title: "",
        type: "line",
        styles: () => ({ size: 0, color: "rgba(0,0,0,0)" }),
      },
    ],
    calc: (dataList) => dataList.map(() => ({ m: undefined })),
    draw: ({ ctx, chart, indicator, bounding, xAxis }) => {
      const cfg = indicator.extendData as MarkerOverlayConfig | undefined;
      if (!cfg || (!cfg.showAttention && !cfg.showDisposition)) {
        if (typeof window !== "undefined") {
          (window as unknown as Record<string, number>).__lastDrawnAttentionDots = 0;
        }
        return true;
      }

      const dataList = chart.getDataList();
      if (!dataList || dataList.length === 0) return true;

      const range = chart.getVisibleRange();
      const from = Math.max(0, Math.floor(range?.from ?? Math.max(0, dataList.length - 120)));
      const to = Math.min(dataList.length - 1, Math.ceil(range?.to ?? dataList.length - 1));
      if (to < from) return true;

      const { left, top, width, height } = bounding;
      const bs = chart.getBarSpace() as unknown as number | { bar?: number };
      const rawBarW = typeof bs === "number" ? bs : (bs?.bar ?? 6);
      const safeBarSpace = Number.isFinite(rawBarW) && rawBarW > 0 ? rawBarW : 6;

      ctx.save();
      ctx.beginPath();
      ctx.rect(left, top, width, height);
      ctx.clip();

      const getBarDateStr = (row: KLineData & { date?: string }): string | undefined => {
        return typeof row.date === "string" && row.date.length >= 10 ? row.date.slice(0, 10) : undefined;
      };

      // Disposition period vertical bands
      if (cfg.showDisposition && cfg.dispositionPeriods.length > 0) {
        const scanFrom = Math.max(0, from - 1);
        const scanTo = Math.min(dataList.length - 1, to + 1);
        for (const dp of cfg.dispositionPeriods) {
          let firstIdx = -1;
          let lastIdx = -1;
          for (let i = scanFrom; i <= scanTo; i += 1) {
            const dStr = dataList[i] ? getBarDateStr(dataList[i] as KLineData & { date?: string }) : undefined;
            if (!dStr) continue;
            if (dStr >= dp.start_date && dStr <= dp.end_date) {
              if (firstIdx === -1) firstIdx = i;
              lastIdx = i;
            }
          }
          if (firstIdx !== -1 && lastIdx !== -1) {
            const x1 = xAxis.convertToPixel(firstIdx) - safeBarSpace * 0.5;
            const x2 = xAxis.convertToPixel(lastIdx) + safeBarSpace * 0.5;
            if (Number.isFinite(x1) && Number.isFinite(x2) && x2 > x1) {
              ctx.fillStyle = "rgba(20, 184, 166, 0.14)";
              ctx.fillRect(x1, top, x2 - x1, height);
              ctx.strokeStyle = "rgba(20, 184, 166, 0.45)";
              ctx.lineWidth = 1;
              ctx.beginPath();
              ctx.moveTo(x1, top);
              ctx.lineTo(x1, top + height);
              ctx.moveTo(x2, top);
              ctx.lineTo(x2, top + height);
              ctx.stroke();
            }
          }
        }
      }

      // Attention markers (uniform solid red dots at bottom of candle_pane)
      const attentionDateSet = new Set(Array.isArray(cfg.attentionDates) ? cfg.attentionDates : []);
      if (cfg.showAttention && attentionDateSet.size > 0) {
        const dotY = Math.max(top + 8, top + height - 14);
        const radius = 5;
        let drawnDots = 0;
        const samplePoints: Array<{ date: string; x: number; y: number }> = [];
        for (let i = from; i <= to; i += 1) {
          const dStr = dataList[i] ? getBarDateStr(dataList[i] as KLineData & { date?: string }) : undefined;
          if (!dStr || !attentionDateSet.has(dStr)) continue;
          const x = xAxis.convertToPixel(i);
          if (!Number.isFinite(x)) continue;
          ctx.fillStyle = "#ef4444";
          ctx.strokeStyle = "#0b0e14";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.arc(x, dotY, radius, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          drawnDots += 1;
          if (samplePoints.length < 5) {
            samplePoints.push({ date: dStr, x: Math.round(x), y: Math.round(dotY) });
          }
        }
        if (typeof window !== "undefined") {
          (window as unknown as Record<string, unknown>).__lastDrawnAttentionDots = drawnDots;
          (window as unknown as Record<string, unknown>).__lastDrawnAttentionDebug = {
            matchedCount: drawnDots,
            totalAttentionDates: attentionDateSet.size,
            from,
            to,
            bounding: { left, top, width, height },
            samplePoints,
          };
        }
      } else if (typeof window !== "undefined") {
        (window as unknown as Record<string, unknown>).__lastDrawnAttentionDots = 0;
      }

      ctx.restore();
      return true;
    },
  });

  // 4. Volume + 50MA average volume line (lots)
  registerIndicator<{ vol?: number; ma50?: number }>({
    name: "STK_VOL_MA50",
    shortName: "VOL",
    series: "volume",
    precision: 0,
    shouldFormatBigNumber: false,
    minValue: 0,
    figures: [
      {
        key: "vol",
        title: "成交量(張): ",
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
          ma50: i >= 49 ? Math.round(sum50 / 50) : undefined,
          _isUp: d.close >= d.open,
        };
      });
    },
  });

  // 5. Taiwan KD (9, 3, 3)
  registerIndicator<{ k?: number; d?: number }>({
    name: "STK_KD",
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

  // 6. Institutional net buy/sell + cumulative (dual independent scales)
  const registerInstIndicator = (
    name: string,
    shortName: string,
    barField: keyof StockKlineItem,
    cumField: keyof StockKlineItem,
    cumColor: string
  ) => {
    registerIndicator<{ net?: number; cum?: number }>({
      name,
      shortName,
      series: "normal",
      precision: 0,
      figures: [
        {
          key: "cum",
          title: "累計(張): ",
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

  registerInstIndicator("STK_INST_FOREIGN", "外資", "foreign", "foreign_cum", "#F59E0B");
  registerInstIndicator("STK_INST_TRUST", "投信", "trust", "trust_cum", "#38BDF8");
  registerInstIndicator("STK_INST_DEALER", "自營商", "dealer_total", "dealer_total_cum", "#FB923C");
  registerInstIndicator("STK_INST_DEALER_HEDGE", "自營(避)", "dealer_hedge", "dealer_hedge_cum", "#EC4899");
  registerInstIndicator("STK_INST_DEALER_SELF", "自營(自)", "dealer_self", "dealer_self_cum", "#A855F7");
  registerInstIndicator("STK_INST_THREE", "三大法人", "three_inst_total", "three_inst_cum", "#FACC15");

  // 7. Margin & Short (dual independent scales, in lots)
  registerIndicator<{ balance?: number; change?: number }>({
    name: "STK_MARGIN",
    shortName: "融資",
    series: "normal",
    precision: 0,
    figures: [
      {
        key: "balance",
        title: "融資餘額(張): ",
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
    name: "STK_SHORT",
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

  // 8. SBL Short Sell (dual independent scales: bar = sbl_short_sell, line = sbl_short_balance)
  registerIndicator<{ sell?: number; balance?: number }>({
    name: "STK_SBL_SHORT_SELL",
    shortName: "借券賣",
    series: "normal",
    precision: 0,
    figures: [
      {
        key: "balance",
        title: "借券餘額(張): ",
        type: "line",
        styles: () => ({ color: "#FB923C", size: 1.5, style: "solid" }),
      },
    ],
    draw: createBottomBarDualDraw<{ sell?: number; balance?: number }>("sell", "balance", "#FB923C"),
    calc: (dataList) =>
      dataList.map((d) => ({
        sell: typeof d.sbl_short_sell === "number" ? d.sbl_short_sell : undefined,
        balance: typeof d.sbl_short_balance === "number" ? d.sbl_short_balance : undefined,
      })),
  });

  // 9. Day Trade (dual independent scales: bar = day_trade_lots, line = day_trade_ratio)
  registerIndicator<{ lots?: number; ratio?: number }>({
    name: "STK_DAY_TRADE",
    shortName: "當沖",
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
    draw: createBottomBarDualDraw<{ lots?: number; ratio?: number }>("lots", "ratio", "#EC4899"),
    calc: (dataList) =>
      dataList.map((d) => ({
        lots: typeof d.day_trade_lots === "number" ? d.day_trade_lots : undefined,
        ratio: typeof d.day_trade_ratio === "number" ? d.day_trade_ratio : undefined,
      })),
  });

  // 10. Single-line ratio indicators
  const registerSingleRatio = (
    name: string,
    shortName: string,
    title: string,
    field: keyof StockKlineItem,
    color: string
  ) => {
    registerIndicator<{ val?: number }>({
      name,
      shortName,
      series: "normal",
      precision: 2,
      figures: [
        {
          key: "val",
          title,
          type: "line",
          styles: () => ({ color, size: 1.5, style: "solid" }),
        },
      ],
      calc: (dataList) =>
        dataList.map((d) => ({
          val: typeof d[field as string] === "number" ? (d[field as string] as number) : undefined,
        })),
      draw: createSingleLineDraw<{ val?: number }>("val", color),
    });
  };

  registerSingleRatio("STK_SHORT_MARGIN_RATIO", "券資比", "券資比(%): ", "short_margin_ratio", "#A855F7");
  registerSingleRatio("STK_MAJOR_1000_PCT", "大戶1000+", "大戶1000+(%): ", "major_1000_pct", "#F59E0B");
  registerSingleRatio("STK_MAJOR_400_PCT", "大戶400+", "大戶400+(%): ", "major_400_pct", "#38BDF8");
  registerSingleRatio("STK_RETAIL_100_PCT", "散戶100-", "散戶100-(%): ", "retail_100_pct", "#22C55E");
}

function mapSubKeyToChartName(key: SubIndicatorKey): string {
  switch (key) {
    case "VOL_MA50":
      return "STK_VOL_MA50";
    case "FOREIGN":
      return "STK_INST_FOREIGN";
    case "TRUST":
      return "STK_INST_TRUST";
    case "DEALER":
      return "STK_INST_DEALER";
    case "DEALER_HEDGE":
      return "STK_INST_DEALER_HEDGE";
    case "DEALER_SELF":
      return "STK_INST_DEALER_SELF";
    case "THREE_INST":
      return "STK_INST_THREE";
    case "MARGIN":
      return "STK_MARGIN";
    case "SHORT":
      return "STK_SHORT";
    case "SHORT_MARGIN_RATIO":
      return "STK_SHORT_MARGIN_RATIO";
    case "SBL_SHORT_SELL":
      return "STK_SBL_SHORT_SELL";
    case "DAY_TRADE":
      return "STK_DAY_TRADE";
    case "MAJOR_1000_PCT":
      return "STK_MAJOR_1000_PCT";
    case "MAJOR_400_PCT":
      return "STK_MAJOR_400_PCT";
    case "RETAIL_100_PCT":
      return "STK_RETAIL_100_PCT";
    case "KD":
      return "STK_KD";
    case "MACD":
      return "MACD";
    case "RSI":
      return "RSI";
    case "MAJOR_NET":
    case "CHIP_CONCENTRATION":
    default:
      return "STK_KD";
  }
}

function isOptionAvailable(
  opt: IndicatorOption,
  period: StockKlinePeriod,
  availableSet: Set<string>
): boolean {
  if (!opt.dailyOnly) return true;
  if (!isDayLikePeriod(period)) return false;
  if (availableSet.size === 0) {
    // Fallback if API did not enumerate available_indicators
    return opt.key !== "MAJOR_NET" && opt.key !== "CHIP_CONCENTRATION";
  }
  if (availableSet.has(opt.key.toUpperCase())) return true;
  if (opt.aliases?.some((a) => availableSet.has(a.toUpperCase()))) return true;
  return false;
}

function IndicatorPickerModal({
  title,
  value,
  period,
  availableSet,
  onSelect,
  onClose,
}: {
  title: string;
  value: SubIndicatorKey;
  period: StockKlinePeriod;
  availableSet: Set<string>;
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

  const isDay = isDayLikePeriod(period);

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
            const enabled = isOptionAvailable(opt, period, availableSet);
            const disabledReason = !isDay && opt.dailyOnly ? "僅日K" : "暫無免費源";

            return (
              <button
                key={opt.key}
                type="button"
                disabled={!enabled}
                onClick={() => {
                  if (!enabled) return;
                  onSelect(opt.key);
                  onClose();
                }}
                className={`w-full px-4 py-2.5 text-xs transition-colors flex items-center justify-between gap-2 ${
                  !enabled
                    ? "opacity-45 text-slate-500 cursor-not-allowed bg-[#10141D]"
                    : isSelected
                    ? "bg-amber-500/20 text-amber-300 font-semibold cursor-pointer"
                    : "text-slate-200 hover:bg-[#181D29] cursor-pointer"
                }`}
              >
                <span className="text-left truncate">{opt.label}</span>
                {!enabled && (
                  <span className="shrink-0 px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] text-slate-400">
                    {disabledReason}
                  </span>
                )}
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

function fmtInt(v: number | null | undefined): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return Math.round(v).toLocaleString("en-US");
}

function fmtSignedInt(v: number | null | undefined): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  const rounded = Math.round(v);
  const sign = rounded > 0 ? "+" : "";
  return `${sign}${rounded.toLocaleString("en-US")}`;
}

export function StockKlineTab({
  stockId,
  stockName,
  active = true,
  onDataSourceChange,
}: {
  stockId: string;
  stockName?: string;
  active?: boolean;
  onDataSourceChange?: (source: DataSourceMode) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const maIndicatorIdRef = useRef<string | null>(null);
  const bollIndicatorIdRef = useRef<string | null>(null);
  const markersIndicatorIdRef = useRef<string | null>(null);
  const intradayMenuRef = useRef<HTMLDivElement | null>(null);

  const [period, setPeriod] = useState<StockKlinePeriod>("day");
  const [intradayMenuOpen, setIntradayMenuOpen] = useState(false);

  const [response, setResponse] = useState<StockKlineResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [maVisible, setMaVisible] = useState<[boolean, boolean, boolean, boolean]>([
    true,
    true,
    true,
    true,
  ]);
  const [showBoll, setShowBoll] = useState(true);
  const [showAttention, setShowAttention] = useState(true);
  const [showDisposition, setShowDisposition] = useState(true);

  const [pane1Indicator, setPane1Indicator] = useState<SubIndicatorKey>("VOL_MA50");
  const [pane2Indicator, setPane2Indicator] = useState<SubIndicatorKey>("FOREIGN");
  const [modalTarget, setModalTarget] = useState<1 | 2 | null>(null);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);
  const [panePositions, setPanePositions] = useState<{
    left: number;
    pane1Top: number;
    pane2Top: number;
  }>({ left: 64, pane1Top: 332, pane2Top: 448 });

  const items: StockKlineItem[] = useMemo(() => response?.items ?? [], [response]);
  const attentionMarkers = useMemo(
    () => response?.attention_markers ?? [],
    [response]
  );
  const dispositionPeriods = useMemo(
    () => response?.disposition_periods ?? [],
    [response]
  );
  const availableSet = useMemo(() => {
    const set = new Set<string>();
    for (const k of response?.available_indicators ?? []) {
      set.add(String(k).toUpperCase());
    }
    return set;
  }, [response]);

  const attentionDates = useMemo(
    () => attentionMarkers.map((mk) => mk.date.slice(0, 10)),
    [attentionMarkers]
  );

  const attentionMap = useMemo(() => {
    const m = new Map<string, StockAttentionMarker>();
    for (const mk of attentionMarkers) {
      m.set(mk.date, mk);
    }
    return m;
  }, [attentionMarkers]);

  const isDay = isDayLikePeriod(period);

  // Close intraday dropdown on outside click
  useEffect(() => {
    if (!intradayMenuOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (intradayMenuRef.current && !intradayMenuRef.current.contains(e.target as Node)) {
        setIntradayMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDocClick);
    return () => window.removeEventListener("mousedown", onDocClick);
  }, [intradayMenuOpen]);

  const syncPanePositions = useCallback((chart: Chart | null) => {
    if (!chart) return;
    try {
      const candleSize = chart.getSize("candle_pane", "root");
      const p1Size = chart.getSize("sub_pane_1", "root");
      const yAxisSize =
        chart.getSize("sub_pane_1", "yAxis") || chart.getSize("candle_pane", "yAxis");
      const left = Math.max(52, Math.round((yAxisSize?.width ?? 60) + 8));
      const pane1Top = Math.round((candleSize?.height ?? 325) + 4);
      const pane2Top = Math.round(
        (candleSize?.height ?? 325) + (p1Size?.height ?? 115) + 6
      );
      setPanePositions({ left, pane1Top, pane2Top });
    } catch {
      // Ignore if chart is mid-dispose
    }
  }, []);

  const fetchKline = useCallback(async () => {
    if (!stockId) return;
    setLoading(true);
    try {
      const res = await getStockKline(stockId, period, 800);
      setResponse(res.data);
      setError(null);
      setHoverIndex(null);
      onDataSourceChange?.(res.source);
    } catch (err) {
      onDataSourceChange?.("error");
      setError(err instanceof Error ? err.message : "無法取得個股 K 線資料");
    } finally {
      setLoading(false);
    }
  }, [stockId, period, onDataSourceChange]);

  useEffect(() => {
    fetchKline();
  }, [fetchKline]);

  // Auto-fallback sub-panes when switching to non-day or when available_indicators lacks selected chip indicator
  const handlePeriodChange = (nextPeriod: StockKlinePeriod) => {
    setPeriod(nextPeriod);
    setIntradayMenuOpen(false);
    if (!isDayLikePeriod(nextPeriod)) {
      if (DAILY_ONLY_KEYS.has(pane1Indicator)) setPane1Indicator("VOL_MA50");
      if (DAILY_ONLY_KEYS.has(pane2Indicator)) setPane2Indicator("KD");
    } else if (pane2Indicator === "KD" && !isDayLikePeriod(period)) {
      // Restore FOREIGN when returning from non-day to day if it had fallen back
      setPane2Indicator("FOREIGN");
    }
  };

  useEffect(() => {
    if (!response) return;
    const opt1 = INDICATOR_OPTIONS.find((o) => o.key === pane1Indicator);
    if (opt1 && !isOptionAvailable(opt1, period, availableSet)) {
      setPane1Indicator("VOL_MA50");
    }
    const opt2 = INDICATOR_OPTIONS.find((o) => o.key === pane2Indicator);
    if (opt2 && !isOptionAvailable(opt2, period, availableSet)) {
      setPane2Indicator("KD");
    }
  }, [response, period, availableSet, pane1Indicator, pane2Indicator]);

  const klineDataList = useMemo<KLineData[]>(() => {
    return items.map((item) => ({
      timestamp: item.timestamp,
      open: item.open,
      high: item.high,
      low: item.low,
      close: item.close,
      volume: item.volume_lots,
      date: item.date,
      foreign: item.foreign,
      foreign_cum: item.foreign_cum,
      trust: item.trust,
      trust_cum: item.trust_cum,
      dealer_total: item.dealer_total,
      dealer_total_cum: item.dealer_total_cum,
      dealer_self: item.dealer_self,
      dealer_self_cum: item.dealer_self_cum,
      dealer_hedge: item.dealer_hedge,
      dealer_hedge_cum: item.dealer_hedge_cum,
      three_inst_total: item.three_inst_total,
      three_inst_cum: item.three_inst_cum,
      margin_balance: item.margin_balance,
      margin_change: item.margin_change,
      short_balance: item.short_balance,
      short_change: item.short_change,
      short_margin_ratio: item.short_margin_ratio,
      sbl_short_sell: item.sbl_short_sell,
      sbl_short_balance: item.sbl_short_balance,
      day_trade_lots: item.day_trade_lots,
      day_trade_ratio: item.day_trade_ratio,
      major_1000_pct: item.major_1000_pct,
      major_400_pct: item.major_400_pct,
      retail_100_pct: item.retail_100_pct,
    }));
  }, [items]);

  // Precompute MA & Bollinger Bands for live crosshair readout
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

  const bollSeries = useMemo(() => {
    const periodLen = 20;
    const mult = 2;
    const arr: Array<{ upper: number; mid: number; lower: number } | null> = [];
    let sum = 0;
    for (let i = 0; i < items.length; i += 1) {
      sum += items[i].close;
      if (i >= periodLen) sum -= items[i - periodLen].close;
      if (i < periodLen - 1) {
        arr.push(null);
        continue;
      }
      const mid = sum / periodLen;
      let sqSum = 0;
      for (let j = i - periodLen + 1; j <= i; j += 1) {
        const diff = items[j].close - mid;
        sqSum += diff * diff;
      }
      const std = Math.sqrt(sqSum / periodLen);
      arr.push({
        upper: Number((mid + mult * std).toFixed(2)),
        mid: Number(mid.toFixed(2)),
        lower: Number((mid - mult * std).toFixed(2)),
      });
    }
    return arr;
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
      const v = it.volume_lots || 0;
      volSum += v;
      if (i >= 50) volSum -= items[i - 50].volume_lots || 0;
      vol50.push(i >= 49 ? Math.round(volSum / 50) : null);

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

  // Initialize klinecharts v10 instance when data is ready
  useEffect(() => {
    const el = containerRef.current;
    if (!el || klineDataList.length === 0) return;

    let cancelled = false;
    let disposeFn: typeof import("klinecharts").dispose | null = null;

    (async () => {
      const kc = await import("klinecharts");
      if (cancelled || !containerRef.current) return;

      disposeFn = kc.dispose;
      if (kc.registerIndicator) {
        ensureStockCustomIndicatorsRegistered(kc.registerIndicator);
      }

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

      chart.setSymbol({ ticker: stockId, pricePrecision: 2, volumePrecision: 0 });
      chart.setPeriod(toChartPeriod(period));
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

      // Main pane overlays: Disposition/Attention markers, Bollinger Bands, MA
      markersIndicatorIdRef.current = chart.createIndicator(
        {
          name: "STK_MARKERS",
          paneId: "candle_pane",
          extendData: {
            showAttention: isDay && showAttention,
            showDisposition: isDay && showDisposition,
            attentionDates,
            dispositionPeriods,
          } satisfies MarkerOverlayConfig,
        },
        true
      );

      bollIndicatorIdRef.current = chart.createIndicator(
        {
          name: "STK_BOLL",
          paneId: "candle_pane",
          extendData: showBoll,
        },
        true
      );

      maIndicatorIdRef.current = chart.createIndicator(
        {
          name: "STK_MA",
          paneId: "candle_pane",
          extendData: [...maVisible],
        },
        true
      );

      // Sub-pane 1 & Sub-pane 2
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

      chart.setPaneOptions({ id: "candle_pane", order: 0, minHeight: 220 });
      chart.setPaneOptions({ id: "sub_pane_1", order: 1, height: 115, minHeight: 80 });
      chart.setPaneOptions({ id: "sub_pane_2", order: 2, height: 115, minHeight: 80 });
      chart.getYAxes({}).forEach((ya) => ya.override({ position: "left", inside: false }));
      syncPanePositions(chart);

      chart.subscribeAction("onCrosshairChange", (payload) => {
        const ch = payload as
          | { x?: number; y?: number; paneId?: string; dataIndex?: number }
          | undefined;
        if (
          ch &&
          typeof ch.dataIndex === "number" &&
          ch.dataIndex >= 0 &&
          ch.dataIndex < klineDataList.length
        ) {
          setHoverIndex(ch.dataIndex);
          return;
        }
        if (ch && typeof ch.x === "number" && Number.isFinite(ch.x) && ch.paneId) {
          const converted = chart.convertFromPixel([{ x: ch.x }], {
            paneId: ch.paneId || "candle_pane",
          });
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
      bollIndicatorIdRef.current = null;
      markersIndicatorIdRef.current = null;
    };
    // Intentionally re-init only when klineDataList changes; overlays & sub-panes update via chart API below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [klineDataList]);

  // Update MA visibility without recreating chart
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !maIndicatorIdRef.current) return;
    chart.overrideIndicator({
      id: maIndicatorIdRef.current,
      name: "STK_MA",
      paneId: "candle_pane",
      extendData: [...maVisible],
    });
  }, [maVisible]);

  // Update Bollinger Bands visibility without recreating chart
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !bollIndicatorIdRef.current) return;
    chart.overrideIndicator({
      id: bollIndicatorIdRef.current,
      name: "STK_BOLL",
      paneId: "candle_pane",
      extendData: showBoll,
    });
  }, [showBoll]);

  // Update Attention/Disposition overlay without recreating chart
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !markersIndicatorIdRef.current) return;
    chart.overrideIndicator({
      id: markersIndicatorIdRef.current,
      name: "STK_MARKERS",
      paneId: "candle_pane",
      extendData: {
        showAttention: isDay && showAttention,
        showDisposition: isDay && showDisposition,
        attentionDates,
        dispositionPeriods,
      } satisfies MarkerOverlayConfig,
    });
  }, [isDay, showAttention, showDisposition, attentionDates, dispositionPeriods]);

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
  }, [pane1Indicator, pane2Indicator, klineDataList, syncPanePositions]);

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
  const barDiff = activeBar && prevBar ? activeBar.close - prevBar.close : null;
  const barDiffPct =
    barDiff !== null && prevBar && prevBar.close > 0 ? (barDiff / prevBar.close) * 100 : null;

  const isUp =
    barDiff !== null ? barDiff >= 0 : activeBar ? activeBar.close >= activeBar.open : true;
  const priceColorClass =
    barDiff === 0 ? "text-slate-200" : isUp ? "text-red-500" : "text-emerald-400";

  const activeAttention =
    isDay && activeBar ? attentionMap.get(activeBar.date) ?? null : null;
  const activeDisposition =
    isDay && activeBar
      ? dispositionPeriods.find(
          (dp) => activeBar.date >= dp.start_date && activeBar.date <= dp.end_date
        ) ?? null
      : null;
  const activeBoll = activeIdx >= 0 ? bollSeries[activeIdx] ?? null : null;

  const toggleMa = (idx: number) => {
    setMaVisible((prev) => {
      const next: [boolean, boolean, boolean, boolean] = [...prev];
      next[idx] = !next[idx];
      return next;
    });
  };

  const formatSubPaneReadout = (key: SubIndicatorKey): string => {
    if (!activeBar) return "";
    switch (key) {
      case "VOL_MA50": {
        const ma50v = subMetrics.vol50[activeIdx];
        return `量 ${fmtInt(activeBar.volume_lots)} 張   50MA ${fmtInt(ma50v)} 張`;
      }
      case "FOREIGN":
        return `外資 ${fmtSignedInt(activeBar.foreign)} 張   累計 ${fmtSignedInt(activeBar.foreign_cum)} 張`;
      case "TRUST":
        return `投信 ${fmtSignedInt(activeBar.trust)} 張   累計 ${fmtSignedInt(activeBar.trust_cum)} 張`;
      case "DEALER":
        return `自營商 ${fmtSignedInt(activeBar.dealer_total)} 張   累計 ${fmtSignedInt(activeBar.dealer_total_cum)} 張`;
      case "DEALER_HEDGE":
        return `自營(避) ${fmtSignedInt(activeBar.dealer_hedge)} 張   累計 ${fmtSignedInt(activeBar.dealer_hedge_cum)} 張`;
      case "DEALER_SELF":
        return `自營(自) ${fmtSignedInt(activeBar.dealer_self)} 張   累計 ${fmtSignedInt(activeBar.dealer_self_cum)} 張`;
      case "THREE_INST":
        return `三大法人 ${fmtSignedInt(activeBar.three_inst_total)} 張   累計 ${fmtSignedInt(activeBar.three_inst_cum)} 張`;
      case "MARGIN":
        return `融資餘額 ${fmtInt(activeBar.margin_balance)} 張   增減 ${fmtSignedInt(activeBar.margin_change)} 張`;
      case "SHORT":
        return `融券餘額 ${fmtInt(activeBar.short_balance)} 張   增減 ${fmtSignedInt(activeBar.short_change)} 張`;
      case "SHORT_MARGIN_RATIO":
        return `券資比 ${fmtPrice(activeBar.short_margin_ratio)}%`;
      case "SBL_SHORT_SELL":
        return `借券賣 ${fmtInt(activeBar.sbl_short_sell)} 張   餘額 ${fmtInt(activeBar.sbl_short_balance)} 張`;
      case "DAY_TRADE":
        return `當沖 ${fmtInt(activeBar.day_trade_lots)} 張   當沖比 ${fmtPrice(activeBar.day_trade_ratio)}%`;
      case "MAJOR_1000_PCT":
        return `大戶(1000張+) ${fmtPrice(activeBar.major_1000_pct)}%`;
      case "MAJOR_400_PCT":
        return `大戶(400張+) ${fmtPrice(activeBar.major_400_pct)}%`;
      case "RETAIL_100_PCT":
        return `散戶(100張-) ${fmtPrice(activeBar.retail_100_pct)}%`;
      case "KD": {
        const kd = subMetrics.kd[activeIdx];
        return kd ? `K(9) ${kd.k.toFixed(2)}   D(9) ${kd.d.toFixed(2)}` : "KD —";
      }
      case "MACD": {
        const m = subMetrics.macd[activeIdx];
        return m ? `DIF ${m.dif.toFixed(2)}   DEA ${m.dea.toFixed(2)}   OSC ${m.bar.toFixed(2)}` : "MACD —";
      }
      case "RSI":
        return "RSI(6,12,24)";
      default:
        return "—";
    }
  };

  const getShortLabel = (key: SubIndicatorKey): string =>
    INDICATOR_OPTIONS.find((o) => o.key === key)?.shortLabel ?? key;

  const isIntraday = period === "5m" || period === "15m" || period === "60m";
  const activeIntradayLabel =
    INTRADAY_PERIODS.find((p) => p.value === period)?.label ?? "分K";
  const displayTitle = stockName || response?.stock_name || "";

  return (
    <div className="rounded-lg bg-[#12161F] border border-[#1F2737] p-3 sm:p-4 space-y-2.5">
      {/* Top Toolbar: Period Switcher + Refresh */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#1F2737]">
        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              { value: "day", label: "日" },
              { value: "week", label: "週" },
              { value: "month", label: "月" },
            ] as const
          ).map((btn) => {
            const selected = period === btn.value;
            return (
              <button
                key={btn.value}
                type="button"
                onClick={() => handlePeriodChange(btn.value)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                  selected
                    ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                    : "bg-[#161B26] text-slate-300 border border-[#1F2737] hover:border-[#2E3A52]"
                }`}
              >
                {btn.label}
              </button>
            );
          })}

          {/* 分K dropdown */}
          <div ref={intradayMenuRef} className="relative">
            <button
              type="button"
              onClick={() => setIntradayMenuOpen((o) => !o)}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                isIntraday
                  ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                  : "bg-[#161B26] text-slate-300 border border-[#1F2737] hover:border-[#2E3A52]"
              }`}
            >
              <span>{activeIntradayLabel}</span>
              <ChevronDown className="w-3 h-3" />
            </button>
            {intradayMenuOpen && (
              <div className="absolute left-0 mt-1 w-24 rounded-lg bg-[#161B26] border border-[#2A3449] shadow-xl z-30 py-1">
                {INTRADAY_PERIODS.map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => handlePeriodChange(opt.value)}
                    className={`w-full px-3 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                      period === opt.value
                        ? "bg-amber-500/20 text-amber-300 font-semibold"
                        : "text-slate-200 hover:bg-[#1F2737]"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={() => handlePeriodChange("adj_day")}
            className={`px-2.5 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
              period === "adj_day"
                ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                : "bg-[#161B26] text-slate-300 border border-[#1F2737] hover:border-[#2E3A52]"
            }`}
          >
            還原日
          </button>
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

      {/* Row 1: OHLCV + Change + Live Attention/Disposition Marker Hint */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums">
        <span className="font-semibold text-slate-100">
          {stockId} {displayTitle}
        </span>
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
              量 <span className="text-sky-300">{fmtInt(activeBar.volume_lots)}張</span>
            </span>
            {activeAttention && (
              <span
                title={activeAttention.reason}
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] font-medium max-w-[320px] truncate ${
                  activeAttention.is_red
                    ? "bg-red-500/20 text-red-300 border-red-500/40"
                    : "bg-amber-500/20 text-amber-300 border-amber-500/40"
                }`}
              >
                注意{activeAttention.clause ? `(${activeAttention.clause})` : ""}:{" "}
                {activeAttention.reason}
              </span>
            )}
            {activeDisposition && (
              <span
                title={activeDisposition.reason}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded border bg-teal-500/20 text-teal-300 border-teal-500/40 text-[11px] font-medium max-w-[280px] truncate"
              >
                處置 {activeDisposition.start_date}~{activeDisposition.end_date} (
                {activeDisposition.interval_min}分盤)
              </span>
            )}
          </>
        ) : (
          <span className="text-slate-500">{loading ? "載入中..." : "—"}</span>
        )}
      </div>

      {/* Row 2: MA Checkboxes (Group 1) + BOLL / Attention / Disposition Checkboxes (Group 2) */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs">
        {/* Group 1: 10MA / 20MA / 50MA / 200MA */}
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
                <span className="text-slate-300 font-mono text-[11px]">{fmtPrice(val)}</span>
              )}
            </label>
          );
        })}

        <span className="text-slate-700 hidden sm:inline">|</span>

        {/* Group 2: Bollinger Bands, Attention Dots, Disposition Bands */}
        <label className="inline-flex items-center gap-1.5 cursor-pointer select-none tabular-nums">
          <input
            type="checkbox"
            checked={showBoll}
            onChange={() => setShowBoll((v) => !v)}
            className="rounded border-slate-600 bg-[#0B0E14] accent-sky-400 cursor-pointer"
          />
          <span className={`font-medium ${showBoll ? "text-sky-300" : "text-slate-500"}`}>
            布林通道 (20,2)
          </span>
          {showBoll && activeBoll && (
            <span className="text-slate-300 font-mono text-[11px] flex items-center gap-2">
              <span>2倍布林頂 {fmtPrice(activeBoll.upper)}</span>
              <span>2倍布林中 {fmtPrice(activeBoll.mid)}</span>
              <span>2倍布林底 {fmtPrice(activeBoll.lower)}</span>
            </span>
          )}
        </label>

        {isDay && (
          <>
            <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={showAttention}
                onChange={() => setShowAttention((v) => !v)}
                className="rounded border-slate-600 bg-[#0B0E14] accent-red-500 cursor-pointer"
              />
              <span className="inline-flex items-center gap-1 font-medium text-slate-200">
                <span className="w-2 h-2 rounded-full bg-red-500 inline-block" />
                <span className={showAttention ? "text-slate-200" : "text-slate-500"}>
                  注意燈號
                </span>
              </span>
            </label>

            <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={showDisposition}
                onChange={() => setShowDisposition((v) => !v)}
                className="rounded border-slate-600 bg-[#0B0E14] accent-teal-400 cursor-pointer"
              />
              <span className="inline-flex items-center gap-1 font-medium">
                <span className="w-2.5 h-2.5 rounded-sm bg-teal-500/40 border border-teal-400/70 inline-block" />
                <span className={showDisposition ? "text-teal-300" : "text-slate-500"}>
                  處置期間
                </span>
              </span>
            </label>
          </>
        )}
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
          {loading ? "載入個股歷史 K 線與籌碼資料中..." : "暫無 K 線資料"}
        </div>
      ) : (
        <div className="relative rounded bg-[#0B0E14] border border-[#1F2737] overflow-hidden">
          <div
            ref={containerRef}
            className="w-full h-[580px]"
            onMouseLeave={() => setHoverIndex(null)}
          />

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
          period={period}
          availableSet={availableSet}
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
