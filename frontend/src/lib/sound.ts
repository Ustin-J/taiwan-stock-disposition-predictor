import type { AlertItem } from "@/types/api";

const SOUND_STORAGE_KEY = "tw_disp_sound_enabled";
const SEEN_EVENTS_STORAGE_KEY = "tw_disp_seen_events_v1";
const SEEN_RETENTION_MS = 7 * 24 * 60 * 60 * 1000; // 7 days

const INTRADAY_VOICE_ALERT_TYPES = new Set<string>([
  "STRATEGY_SIGNAL",
  "VOLUME_SPIKE",
  "SUNSET_DROP",
  "PRODIGAL_RETURN",
  "MA20_PULLBACK",
  "COMEBACK",
  "PREDICTION_REACHED",
  "TINGPAI_REACHED",
  "BUY_SIGNAL",
  "SELL_SIGNAL",
]);

export function getTaiwanTodayStr(): string {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Taipei",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

export function isTaiwanMarketOpenNow(): boolean {
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: "Asia/Taipei",
      weekday: "short",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(new Date());
    const map: Record<string, string> = {};
    for (const p of parts) {
      map[p.type] = p.value;
    }
    const weekday = map.weekday || "";
    if (!["Mon", "Tue", "Wed", "Thu", "Fri"].includes(weekday)) {
      return false;
    }
    const hh = Number(map.hour ?? -1);
    const mm = Number(map.minute ?? -1);
    if (!Number.isFinite(hh) || !Number.isFinite(mm)) return false;
    const mins = hh * 60 + mm;
    return mins >= 9 * 60 && mins <= 13 * 60 + 30;
  } catch {
    return false;
  }
}

export function isVoiceEligibleAlert(alert: AlertItem): boolean {
  if (!isTaiwanMarketOpenNow()) return false;
  if (alert.silent === true || alert.voice_enabled === false) return false;
  if (!INTRADAY_VOICE_ALERT_TYPES.has(alert.alert_type)) return false;
  const todayTw = getTaiwanTodayStr();
  const trigDate = (alert.triggered_at || "").slice(0, 10);
  if (trigDate && trigDate !== todayTw) return false;
  return true;
}

const DIGIT_ZH: Record<string, string> = {
  "0": "零",
  "1": "一",
  "2": "二",
  "3": "三",
  "4": "四",
  "5": "五",
  "6": "六",
  "7": "七",
  "8": "八",
  "9": "九",
};

let sharedAudioCtx: AudioContext | null = null;
let unlockBound = false;
let hasUserInteracted = false;
let pendingSpeechQueue: string[] = [];
let activeSpeechQueue: string[] = [];
let isSpeakingQueue = false;

function getAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  if (!sharedAudioCtx) {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioCtx) return null;
    sharedAudioCtx = new AudioCtx();
  }
  return sharedAudioCtx;
}

export function unlockAudioContext(): void {
  hasUserInteracted = true;
  const ctx = getAudioContext();
  if (ctx && ctx.state === "suspended") {
    ctx.resume().catch(() => {});
  }
  if (pendingSpeechQueue.length > 0 && getSoundEnabled() && isTaiwanMarketOpenNow()) {
    const queued = [...pendingSpeechQueue];
    pendingSpeechQueue = [];
    speakChimeThenQueue(queued);
  } else if (!isTaiwanMarketOpenNow()) {
    pendingSpeechQueue = [];
  }
}

export function initAudioUnlockListener(): () => void {
  if (typeof window === "undefined" || unlockBound) {
    return () => {};
  }
  const onFirstInteract = () => {
    unlockAudioContext();
    window.removeEventListener("pointerdown", onFirstInteract);
    window.removeEventListener("keydown", onFirstInteract);
    unlockBound = false;
  };
  unlockBound = true;
  window.addEventListener("pointerdown", onFirstInteract, { passive: true });
  window.addEventListener("keydown", onFirstInteract, { passive: true });
  return () => {
    window.removeEventListener("pointerdown", onFirstInteract);
    window.removeEventListener("keydown", onFirstInteract);
    unlockBound = false;
  };
}

