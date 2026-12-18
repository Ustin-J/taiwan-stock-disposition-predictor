"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { AlertToast } from "@/components/AlertToast";
import { DailyReportTab } from "@/components/DailyReportTab";
import { DispositionsTab } from "@/components/DispositionsTab";
import { DoubleBladeTab } from "@/components/DoubleBladeTab";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { LoginGate } from "@/components/LoginGate";
import { MarketTab } from "@/components/market/MarketTab";
import { PredictionsTab } from "@/components/PredictionsTab";
import { StatsTab } from "@/components/StatsTab";
import { StockDetailModal } from "@/components/stock/StockDetailModal";
import { TopNav, type ActiveTab } from "@/components/TopNav";
import {
  getAlerts,
  getAuthMe,
  getDoubleBladePairs,
  logoutAuth,
  markAlertRead,
  markAllAlertsRead,
  type DataSourceMode,
} from "@/lib/api";
import {
  buildAlertSpeechText,
  getAlertEventKey,
  getSeenEventIds,
  getSoundEnabled,
  initAudioUnlockListener,
  isVoiceEligibleAlert,
  markEventsSeen,
  playNotificationChime,
  playTestVoiceChime,
  setSoundEnabledStorage,
  speakChimeThenQueue,
  unlockAudioContext,
} from "@/lib/sound";
import type { AlertItem, AuthUser } from "@/types/api";

