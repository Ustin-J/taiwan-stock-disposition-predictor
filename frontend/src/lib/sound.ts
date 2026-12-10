const SOUND_STORAGE_KEY = "tw_disp_sound_enabled";

let sharedAudioCtx: AudioContext | null = null;
let unlockBound = false;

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
  const ctx = getAudioContext();
  if (ctx && ctx.state === "suspended") {
    ctx.resume().catch(() => {});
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