export function getSoundEnabled(): boolean {
  if (typeof window === "undefined") return true;
  try {
    const raw = window.localStorage.getItem(SOUND_STORAGE_KEY);
    return raw === null ? true : raw === "true";
  } catch {
    return true;
  }
}

export function setSoundEnabledStorage(enabled: boolean): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(SOUND_STORAGE_KEY, String(enabled));
  } catch {
    // Ignore storage errors
  }
}

function readSeenEventMap(): Record<string, number> {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(SEEN_EVENTS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, number>;
    const cutoff = Date.now() - SEEN_RETENTION_MS;
    const pruned: Record<string, number> = {};
    for (const [k, ts] of Object.entries(parsed)) {
      if (typeof ts === "number" && ts >= cutoff) {
        pruned[k] = ts;
      }
    }
    return pruned;
  } catch {
    return {};
  }
}

export function getSeenEventIds(): Set<string> {
  return new Set(Object.keys(readSeenEventMap()));
}

export function markEventsSeen(eventKeys: string[]): void {
  if (typeof window === "undefined" || eventKeys.length === 0) return;
  try {
    const map = readSeenEventMap();
    const now = Date.now();
    for (const k of eventKeys) {
      if (k) map[k] = now;
    }
    window.localStorage.setItem(SEEN_EVENTS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    // Ignore storage errors
  }
}

export function getAlertEventKey(alert: AlertItem): string {
  if (alert.event_key) return alert.event_key;
  const datePart = (alert.triggered_at || "").slice(0, 10) || "unknown";
  return `${alert.alert_type.toLowerCase()}_${alert.stock_id}_${datePart}`;
}

export function digitsToChinese(code: string): string {
  return (code || "")
    .trim()
    .split("")
    .map((ch) => DIGIT_ZH[ch] ?? ch)
    .join("");
}

export function buildAlertSpeechText(alert: AlertItem): string {
  if (alert.speech_text) return alert.speech_text;
  const zhCode = digitsToChinese(alert.stock_id);
  switch (alert.alert_type) {
    case "OFFICIAL_DISPOSITION": {
      const daysMatch = alert.message.match(/關(\d+)天/);
      const days = daysMatch ? (daysMatch[1] === "7" ? "七" : "五") : "五";
      return `${alert.stock_name}，${zhCode}，官方公告確定處置，關${days}天`;
    }
    case "OFFICIAL_ATTENTION":
      return `${alert.stock_name}，${zhCode}，官方列入注意股`;
    case "VOLUME_SPIKE":
      return `${alert.stock_name}，盤中爆量`;
    case "SUNSET_DROP":
      return `${alert.stock_name}，${zhCode}，日落西山`;
    case "PRODIGAL_RETURN":
      return `${alert.stock_name}，${zhCode}，浪子回頭`;
    case "MA20_PULLBACK":
      return `${alert.stock_name}，${zhCode}，柳暗花明`;
    case "COMEBACK":
      return `${alert.stock_name}，${zhCode}，東山再起`;
    case "PREDICTION_REACHED":
      return `${alert.stock_name}，${zhCode}，盤中達到注意預測目標`;
    case "STRATEGY_SIGNAL":
      return `${alert.stock_name}，${zhCode}，觸發策略訊號`;
    case "TINGPAI_REACHED":
      return `${alert.stock_name}，${zhCode}，盤中達到處置門檻`;
    default:
      return `${alert.stock_name}，${zhCode}，有新策略通知`;
  }
}

function scheduleTone(
  ctx: AudioContext,
  freq: number,
  startTime: number,
  duration: number,
  peakGain = 0.16
): void {
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = "sine";
  osc.frequency.setValueAtTime(freq, startTime);

  gain.gain.setValueAtTime(0.0001, startTime);
  gain.gain.linearRampToValueAtTime(peakGain, startTime + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, startTime + duration);

  osc.connect(gain);
  gain.connect(ctx.destination);

  osc.start(startTime);
  osc.stop(startTime + duration + 0.02);
}

/**
 * Play crisp two-tone ascending "噔—噔" notification chime:
 * D5 (587.33 Hz) for 0.12s -> 0.08s gap -> A5 (880.00 Hz) for 0.25s.
 */
export function playNotificationChime(): void {
  const ctx = getAudioContext();
  if (!ctx) return;
  const play = () => {
    const now = ctx.currentTime + 0.01;
    scheduleTone(ctx, 587.33, now, 0.12, 0.16);
    scheduleTone(ctx, 880.0, now + 0.12 + 0.08, 0.25, 0.18);
  };
  if (ctx.state === "suspended") {
    ctx.resume().then(play).catch(() => {});
  } else {
    play();
  }
}

function pickTaiwanVoice(): SpeechSynthesisVoice | null {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
  const voices = window.speechSynthesis.getVoices();
  if (!voices || voices.length === 0) return null;
  return (
    voices.find((v) => v.lang.toLowerCase() === "zh-tw" && v.name.includes("Google")) ||
    voices.find((v) => v.lang.toLowerCase() === "zh-tw") ||
    voices.find((v) => v.lang.toLowerCase().startsWith("zh")) ||
    null
  );
}

function pumpSpeechQueue(): void {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) {
    activeSpeechQueue = [];
    isSpeakingQueue = false;
    return;
  }
  if (activeSpeechQueue.length === 0) {
    isSpeakingQueue = false;
    return;
  }
  isSpeakingQueue = true;
  const text = activeSpeechQueue.shift()!;
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = "zh-TW";
  utter.rate = 1.05;
  utter.pitch = 1.0;
  const voice = pickTaiwanVoice();
  if (voice) utter.voice = voice;

  utter.onend = () => {
    pumpSpeechQueue();
  };
  utter.onerror = () => {
    pumpSpeechQueue();
  };
  window.speechSynthesis.speak(utter);
}

