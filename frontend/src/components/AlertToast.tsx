"use client";

import React from "react";
import { AlertTriangle, X } from "lucide-react";
import type { AlertItem } from "@/types/api";

interface AlertToastProps {
  toasts: AlertItem[];
  onDismiss: (id: number) => void;
}

export function AlertToast({ toasts, onDismiss }: AlertToastProps) {
  if (toasts.length === 0) return null;

  return (
    <div className="fixed top-16 right-4 z-50 flex flex-col gap-2 w-80 sm:w-96 pointer-events-none">
      {toasts.map((toast) => {
        const isVolumeSpike = toast.alert_type === "VOLUME_SPIKE";
        const isSunset = toast.alert_type === "SUNSET_DROP";
        const isMa20Pullback = toast.alert_type === "MA20_PULLBACK";
        return (
          <div
            key={toast.id}
            className={`pointer-events-auto rounded-xl bg-[#161C28] border shadow-2xl shadow-black/80 p-3.5 flex items-start gap-3 animate-in fade-in slide-in-from-right-4 ${
              isVolumeSpike
                ? "border-orange-400/60"
                : isSunset
                ? "border-fuchsia-400/50"
                : isMa20Pullback
                ? "border-cyan-400/50"
                : "border-amber-500/50"
            }`}
          >
            <div
              className={`p-1.5 rounded-lg shrink-0 mt-0.5 ${
                isVolumeSpike
                  ? "bg-orange-500/20 text-orange-300"
                  : isSunset
                  ? "bg-fuchsia-500/15 text-fuchsia-300"
                  : isMa20Pullback
                  ? "bg-cyan-500/15 text-cyan-300"
                  : "bg-amber-500/15 text-amber-400"
              }`}
            >
              <AlertTriangle className="w-4 h-4" />
            </div>
            <div className="flex-1 min-w-0">
              <div
                className={`text-xs font-bold truncate ${
                  isVolumeSpike
                    ? "text-orange-300"
                    : isSunset
                    ? "text-fuchsia-300"
                    : isMa20Pullback
                    ? "text-cyan-300"
                    : "text-amber-400"
                }`}
              >
                {toast.title}
              </div>
              <p className="text-xs text-slate-300 mt-1 leading-relaxed">
                {toast.message}
              </p>
            </div>
            <button
              onClick={() => onDismiss(toast.id)}
              className="text-slate-500 hover:text-slate-200 shrink-0 cursor-pointer"
              aria-label="關閉提示"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
