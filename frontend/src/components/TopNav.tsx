"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  Bell,
  Check,
  CheckCheck,
  Database,
  Flame,
  Lock,
  LogOut,
  Newspaper,
  BarChart3,
  Radio,
  RefreshCw,
  Swords,
  TrendingUp,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import type { AlertItem, AuthUser } from "@/types/api";
import type { DataSourceMode } from "@/lib/api";

export type ActiveTab = "market" | "predictions" | "dispositions" | "daily-report" | "stats" | "double-blade";

interface TopNavProps {
  activeTab: ActiveTab;
  onTabChange: (tab: ActiveTab) => void;
  alerts: AlertItem[];
  unreadCount: number;
  onMarkRead: (id: number) => void;
  onMarkAllRead: () => void;
  dataSource: DataSourceMode;
  quoteSource?: string | null;
  forceMock: boolean;
  onToggleForceMock: () => void;
  isMarketOpen: boolean;
  isLiveQuote?: boolean;
  lastPolled?: string;
  onManualRefresh?: () => void;
  isRefreshing?: boolean;
  soundEnabled: boolean;
  onToggleSound: () => void;
  onTestVoice?: () => void;
  user?: AuthUser | null;
  onLogout?: () => void;
  doubleBladeStrictCount?: number;
}

const TABS: { id: ActiveTab; label: string; icon: React.ReactNode }[] = [
  {
    id: "predictions",
    label: "🔥 注意預測",
    icon: <Flame className="w-4 h-4" />,
  },
  {
    id: "dispositions",
    label: "🔒 處置坐牢中",
    icon: <Lock className="w-4 h-4" />,
  },
  {
    id: "daily-report",
    label: "📰 處置日報",
    icon: <Newspaper className="w-4 h-4" />,
  },
  {
    id: "stats",
    label: "📊 處置前後統計",
    icon: <BarChart3 className="w-4 h-4" />,
  },
  {
    id: "double-blade",
    label: "⚔️ 雙刀戰法",
    icon: <Swords className="w-4 h-4" />,
  },
  {
    id: "market",
    label: "大盤",
    icon: <TrendingUp className="w-4 h-4" />,
  },
];

type AlertCategoryFilter = "ALL" | "STRATEGY" | "DISPOSITION" | "REACHED" | "SPIKE";

const ALERT_CATEGORY_TYPES: Record<Exclude<AlertCategoryFilter, "ALL">, ReadonlySet<string>> = {
  STRATEGY: new Set([
    "STRATEGY_SIGNAL",
    "PRODIGAL_RETURN",
    "SUNSET_DROP",
    "MA20_PULLBACK",
    "COMEBACK",
  ]),
  DISPOSITION: new Set(["OFFICIAL_DISPOSITION"]),
  REACHED: new Set(["PREDICTION_REACHED", "TINGPAI_REACHED"]),
  SPIKE: new Set(["VOLUME_SPIKE"]),
};

const ALERT_FILTER_PILLS: { id: AlertCategoryFilter; label: string }[] = [
  { id: "ALL", label: "全部" },
  { id: "STRATEGY", label: "四大策略" },
  { id: "DISPOSITION", label: "確定處置" },
  { id: "REACHED", label: "盤中達標" },
  { id: "SPIKE", label: "爆量監控" },
];

function isAllowedAlertType(alertType: string): boolean {
  if (alertType === "OFFICIAL_ATTENTION") return false;
  return (
    ALERT_CATEGORY_TYPES.STRATEGY.has(alertType) ||
    ALERT_CATEGORY_TYPES.DISPOSITION.has(alertType) ||
    ALERT_CATEGORY_TYPES.REACHED.has(alertType) ||
    ALERT_CATEGORY_TYPES.SPIKE.has(alertType)
  );
}

