"""Intraday Volume Spike Monitor for disposition stocks in strategy watch zones."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
import threading
from typing import Any, Optional

TZ_TAIPEI = timezone(timedelta(hours=8))

MONITORED_STRATEGY_TAGS = ("浪子回頭", "日落西山", "柳暗花明")
COOLDOWN_SECONDS = 300.0
SUPER_SPIKE_MULTIPLIER = 1.5
MIN_BASELINE_MATCHES = 3
BASELINE_WINDOW_SIZE = 10
VOLUME_MULTIPLIER_THRESHOLD = 3.0
ZSCORE_THRESHOLD = 2.5
MIN_LOTS_FLOOR = 20
MIN_AMOUNT_FLOOR_NTD = 3_000_000.0


@dataclass
class _StockIntradayState:
    last_cum_volume: int
    match_volumes: list[int] = field(default_factory=list)
    observed_low: Optional[float] = None
    last_trigger_ts: Optional[datetime] = None
    last_trigger_vol: Optional[int] = None


def _normalize_taipei_ts(timestamp: Optional[datetime]) -> datetime:
    if timestamp is None:
        return datetime.now(TZ_TAIPEI)
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=TZ_TAIPEI)
    return timestamp.astimezone(TZ_TAIPEI)


def is_prodigal_zone_hit(
    cum_return_pct: float,
    daily_change_pct: float,
    current_price: float = 0.0,
    limit_down_price: Optional[float] = None,
) -> bool:
    """Return True when a disposition stock hits the 浪子回頭 watch zone."""
    if cum_return_pct <= -10.0 or daily_change_pct <= -9.5:
        return True
    if (
        limit_down_price is not None
        and limit_down_price > 0
        and current_price > 0
        and current_price <= limit_down_price
    ):
        return True
    return False


class VolumeSpikeMonitor:
    """Thread-safe in-memory intraday volume spike detector for disposition strategy stocks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: dict[tuple[str, str], _StockIntradayState] = {}

    def reset(self) -> None:
        with self._lock:
            self._states.clear()

    def on_quote_tick(
        self,
        stock_id: str,
        stock_name: str,
        strategy_tags: list[str],
        price: float,
        change_pct: float,
        cum_volume: int,
        day_low: Optional[float] = None,
        timestamp: Optional[datetime] = None,
        market: str = "TWSE",
    ) -> Optional[dict[str, Any]]:
        """Process a single intraday quote tick and return an alert payload if a spike triggers.

        Can be fed by 15s /api/dispositions polling or directly by a Yuanta API tick callback.
        """
        active_tags: list[str] = []
        for tag in strategy_tags or []:
            if tag in MONITORED_STRATEGY_TAGS and tag not in active_tags:
                active_tags.append(tag)
        if not active_tags:
            return None

        if price is None or price <= 0 or cum_volume is None or cum_volume < 0:
            return None

        ts = _normalize_taipei_ts(timestamp)
        trade_date_str = ts.strftime("%Y-%m-%d")
        key = (trade_date_str, str(stock_id).strip())
        hhmm = ts.hour * 100 + ts.minute

        with self._lock:
            # Purge previous trading dates so memory stays bounded
            stale_keys = [k for k in self._states if k[0] != trade_date_str]
            for sk in stale_keys:
                del self._states[sk]

            state = self._states.get(key)
            if state is None:
                init_low = (
                    min(float(day_low), float(price))
                    if day_low is not None and float(day_low) > 0
                    else float(price)
                )
                self._states[key] = _StockIntradayState(
                    last_cum_volume=int(cum_volume),
                    match_volumes=[],
                    observed_low=init_low,
                )
                return None

            # Track intraday low
            if state.observed_low is None or float(price) < state.observed_low:
                state.observed_low = float(price)
            eff_low = (
                min(float(day_low), state.observed_low)
                if day_low is not None and float(day_low) > 0
                else state.observed_low
            )

            # Calculate single-match delta volume; ignore empty polls (delta <= 0)
            delta_vol = int(cum_volume) - state.last_cum_volume
            if delta_vol <= 0:
                return None
            state.last_cum_volume = int(cum_volume)

            # Exclude 09:00 ~ 09:04 opening call auction from baseline and triggers
            if 900 <= hhmm <= 904:
                return None

            # 09:05 ~ 09:09: accumulate baseline only, do not trigger alert
            if 905 <= hhmm <= 909:
                state.match_volumes.append(delta_vol)
                return None

            # Trigger only during 09:10 ~ 13:25
            if not (910 <= hhmm <= 1325):
                return None

            # Require at least 3 prior matches before evaluating
            if len(state.match_volumes) < MIN_BASELINE_MATCHES:
                state.match_volumes.append(delta_vol)
                return None

            window = state.match_volumes[-BASELINE_WINDOW_SIZE:]
            n = len(window)
            mean = sum(window) / float(n)
            variance = sum((v - mean) ** 2 for v in window) / float(n)
            std = math.sqrt(variance)

            ratio = (delta_vol / mean) if mean > 0 else 0.0
            if std > 0:
                z_score = (delta_vol - mean) / std
            else:
                z_score = 9.9 if (mean > 0 and delta_vol >= mean * VOLUME_MULTIPLIER_THRESHOLD) else 0.0

            single_amount = float(delta_vol) * float(price) * 1000.0
            cond_multiplier = mean > 0 and delta_vol >= mean * VOLUME_MULTIPLIER_THRESHOLD
            cond_zscore = (z_score >= ZSCORE_THRESHOLD) if std > 0 else True
            cond_floor = (delta_vol >= MIN_LOTS_FLOOR) or (single_amount >= MIN_AMOUNT_FLOOR_NTD)
            is_spike = cond_multiplier and cond_zscore and cond_floor

            # Append current delta_vol AFTER evaluation
            state.match_volumes.append(delta_vol)

            if not is_spike:
                return None

            # Cooldown check (300s), with >= 1.5x super-spike override
            if state.last_trigger_ts is not None:
                elapsed = (ts - state.last_trigger_ts).total_seconds()
                if elapsed < COOLDOWN_SECONDS:
                    if (
                        state.last_trigger_vol is not None
                        and delta_vol >= state.last_trigger_vol * SUPER_SPIKE_MULTIPLIER
                    ):
                        pass
                    else:
                        return None

            state.last_trigger_ts = ts
            state.last_trigger_vol = delta_vol

        # Classify spike context
        if change_pct <= -9.0:
            spike_type = "跌停爆量"
        elif change_pct < 0.0 and eff_low is not None and eff_low > 0 and float(price) <= eff_low * 1.015:
            spike_type = "低檔爆量"
        else:
            spike_type = "盤中爆量"

        tags_str = "/".join(active_tags)
        amount_wan = single_amount / 10_000.0
        title = f"【{tags_str}・{spike_type}】{stock_name}({stock_id})"
        message = (
            f"現價 {float(price):.2f} ({float(change_pct):+.2f}%)｜"
            f"單盤爆出 {delta_vol:,} 張（近 {n} 盤均量 {mean:.1f} 張的 {ratio:.1f} 倍，"
            f"Z={z_score:.1f}，單盤約 {amount_wan:,.0f} 萬）"
        )
        speech_tags = "與".join(active_tags) if len(active_tags) > 1 else active_tags[0]
        speech_text = f"{stock_name}，{speech_tags}{spike_type}，單盤 {delta_vol} 張"
        event_key = f"VOLUME_SPIKE_{stock_id}_{trade_date_str}_{ts.strftime('%H%M%S_%f')}"

        return {
            "stock_id": stock_id,
            "stock_name": stock_name,
            "market": market,
            "strategy_tags": active_tags,
            "spike_type": spike_type,
            "title": title,
            "message": message,
            "speech_text": speech_text,
            "event_key": event_key,
            "price": float(price),
            "change_pct": float(change_pct),
            "delta_vol": int(delta_vol),
            "window_size": n,
            "mean_vol": round(mean, 2),
            "ratio": round(ratio, 2),
            "z_score": round(z_score, 2),
            "amount_wan": round(amount_wan, 1),
            "triggered_at": ts,
        }


volume_spike_monitor = VolumeSpikeMonitor()
