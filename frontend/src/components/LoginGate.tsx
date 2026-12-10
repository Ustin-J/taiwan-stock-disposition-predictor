"use client";

import React, { useEffect, useState } from "react";
import { Activity, ShieldAlert } from "lucide-react";
import { getGoogleLoginUrl } from "@/lib/api";

const ERROR_MESSAGES: Record<string, string> = {
  unauthorized: "此 Gmail 帳號無存取權限，請確認您的帳號已加入白名單。",
  oauth_not_configured: "後端尚未設定 GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET 環境變數。",
  oauth_denied: "Google 授權已取消，請重新登入。",
  oauth_failed: "Google 登入驗證失敗，請稍後再試。",
  invalid_state: "登入狀態驗證逾時，請重新點擊登入。",
  missing_email: "無法從 Google 帳號取得 Email 資訊。",
};

export function LoginGate() {
  const [errorCode, setErrorCode] = useState<string | null>(null);

  useEffect(() => {
    if (typeof window !== "undefined") {
      const sp = new URLSearchParams(window.location.search);
      const err = sp.get("error");
      if (err) setErrorCode(err);
    }
  }, []);

  const errorText = errorCode
    ? ERROR_MESSAGES[errorCode] || `登入發生錯誤 (${errorCode})`
    : null;

  return (
    <div className="min-h-screen bg-[#0B0E14] text-slate-100 flex items-center justify-center px-4">
      <div className="w-full max-w-md rounded-2xl bg-[#12161F] border border-[#1F2737] shadow-2xl shadow-black/70 p-7 sm:p-8 space-y-6">
        <div className="flex flex-col items-center text-center space-y-3">
          <div className="flex items-center justify-center w-12 h-12 rounded-xl bg-amber-500/15 border border-amber-500/30 text-amber-400">
            <Activity className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-lg font-bold tracking-wide text-slate-100">
              台股處置預測終端
            </h1>
            <p className="text-xs font-mono text-amber-400 mt-0.5">
              Taiwan Stock Disposition Predictor
            </p>
          </div>
          <p className="text-xs text-slate-400 leading-relaxed">
            TWSE / TPEx 注意股聽牌倒推 · 處置進度監控 · 處置前後量化統計
          </p>
        </div>

        {errorText && (
          <div className="flex items-start gap-2 px-3.5 py-2.5 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs">
            <ShieldAlert className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
            <span>{errorText}</span>
          </div>
        )}

        <a
          href={getGoogleLoginUrl()}
          className="w-full flex items-center justify-center gap-3 px-4 py-3 rounded-xl bg-slate-100 hover:bg-white text-slate-900 font-semibold text-sm transition-colors shadow-sm"
        >
          <svg className="w-5 h-5" viewBox="0 0 24 24" aria-hidden="true">
            <path
              fill="#4285F4"
              d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
            />
            <path
              fill="#34A853"
              d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.37 24 12 24Z"
            />
            <path
              fill="#FBBC05"
              d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"
            />
            <path
              fill="#EA4335"
              d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.37 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"
            />
          </svg>
          <span>使用 Google (Gmail) 帳號登入</span>
        </a>

        <p className="text-[11px] text-center text-slate-500">
          僅限授權之 Gmail 帳號存取 · 7 日安全簽章 Cookie Session
        </p>
      </div>
    </div>
  );
}