export default function HomePage() {
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState<boolean>(true);
  const [activeTab, setActiveTab] = useState<ActiveTab>("predictions");
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [unreadCount, setUnreadCount] = useState<number>(0);
  const [toasts, setToasts] = useState<AlertItem[]>([]);
  const [dataSource, setDataSource] = useState<DataSourceMode>("live");
  const [quoteSource, setQuoteSource] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [forceMock, setForceMock] = useState<boolean>(false);
  const [isMarketOpen, setIsMarketOpen] = useState<boolean>(false);
  const [isLiveQuote, setIsLiveQuote] = useState<boolean>(true);
  const [lastPolled, setLastPolled] = useState<string>("");
  const [refreshSignal, setRefreshSignal] = useState<number>(0);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [soundEnabled, setSoundEnabled] = useState<boolean>(true);
  const [doubleBladeStrictCount, setDoubleBladeStrictCount] = useState<number>(0);
  const [selectedStockId, setSelectedStockId] = useState<string | null>(null);
  const soundEnabledRef = useRef<boolean>(true);

  useEffect(() => {
    const initialSound = getSoundEnabled();
    setSoundEnabled(initialSound);
    soundEnabledRef.current = initialSound;
    return initAudioUnlockListener();
  }, []);

  const handleToggleSound = useCallback(() => {
    setSoundEnabled((prev) => {
      const next = !prev;
      soundEnabledRef.current = next;
      setSoundEnabledStorage(next);
      if (next) {
        unlockAudioContext();
        playNotificationChime();
      }
      return next;
    });
  }, []);

  const processUnseenAlerts = useCallback((incoming: AlertItem[]) => {
    if (!incoming || incoming.length === 0) return;
    const seenSet = getSeenEventIds();
    const unseen = incoming.filter((a) => !seenSet.has(getAlertEventKey(a)));
    if (unseen.length === 0) return;

    markEventsSeen(unseen.map(getAlertEventKey));

    // Only intraday strategy/price-volume signals during 09:00-13:30 Mon-Fri trigger toast + chime + TTS.
    // Official TWSE/TPEx announcements (OFFICIAL_DISPOSITION, OFFICIAL_ATTENTION) stay silent in the drawer.
    const voiceAlerts = unseen.filter(isVoiceEligibleAlert);
    if (voiceAlerts.length === 0) return;

    setToasts((t) => [...voiceAlerts, ...t].slice(0, 4));

    if (soundEnabledRef.current) {
      speakChimeThenQueue(voiceAlerts.map(buildAlertSpeechText));
    }
  }, []);

  const loadAlerts = useCallback(async () => {
    try {
      const res = await getAlerts({ limit: 50 });
      const fetched = res.data.items || [];
      processUnseenAlerts(fetched);
      setAlerts(fetched);
      setUnreadCount(res.data.unread_count);
      setDataSource("live");
      setApiError(null);
    } catch (err) {
      setDataSource("error");
      setApiError(err instanceof Error ? err.message : String(err));
    }
  }, [processUnseenAlerts]);

  useEffect(() => {
    let cancelled = false;
    getAuthMe()
      .then((user) => {
        if (!cancelled) {
          setAuthUser(user);
          setAuthLoading(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAuthUser(null);
          setAuthLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleLogout = useCallback(async () => {
    await logoutAuth().catch(() => {});
    setAuthUser(null);
  }, []);

  useEffect(() => {
    if (!authUser) return;
    loadAlerts();
    fetch("/api/health", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((h) => {
        if (h && typeof h.quote_source === "string") {
          setQuoteSource(h.quote_source);
        }
      })
      .catch(() => {});
    getDoubleBladePairs(true)
      .then((res) => {
        setDoubleBladeStrictCount(res.data.strict_count ?? 0);
      })
      .catch(() => {
        // Ignore if double-blade endpoint is warming up or unavailable
      });
    const timer = setInterval(loadAlerts, 15000);
    return () => clearInterval(timer);
  }, [authUser, loadAlerts]);

  const handleNewAlerts = useCallback(
    (incoming: AlertItem[]) => {
      if (!incoming || incoming.length === 0) return;
      processUnseenAlerts(incoming);
      setAlerts((prev) => {
        const existingIds = new Set(prev.map((a) => a.id));
        const toPrepend = incoming.filter((a) => !existingIds.has(a.id));
        if (toPrepend.length === 0) return prev;
        setUnreadCount((c) => c + toPrepend.length);
        return [...toPrepend, ...prev];
      });
    },
    [processUnseenAlerts]
  );

  const handleMarkRead = useCallback(
    async (id: number) => {
      const res = await markAlertRead(id, forceMock);
      setAlerts((prev) =>
        prev.map((a) => (a.id === id ? { ...a, is_read: true } : a))
      );
      if (res.source === "live") {
        setUnreadCount(res.data.unread_count);
      } else {
        setUnreadCount((c) => Math.max(0, c - 1));
      }
    },
    [forceMock]
  );

  const handleMarkAllRead = useCallback(async () => {
    await markAllAlertsRead(forceMock);
    setAlerts((prev) => prev.map((a) => ({ ...a, is_read: true })));
    setUnreadCount(0);
  }, [forceMock]);

  const handleDismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const handleManualRefresh = useCallback(() => {
    setRefreshSignal((s) => s + 1);
    setIsRefreshing(true);
    setTimeout(() => setIsRefreshing(false), 700);
  }, []);

  if (authLoading) {
    return (
      <div className="min-h-screen bg-[#0B0E14] text-slate-400 flex items-center justify-center text-xs font-mono">
        驗證登入狀態中...
      </div>
    );
  }

  if (!authUser) {
    return (
      <ErrorBoundary>
        <LoginGate />
      </ErrorBoundary>
    );
  }

  return (
    <ErrorBoundary>
    <div className="min-h-screen flex flex-col bg-[#0B0E14]">
      <TopNav
        activeTab={activeTab}
        onTabChange={setActiveTab}
        alerts={alerts}
        unreadCount={unreadCount}
        onMarkRead={handleMarkRead}
        onMarkAllRead={handleMarkAllRead}
        dataSource={dataSource}
        quoteSource={quoteSource}
        forceMock={forceMock}
        onToggleForceMock={() => setForceMock((v) => !v)}
        isMarketOpen={isMarketOpen}
        isLiveQuote={isLiveQuote}
        lastPolled={lastPolled}
        onManualRefresh={handleManualRefresh}
        isRefreshing={isRefreshing}
        soundEnabled={soundEnabled}
        onToggleSound={handleToggleSound}
        onTestVoice={playTestVoiceChime}
        user={authUser}
        onLogout={handleLogout}
        doubleBladeStrictCount={doubleBladeStrictCount}
      />

      <AlertToast toasts={toasts} onDismiss={handleDismissToast} />

      <main className="flex-1 max-w-[1600px] w-full mx-auto px-4 sm:px-6 py-5">
        {apiError && (
          <div className="mb-4 px-4 py-3 rounded-lg bg-red-500/15 border border-red-500/40 text-red-300 text-xs font-mono">
            ⚠️ 後端 API 連線或資料抓取錯誤：{apiError}
          </div>
        )}
        {activeTab === "market" && (
          <MarketTab
            onDataSourceChange={setDataSource}
            onLastPolledChange={setLastPolled}
            refreshSignal={refreshSignal}
          />
        )}
        {activeTab === "predictions" && (
          <PredictionsTab
            forceMock={forceMock}
            quoteSource={quoteSource}
            onDataSourceChange={setDataSource}
            onMarketOpenChange={setIsMarketOpen}
            onLiveQuoteChange={setIsLiveQuote}
            onNewAlerts={handleNewAlerts}
            onLastPolledChange={setLastPolled}
            refreshSignal={refreshSignal}
            onSelectStock={setSelectedStockId}
          />
        )}
        {activeTab === "dispositions" && (
          <DispositionsTab
            forceMock={forceMock}
            quoteSource={quoteSource}
            onDataSourceChange={setDataSource}
            onLastPolledChange={setLastPolled}
            refreshSignal={refreshSignal}
            onSelectStock={setSelectedStockId}
          />
        )}
        {activeTab === "daily-report" && (
          <DailyReportTab
            forceMock={forceMock}
            onDataSourceChange={setDataSource}
            onSelectStock={setSelectedStockId}
          />
        )}
        {activeTab === "stats" && (
          <StatsTab
            forceMock={forceMock}
            onDataSourceChange={setDataSource}
            onSelectStock={setSelectedStockId}
          />
        )}
        {activeTab === "double-blade" && (
          <DoubleBladeTab
            onDataSourceChange={setDataSource}
            onStrictCountChange={setDoubleBladeStrictCount}
            onSelectStock={setSelectedStockId}
          />
        )}
      </main>
      <StockDetailModal
        stockId={selectedStockId}
        onClose={() => setSelectedStockId(null)}
      />
    </div>
    </ErrorBoundary>
  );
}
