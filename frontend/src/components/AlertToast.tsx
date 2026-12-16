"use client";

import React from "react";
import { AlertTriangle, X } from "lucide-react";
import type { AlertItem } from "@/types/api";

interface AlertToastProps {
  toasts: AlertItem[];
  onDismiss: (id: number) => void;
}

function getToastStyle(alertType: string) {
  switch (alertType) {
    case "PREDICTION_REACHED":
      return {
        border: "border-rose-500/60",
        icon: "bg-rose-500/20 text-amber-300",
        title: "text-amber-300",
      };
    case "VOLUME_SPIKE":
      return {
        border: "border-orange-400/60",
        icon: "bg-orange-500/20 text-orange-300",
        title: "text-orange-300",
      };
    case "SUNSET_DROP":
      return {
        border: "border-fuchsia-400/50",
        icon: "bg-fuchsia-500/15 text-fuchsia-300",
        title: "text-fuchsia-300",
      };
    case "MA20_PULLBACK":
      return {
        border: "border-cyan-400/50",
        icon: "bg-cyan-500/15 text-cyan-300",
        title: "text-cyan-300",
      };
    default:
      return {
        border: "border-amber-500/50",
        icon: "bg-amber-500/15 text-amber-400",
        title: "text-amber-400",
      };
  }
}

export function AlertToast({ toasts, onDismiss }: AlertToastProps) {
  const visibleToasts = toasts.filter(
    (toast) => toast.alert_type !== "OFFICIAL_ATTENTION"
  );
  if (visibleToasts.length === 0) return null;

  return (
    <div className="fixed top-16 right-4 z-50 flex flex-col gap-2 w-80 sm:w-96 pointer-events-none">
      {visibleToasts.map((toast) => {
        const style = getToastStyle(toast.alert_type);
        return (
          <div
            key={toast.id}
            className={`pointer-events-auto rounded-xl bg-[#161C28] border shadow-2xl shadow-black/80 p-3.5 flex items-start gap-3 animate-in fade-in slide-in-from-right-4 ${style.border}`}
          >
            <div className={`p-1.5 rounded-lg shrink-0 mt-0.5 ${style.icon}`}>
              <AlertTriangle className="w-4 h-4" />
            </div>
            <div className="flex-1 min-w-0">
              <div className={`text-xs font-bold truncate ${style.title}`}>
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