function getAlertBadgeStyle(alertType: string) {
  switch (alertType) {
    case "OFFICIAL_DISPOSITION":
      return "bg-red-600/25 text-red-300 border-red-500/50";
    case "PREDICTION_REACHED":
      return "bg-rose-500/20 text-amber-300 border-red-500/60";
    case "STRATEGY_SIGNAL":
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/35";
    case "VOLUME_SPIKE":
      return "bg-orange-500/20 text-orange-300 border-orange-400/50";
    case "SUNSET_DROP":
      return "text-fuchsia-300 bg-fuchsia-500/15 border-fuchsia-400/40";
    case "PRODIGAL_RETURN":
      return "bg-emerald-500/15 text-emerald-400 border-emerald-500/30";
    case "MA20_PULLBACK":
      return "bg-cyan-500/15 text-cyan-300 border-cyan-400/40";
    case "COMEBACK":
      return "bg-red-500/15 text-red-400 border-red-500/30";
    case "TINGPAI_REACHED":
      return "bg-amber-500/15 text-amber-400 border-amber-500/30";
    default:
      return "bg-slate-700/40 text-slate-300 border-slate-600/40";
  }
}

function formatTime(iso: string) {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const tz = "Asia/Taipei";
    const dDate = d.toLocaleDateString("en-CA", { timeZone: tz });
    const nowDate = new Date().toLocaleDateString("en-CA", { timeZone: tz });
    const hhmm = d.toLocaleTimeString("zh-TW", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    if (dDate === nowDate) return hhmm;
    const [, mm, dd] = dDate.split("-");
    return `${mm}/${dd} ${hhmm}`;
  } catch {
    return iso;
  }
}