/**
 * Play "噔噔" chime first, then after ~450ms speak zh-TW TTS sequentially without overlap.
 * If more than 3 items are queued in a single batch, speak first 3 + "另有 N 筆新通知".
 */
export function speakChimeThenQueue(
  speechTexts: string[],
  options?: { forceTest?: boolean }
): void {
  if (typeof window === "undefined" || speechTexts.length === 0) return;
  if (!options?.forceTest && !isTaiwanMarketOpenNow()) return;

  const ctx = getAudioContext();
  if (!hasUserInteracted && ctx && ctx.state === "suspended") {
    pendingSpeechQueue = [...pendingSpeechQueue, ...speechTexts].slice(0, 10);
    return;
  }

  let batch = speechTexts.filter((s) => Boolean(s && s.trim()));
  if (batch.length === 0) return;
  if (batch.length > 3) {
    const extra = batch.length - 3;
    batch = [...batch.slice(0, 3), `另有 ${extra} 筆新通知`];
  }

  playNotificationChime();

  window.setTimeout(() => {
    if (!("speechSynthesis" in window)) return;
    activeSpeechQueue.push(...batch);
    if (!isSpeakingQueue) {
      pumpSpeechQueue();
    }
  }, 450);
}

const TEST_VOICE_SAMPLES = [
  "華通，二三一三，浪子回頭",
  "聯一光，三四四一，日落西山",
];
let testVoiceIdx = 0;

export function playTestVoiceChime(): void {
  hasUserInteracted = true;
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
  activeSpeechQueue = [];
  isSpeakingQueue = false;
  const sample = TEST_VOICE_SAMPLES[testVoiceIdx % TEST_VOICE_SAMPLES.length];
  testVoiceIdx += 1;
  speakChimeThenQueue([sample], { forceTest: true });
}
