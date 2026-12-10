"use client";

import React from "react";
import type { TradingFlags } from "@/types/api";

interface TradingFlagBadgesProps {
  flags?: TradingFlags | null;
}

const BADGE_BASE =
  "inline-flex items-center px-1.5 py-0.5 text-[11px] font-semibold rounded border leading-none";

export function TradingFlagBadges({ flags }: TradingFlagBadgesProps) {
  if (!flags) return null;

  return (
    <>
      {flags.margin_buy && (
        <span
          title="可融資"
          className={`${BADGE_BASE} text-rose-400 bg-rose-500/15 border-rose-500/40`}
        >
          資
        </span>
      )}
      {flags.margin_sell && (
        <span
          title="可融券"
          className={`${BADGE_BASE} text-emerald-400 bg-emerald-500/15 border-emerald-500/40`}
        >
          券
        </span>
      )}
      {flags.day_trade && (
        <span
          title="可現股當沖"
          className={`${BADGE_BASE} text-cyan-300 bg-cyan-500/15 border-cyan-400/40`}
        >
          沖
        </span>
      )}
      {flags.stock_future && (
        <span
          title={
            flags.future_name
              ? `有股票期貨（${flags.future_name}）`
              : "有股票期貨"
          }
          className={`${BADGE_BASE} text-amber-300 bg-amber-500/15 border-amber-400/40`}
        >
          期
        </span>
      )}
    </>
  );
}