export function TopNav({
  activeTab,
  onTabChange,
  alerts,
  unreadCount,
  onMarkRead,
  onMarkAllRead,
  dataSource,
  quoteSource,
  forceMock,
  onToggleForceMock,
  isMarketOpen,
  isLiveQuote = true,
  lastPolled,
  onManualRefresh,
  isRefreshing = false,
  soundEnabled,
  onToggleSound,
  onTestVoice,
  user,
  onLogout,
  doubleBladeStrictCount = 0,
}: TopNavProps) {
  const [notifOpen, setNotifOpen] = useState(false);
  const [alertFilter, setAlertFilter] = useState<AlertCategoryFilter>("ALL");
  const dropdownRef = useRef<HTMLDivElement>(null);

  const allowedAlerts = alerts.filter((alert) => isAllowedAlertType(alert.alert_type));
  const filteredAlerts =
    alertFilter === "ALL"
      ? allowedAlerts
      : allowedAlerts.filter((alert) => ALERT_CATEGORY_TYPES[alertFilter].has(alert.alert_type));

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (
        dropdownRef.current &&
        !dropdownRef.current.contains(e.target as Node)
      ) {
        setNotifOpen(false);
      }
    }
    if (notifOpen) {
      document.addEventListener("mousedown", handleClickOutside);
    }
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [notifOpen]);

  return (
    <header className="sticky top-0 z-40 border-b border-[#1F2737] bg-[#0B0E14]/95 backdrop-blur-md">
      <div className="max-w-[1600px] mx-auto px-4 sm:px-6">
        <div className="flex items-center justify-between h-14 gap-4">
          {/* Brand */}
          <div className="flex items-center gap-3 shrink-0">
            <div className="flex items-center justify-center w-8 h-8 rounded-lg bg-amber-500/15 border border-amber-500/30 text-amber-400">
              <Activity className="w-4 h-4" />
            </div>
            <div className="leading-tight">
              <div className="text-sm font-bold tracking-wide text-slate-100 flex items-center gap-2">
                <span>台股處置預測終端</span>
                <span className="hidden sm:inline-block text-[10px] font-mono px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-400 border border-amber-500/30">
                  QUANT v1.0
                </span>
              </div>
              <div className="text-[11px] text-slate-400 hidden sm:block">
                Taiwan Stock Disposition Predictor
              </div>
            </div>
          </div>

          {/* Desktop Tabs */}
          <nav className="hidden lg:flex items-center gap-1 bg-[#12161F] p-1 rounded-lg border border-[#1F2737]">
            {TABS.map((tab) => {
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  onClick={() => onTabChange(tab.id)}
                  className={`px-3.5 py-1.5 rounded-md text-xs font-medium transition-all flex items-center gap-1.5 cursor-pointer ${
                    isActive
                      ? "bg-amber-500/20 text-amber-400 border border-amber-500/40 shadow-sm"
                      : "text-slate-400 hover:text-slate-200 hover:bg-[#181D29] border border-transparent"
                  }`}
                >
                  {tab.id === "market" && tab.icon}
                  <span>{tab.label}</span>
                  {tab.id === "double-blade" && doubleBladeStrictCount > 0 && (
                    <span className="inline-flex items-center justify-center min-w-[18px] h-[18px] px-1.5 rounded-full bg-emerald-500 text-slate-950 text-[10px] font-bold font-mono tabular-nums shadow-sm shadow-emerald-500/40">
                      {doubleBladeStrictCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Right Status + Notification Center */}
          <div className="flex items-center gap-2.5 shrink-0">
            {/* Market Open Pill */}
            <div
              className={`hidden sm:flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-medium border ${
                isMarketOpen && !isLiveQuote
                  ? "bg-amber-500/15 text-amber-300 border-amber-500/40"
                  : isMarketOpen
                    ? "bg-red-500/10 text-red-400 border-red-500/30"
                    : "bg-slate-800/70 text-slate-400 border-slate-700"
              }`}
            >
              <Radio
                className={`w-3 h-3 ${
                  isMarketOpen && !isLiveQuote
                    ? "text-amber-400"
                    : isMarketOpen
                      ? "animate-pulse text-red-400"
                      : "text-slate-500"
                }`}
              />
              <span>{isMarketOpen ? "盤中交易" : "已收盤"}</span>
              {isMarketOpen && !isLiveQuote ? (
                <span className="hidden xl:inline font-mono text-[10px] text-amber-300 border-l border-amber-500/40 pl-1.5 ml-0.5">
                  即時報價異常（目前為昨日收盤）
                </span>
              ) : (
                lastPolled && (
                  <span className="hidden xl:inline font-mono text-[10px] text-slate-300 border-l border-slate-700 pl-1.5 ml-0.5">
                    {quoteSource === "yuanta" ? "每 2 秒更新" : "每 15 秒更新"} · {lastPolled}
                  </span>
                )
              )}
              {onManualRefresh && (
                <button
                  type="button"
                  onClick={onManualRefresh}
                  title="手動立即刷新最新報價"
                  aria-label="手動立即刷新最新報價"
                  className="ml-0.5 p-0.5 rounded hover:bg-slate-700/60 text-slate-300 hover:text-amber-300 transition-colors cursor-pointer"
                >
                  <RefreshCw className={`w-3 h-3 ${isRefreshing ? "animate-spin text-amber-400" : ""}`} />
                </button>
              )}
            </div>

            {/* Data Source Status (Live API or Error) */}
            <div
              title="後端 FastAPI 即時連線狀態"
              className={`flex items-center gap-1.5 px-2 sm:px-2.5 py-1 rounded-full text-[11px] font-medium border ${
                dataSource === "live"
                  ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/30"
                  : "bg-red-500/10 text-red-400 border-red-500/30"
              }`}
            >
              <Database className="w-3 h-3" />
              <span className="hidden md:inline">{dataSource === "live" ? "API 即時連線" : "API 連線異常"}</span>
            </div>

            {/* Quote Source Pill (元大即時 vs 公開來源) */}
            {quoteSource && (
              <div
                title={quoteSource === "yuanta" ? "行情來源：元大 SPARK API 即時報價" : "行情來源：公開免費報價（TWSE/TPEx MIS + Yahoo）"}
                className={`hidden md:flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-medium border ${
                  quoteSource === "yuanta"
                    ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/40"
                    : "bg-slate-800/70 text-slate-400 border-slate-700"
                }`}
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    quoteSource === "yuanta" ? "bg-emerald-400" : "bg-slate-500"
                  }`}
                />
                <span>{quoteSource === "yuanta" ? "元大即時" : "公開來源"}</span>
              </div>
            )}

            {/* Sound Toggle & Test Chime */}
            <button
              onClick={onToggleSound}
              title={soundEnabled ? "策略通知音效：開啟（點擊靜音）" : "策略通知音效：靜音（點擊開啟並試聽）"}
              aria-label={soundEnabled ? "靜音策略通知音效" : "開啟並試聽策略通知音效"}
              className={`flex items-center justify-center w-8 h-8 rounded-lg border transition-colors cursor-pointer ${
                soundEnabled
                  ? "bg-amber-500/15 text-amber-400 border-amber-500/30 hover:bg-amber-500/25"
                  : "bg-[#12161F] text-slate-500 border-[#1F2737] hover:text-slate-300"
              }`}
            >
              {soundEnabled ? (
                <Volume2 className="w-4 h-4" />
              ) : (
                <VolumeX className="w-4 h-4" />
              )}
            </button>

            {/* Notification Bell */}
            <div className="relative" ref={dropdownRef}>
              <button
                onClick={() => setNotifOpen((v) => !v)}
                className={`relative flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer ${
                  notifOpen
                    ? "bg-[#181D29] text-amber-400 border-amber-500/40"
                    : "bg-[#12161F] text-slate-200 border-[#1F2737] hover:border-slate-600"
                }`}
                aria-label="通知中心"
              >
                <Bell className="w-4 h-4" />
                <span className="hidden sm:inline">通知</span>
                {unreadCount > 0 && (
                  <span className="inline-flex items-center justify-center min-w-[18px] h-[18px] px-1 rounded-full bg-red-500 text-white text-[10px] font-bold font-mono tabular-nums">
                    {unreadCount > 99 ? "99+" : unreadCount}
                  </span>
                )}
              </button>

              {/* Notification Drawer / Dropdown */}
              {notifOpen && (
                <div className="absolute right-0 mt-2 w-[92vw] max-w-md max-h-[75vh] flex flex-col rounded-xl bg-[#12161F] border border-[#263145] shadow-2xl shadow-black/70 overflow-hidden z-50">
                  <div className="flex items-center justify-between px-4 py-3 border-b border-[#1F2737] bg-[#161B26]">
                    <div className="flex items-center gap-2">
                      <Bell className="w-4 h-4 text-amber-400" />
                      <span className="text-sm font-semibold text-slate-100">
                        策略警示通知中心
                      </span>
                      {unreadCount > 0 && (
                        <span className="text-[11px] px-1.5 py-0.5 rounded bg-red-500/20 text-red-400 font-mono">
                          {unreadCount} 未讀
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      {onTestVoice && (
                        <button
                          onClick={onTestVoice}
                          title="試聽「噔噔 + 中文語音播報」"
                          className="flex items-center gap-1 px-2 py-0.5 rounded bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 border border-amber-500/30 text-[11px] font-medium cursor-pointer"
                        >
                          <Volume2 className="w-3 h-3" />
                          <span>測試語音</span>
                        </button>
                      )}
                      {unreadCount > 0 && (
                        <button
                          onClick={onMarkAllRead}
                          className="flex items-center gap-1 text-[11px] text-amber-400 hover:text-amber-300 cursor-pointer"
                        >
                          <CheckCheck className="w-3.5 h-3.5" />
                          <span>全部已讀</span>
                        </button>
                      )}
                      <button
                        onClick={() => setNotifOpen(false)}
                        className="text-slate-400 hover:text-slate-200 cursor-pointer"
                      >
                        <X className="w-4 h-4" />
                      </button>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 px-4 py-2 border-b border-[#1F2737] bg-[#131822]">
                    {ALERT_FILTER_PILLS.map((pill) => {
                      const isActive = alertFilter === pill.id;
                      return (
                        <button
                          key={pill.id}
                          type="button"
                          onClick={() => setAlertFilter(pill.id)}
                          className={`px-2 py-0.5 rounded-full text-[11px] font-medium border transition-colors cursor-pointer ${
                            isActive
                              ? "bg-amber-500/20 text-amber-300 border-amber-500/40"
                              : "bg-[#12161F] text-slate-400 border-[#263145] hover:text-slate-200 hover:border-slate-500"
                          }`}
                        >
                          {pill.label}
                        </button>
                      );
                    })}
                  </div>

                  <div className="overflow-y-auto divide-y divide-[#1F2737]">
                    {filteredAlerts.length === 0 ? (
                      <div className="py-10 text-center text-xs text-slate-500">
                        目前尚無策略警示通知
                      </div>
                    ) : (
                      filteredAlerts.map((alert) => (
                        <div
                          key={alert.id}
                          className={`px-4 py-3 transition-colors ${
                            alert.is_read
                              ? "bg-[#12161F] opacity-65"
                              : "bg-[#171E2C] hover:bg-[#1B2333]"
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span
                                className={`text-[11px] font-semibold px-1.5 py-0.5 rounded border ${getAlertBadgeStyle(
                                  alert.alert_type
                                )}`}
                              >
                                {alert.title}
                              </span>
                              {!alert.is_read && (
                                <span className="w-2 h-2 rounded-full bg-red-500 shrink-0" />
                              )}
                            </div>
                            <span className="text-[11px] font-mono text-slate-500 shrink-0 whitespace-nowrap">
                              {formatTime(alert.triggered_at)}
                            </span>
                          </div>
                          <p className="mt-1.5 text-xs text-slate-300 leading-relaxed">
                            {alert.message}
                          </p>
                          {!alert.is_read && (
                            <div className="mt-2 flex justify-end">
                              <button
                                onClick={() => onMarkRead(alert.id)}
                                className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-amber-400 cursor-pointer"
                              >
                                <Check className="w-3 h-3" />
                                <span>標記已讀</span>
                              </button>
                            </div>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* User Profile & Logout */}
            {user && (
              <div className="flex items-center gap-1.5 pl-1 border-l border-[#1F2737]">
                {user.picture ? (
                  <img
                    src={user.picture}
                    alt={user.name}
                    className="w-7 h-7 rounded-full border border-[#263145] object-cover"
                    referrerPolicy="no-referrer"
                  />
                ) : (
                  <div className="w-7 h-7 rounded-full bg-amber-500/20 border border-amber-500/40 text-amber-300 flex items-center justify-center text-xs font-bold">
                    {(user.email || "U")[0].toUpperCase()}
                  </div>
                )}
                <span className="hidden xl:inline text-[11px] text-slate-300 max-w-[140px] truncate" title={user.email}>
                  {user.email}
                </span>
                {onLogout && (
                  <button
                    onClick={onLogout}
                    title="登出"
                    aria-label="登出"
                    className="flex items-center gap-1 px-2 py-1.5 rounded-lg bg-[#12161F] hover:bg-red-500/15 text-slate-400 hover:text-red-400 border border-[#1F2737] hover:border-red-500/30 text-[11px] transition-colors cursor-pointer"
                  >
                    <LogOut className="w-3.5 h-3.5" />
                    <span className="hidden sm:inline">登出</span>
                  </button>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Mobile / Tablet Tabs */}
        <div className="flex lg:hidden items-center gap-1 pb-2.5 overflow-x-auto">
          {TABS.map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => onTabChange(tab.id)}
                className={`px-3 py-1.5 rounded-md text-xs font-medium whitespace-nowrap transition-all cursor-pointer ${
                  isActive
                    ? "bg-amber-500/20 text-amber-400 border border-amber-500/40"
                    : "text-slate-400 hover:text-slate-200 bg-[#12161F] border border-[#1F2737]"
                }`}
              >
                <span className="inline-flex items-center gap-1.5">
                  {tab.id === "market" && tab.icon}
                  <span>{tab.label}</span>
                  {tab.id === "double-blade" && doubleBladeStrictCount > 0 && (
                    <span className="inline-flex items-center justify-center min-w-[16px] h-[16px] px-1 rounded-full bg-emerald-500 text-slate-950 text-[10px] font-bold font-mono tabular-nums">
                      {doubleBladeStrictCount}
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </header>
  );
}
