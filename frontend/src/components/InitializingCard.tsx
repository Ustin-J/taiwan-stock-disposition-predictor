"use client";

import React from "react";
import { Loader2, Radio } from "lucide-react";

interface InitializingCardProps {
  message?: string;
}

export function InitializingCard({ message }: InitializingCardProps) {
  return (
    <div className="rounded-xl bg-[#12161F] border border-amber-500/30 p-8 sm:p-12 flex flex-col items-center justify-center text-center gap-3 animate-pulse">
      <div className="relative flex items-center justify-center w-12 h-12 rounded-full bg-amber-500/15 border border-amber-500/35 text-amber-400">
        <Loader2 className="w-6 h-6 animate-spin" />
        <span className="absolute -top-0.5 -right-0.5 flex h-3 w-3">
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-amber-400 opacity-75" />
          <span className="relative inline-flex rounded-full h-3 w-3 bg-amber-400" />
        </span>
      </div>
      <div className="space-y-1">
        <div className="text-sm font-bold text-slate-100 flex items-center justify-center gap-2">
          <Radio className="w-4 h-4 text-amber-400" />
          <span>系統資料載入中，正在向證交所與櫃買中心同步最新數據，請稍候...</span>
        </div>
        {message && (
          <div className="text-xs font-mono text-amber-300/80">{message}</div>
        )}
        <div className="text-[11px] text-slate-500">
          初始化完成後將自動顯示完整看盤資料（每 3 秒自動檢查）
        </div>
      </div>
    </div>
  );
}
