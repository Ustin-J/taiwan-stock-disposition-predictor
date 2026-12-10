"use client";

import React from "react";

interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  ErrorBoundaryState
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error("Frontend ErrorBoundary caught:", error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-[#0B0E14] text-slate-100 p-6 flex items-center justify-center">
          <div className="max-w-2xl w-full rounded-xl bg-[#12161F] border border-red-500/40 p-6 space-y-3">
            <h2 className="text-base font-bold text-red-400">
              ⚠️ 前端渲染發生錯誤（Runtime Error）
            </h2>
            <p className="text-sm font-mono text-red-200 break-all">
              {this.state.error?.message || "Unknown client-side error"}
            </p>
            {this.state.error?.stack && (
              <pre className="text-[11px] font-mono text-slate-400 bg-[#0B0E14] p-3 rounded-lg overflow-auto max-h-60">
                {this.state.error.stack}
              </pre>
            )}
            <button
              onClick={() => window.location.reload()}
              className="px-4 py-2 rounded-lg bg-amber-500/20 text-amber-400 border border-amber-500/40 text-xs font-medium hover:bg-amber-500/30 cursor-pointer"
            >
              重新載入頁面
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
