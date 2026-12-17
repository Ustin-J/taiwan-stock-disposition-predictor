"""Intraday Strategy Monitor for disposition stocks: Volume Spike, Limit-Down Reopen, and VWAP Breakout."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
import threading
from typing import Any, Optional

TZ_TAIPEI = timezone(timedelta(hours=8))

MONITORED_STRATEGY_TAGS = ("浪子回頭", "日落西山", "柳暗花明")
MIN_PRICE_FILTER = 10.0
MIN_MA20_VOL_LOTS = 500.0
COOLDOWN_SECONDS = 300.0
SUPER_SPIKE_MULTIPLIER = 1.5
MIN_BASELINE_MATCHES = 3
BASELINE_WINDOW_SIZE = 10
VOLUME_MULTIPLIER_THRESHOLD = 3.0
ZSCORE_THRESHOLD = 2.5
MIN_LOTS_FLOOR = 20
VWAP_BREAKOUT_BUFFER = 1.002
MAX_VWAP_BREAKOUTS_PER_DAY = 3


@dataclass
class _StockIntradayState:
    last_cum_volume: int
    match_volumes: list[int] = field(default_factory=list)
    processed_match_times: set[str] = field(default_factory=set)
    observed_low: Optional[float] = None
    last_spike_ts: Optional[datetime] = None
    last_spike_vol: Optional[int] = None
    # Limit-down reopen tracking
    was_locked_limit_down: bool = False
    limit_down_hit_count: int = 0
    last_reopen_ts: Optional[datetime] = None
    # VWAP breakout tracking
    prev_price: Optional[float] = None
    prev_vwap: Optional[float] = None
    was_below_vwap: bool = False
    last_vwap_ts: Optional[datetime] = None
    vwap_breakout_count: int = 0


def _normalize_taipei_ts(timestamp: Optional[datetime]) -> datetime:
    if timestamp is None:
        return datetime.now(TZ_TAIPEI)
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=TZ_TAIPEI)
    return timestamp.astimezone(TZ_TAIPEI)


def _hm_str_to_int(hm: str) -> Optional[int]:
    try:
        parts = hm.strip().split(":")
        if len(parts) >= 2:
            return int(parts[0]) * 100 + int(parts[1])
    except Exception:
        pass
    return None


def _hm_to_taipei_dt(trade_date_str: str, hm: str, fallback_ts: datetime) -> datetime:
    try:
        parts = hm.strip().split(":")
        hh, mm = int(parts[0]), int(parts[1])
        d = datetime.strptime(trade_date_str, "%Y-%m-%d").date()
        return datetime(d.year, d.month, d.day, hh, mm, 0, tzinfo=TZ_TAIPEI)
    except Exception:
        return fallback_ts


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
    """Thread-safe in-memory intraday monitor for disposition strategy stocks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: dict[tuple[str, str], _StockIntradayState] = {}

    def reset(self) -> None:
        with self._lock:
            self._states.clear()

    def evaluate_tick(
        self,
        stock_id: str,
        stock_name: str,
        strategy_tags: list[str],
        price: float,
        change_pct: float,
        cum_volume: int,
        ma20_vol_lots: Optional[float] = None,
        day_low: Optional[float] = None,
        limit_down_price: Optional[float] = None,
        bid1_price: Optional[float] = None,
        bid1_vol: Optional[int] = None,
        ask1_price: Optional[float] = None,
        ask1_vol: Optional[int] = None,
        vwap: Optional[float] = None,
        match_history: Optional[list[dict[str, Any]]] = None,
        trade_timestamp: Optional[datetime] = None,
        timestamp: Optional[datetime] = None,
        quote_source: str = "public",
        market: str = "TWSE",
    ) -> list[dict[str, Any]]:
        """Evaluate intraday tick and return triggered alerts (spike, limit-down reopen, VWAP breakout)."""
        active_tags: list[str] = []
        for tag in strategy_tags or []:
            if tag in MONITORED_STRATEGY_TAGS and tag not in active_tags:
                active_tags.append(tag)
        if not active_tags:
            return []

        if price is None or price < MIN_PRICE_FILTER or cum_volume is None or cum_volume < 0:
            return []

        if ma20_vol_lots is None or float(ma20_vol_lots) < MIN_MA20_VOL_LOTS:
            return []

        # Ignore delayed Yahoo fallback to prevent stale-source false spikes
        if quote_source == "yahoo":
            return []

        eff_ts = _normalize_taipei_ts(trade_timestamp or timestamp)
        trade_date_str = eff_ts.strftime("%Y-%m-%d")
        key = (trade_date_str, str(stock_id).strip())
        hhmm = eff_ts.hour * 100 + eff_ts.minute

        tags_str = "/".join(active_tags)
        speech_tags = "與".join(active_tags) if len(active_tags) > 1 else active_tags[0]
        events: list[dict[str, Any]] = []

        with self._lock:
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
                state = _StockIntradayState(
                    last_cum_volume=int(cum_volume),
                    match_volumes=[],
                    observed_low=init_low,
                )
                self._states[key] = state
                # Still seed match_history if provided by Yuanta, without firing historical spikes
                if match_history:
                    for item in match_history[:-1]:
                        hm_s = str(item.get("time") or "")
                        hm_i = _hm_str_to_int(hm_s)
                        mv = int(item.get("volume_lots") or 0)
                        if hm_i is not None and mv > 0 and 905 <= hm_i <= 1325:
                            state.processed_match_times.add(hm_s)
                            state.match_volumes.append(mv)

            if state.observed_low is None or float(price) < state.observed_low:
                state.observed_low = float(price)
            eff_low = (
                min(float(day_low), state.observed_low)
                if day_low is not None and float(day_low) > 0
                else state.observed_low
            )

            # ------------------------------------------------------------------
            # 1. Volume Spike (prefer real aggregated match_history from Yuanta)
            # ------------------------------------------------------------------
            latest_match_vol: Optional[int] = None
            latest_match_ts: datetime = eff_ts

            if match_history is not None:
                new_matches: list[tuple[str, int, float, int]] = []
                for item in match_history:
                    hm_s = str(item.get("time") or "")
                    hm_i = _hm_str_to_int(hm_s)
                    mv = int(item.get("volume_lots") or 0)
                    mp = float(item.get("price") or price)
                    if hm_i is None or mv <= 0:
                        continue
                    if hm_i <= 904 or hm_i > 1325:
                        continue
                    if hm_s not in state.processed_match_times:
                        new_matches.append((hm_s, hm_i, mp, mv))

                # Seed all but the newest match as baseline; evaluate newest match if >= 09:10
                for idx, (hm_s, hm_i, mp, mv) in enumerate(new_matches):
                    state.processed_match_times.add(hm_s)
                    if 905 <= hm_i <= 909:
                        state.match_volumes.append(mv)
                        continue
                    is_newest = idx == len(new_matches) - 1
                    if not is_newest:
                        state.match_volumes.append(mv)
                        continue
                    latest_match_vol = mv
                    latest_match_ts = _hm_to_taipei_dt(trade_date_str, hm_s, eff_ts)
                    state.last_cum_volume = int(cum_volume)
            else:
                # Public fallback (MIS only): require delta_vol > 0 without source switching
                delta_vol = int(cum_volume) - state.last_cum_volume
                if delta_vol > 0:
                    state.last_cum_volume = int(cum_volume)
                    if 905 <= hhmm <= 909:
                        state.match_volumes.append(delta_vol)
                    elif 910 <= hhmm <= 1325:
                        latest_match_vol = delta_vol
                        latest_match_ts = eff_ts

            if latest_match_vol is not None and latest_match_vol > 0:
                if len(state.match_volumes) < MIN_BASELINE_MATCHES:
                    state.match_volumes.append(latest_match_vol)
                else:
                    window = state.match_volumes[-BASELINE_WINDOW_SIZE:]
                    n = len(window)
                    mean = sum(window) / float(n)
                    variance = sum((v - mean) ** 2 for v in window) / float(n)
                    std = math.sqrt(variance)

                    ratio = (latest_match_vol / mean) if mean > 0 else 0.0
                    if std > 0:
                        z_score = (latest_match_vol - mean) / std
                    else:
                        z_score = (
                            9.9
                            if (mean > 0 and latest_match_vol >= mean * VOLUME_MULTIPLIER_THRESHOLD)
                            else 0.0
                        )

                    cond_multiplier = mean > 0 and latest_match_vol >= mean * VOLUME_MULTIPLIER_THRESHOLD
                    cond_zscore = (z_score >= ZSCORE_THRESHOLD) if std > 0 else True
                    cond_floor = latest_match_vol >= MIN_LOTS_FLOOR
                    is_spike = cond_multiplier and cond_zscore and cond_floor

                    state.match_volumes.append(latest_match_vol)

                    if is_spike:
                        can_fire = True
                        if state.last_spike_ts is not None:
                            elapsed = (latest_match_ts - state.last_spike_ts).total_seconds()
                            if elapsed < COOLDOWN_SECONDS:
                                if (
                                    state.last_spike_vol is not None
                                    and latest_match_vol >= state.last_spike_vol * SUPER_SPIKE_MULTIPLIER
                                ):
                                    can_fire = True
                                else:
                                    can_fire = False
                        if can_fire:
                            state.last_spike_ts = latest_match_ts
                            state.last_spike_vol = latest_match_vol

                            is_ld = (
                                limit_down_price is not None
                                and limit_down_price > 0
                                and float(price) <= float(limit_down_price) + 1e-6
                            )
                            if change_pct <= -9.0 or is_ld:
                                spike_type = "跌停爆量"
                            elif (
                                change_pct < 0.0
                                and eff_low is not None
                                and eff_low > 0
                                and float(price) <= eff_low * 1.015
                            ):
                                spike_type = "低檔爆量"
                            else:
                                spike_type = "盤中爆量"

                            amount_wan = (float(latest_match_vol) * float(price) * 1000.0) / 10_000.0
                            events.append(
                                {
                                    "stock_id": stock_id,
                                    "stock_name": stock_name,
                                    "market": market,
                                    "strategy_tags": active_tags,
                                    "spike_type": spike_type,
                                    "title": f"【{tags_str}・{spike_type}】{stock_name}({stock_id})",
                                    "message": (
                                        f"現價 {float(price):.2f} ({float(change_pct):+.2f}%)｜"
                                        f"單盤爆出 {latest_match_vol:,} 張（近 {n} 盤均量 {mean:.1f} 張的 {ratio:.1f} 倍，"
                                        f"Z={z_score:.1f}，單盤約 {amount_wan:,.0f} 萬）"
                                    ),
                                    "speech_text": f"{stock_name}，{speech_tags}{spike_type}，單盤 {latest_match_vol} 張",
                                    "event_key": f"VOLUME_SPIKE_{stock_id}_{trade_date_str}_{latest_match_ts.strftime('%H%M%S_%f')}",
                                    "price": float(price),
                                    "change_pct": float(change_pct),
                                    "delta_vol": int(latest_match_vol),
                                    "window_size": n,
                                    "mean_vol": round(mean, 2),
                                    "ratio": round(ratio, 2),
                                    "z_score": round(z_score, 2),
                                    "amount_wan": round(amount_wan, 1),
                                    "triggered_at": latest_match_ts,
                                }
                            )

            # ------------------------------------------------------------------
            # 2. Limit-Down Reopen (跌停打開, does not require volume spike)
            # ------------------------------------------------------------------
            if (
                910 <= hhmm <= 1325
                and limit_down_price is not None
                and float(limit_down_price) > 0
            ):
                ld_p = float(limit_down_price)
                is_at_ld = float(price) <= ld_p + 1e-6
                has_ob = bid1_vol is not None or ask1_price is not None

                if is_at_ld:
                    state.limit_down_hit_count += 1
                    if has_ob:
                        ob_locked = (bid1_vol == 0) or (
                            ask1_price is not None and float(ask1_price) <= ld_p + 1e-6
                        )
                        if ob_locked:
                            state.was_locked_limit_down = True
                    elif state.limit_down_hit_count >= 2:
                        state.was_locked_limit_down = True
                else:
                    if state.was_locked_limit_down and float(price) > ld_p + 1e-6:
                        can_reopen = (
                            state.last_reopen_ts is None
                            or (eff_ts - state.last_reopen_ts).total_seconds() >= COOLDOWN_SECONDS
                        )
                        if can_reopen:
                            state.last_reopen_ts = eff_ts
                            vol_note = (
                                f"當盤 {latest_match_vol:,} 張 / "
                                if latest_match_vol and latest_match_vol > 0
                                else ""
                            )
                            events.append(
                                {
                                    "stock_id": stock_id,
                                    "stock_name": stock_name,
                                    "market": market,
                                    "strategy_tags": active_tags,
                                    "spike_type": "跌停打開",
                                    "title": f"【{tags_str}・跌停打開】{stock_name}({stock_id})",
                                    "message": (
                                        f"開板價 {float(price):.2f} ({float(change_pct):+.2f}%，"
                                        f"跌停價 {ld_p:.2f})｜{vol_note}總量 {int(cum_volume):,} 張"
                                    ),
                                    "speech_text": f"{stock_name}，{speech_tags}跌停打開",
                                    "event_key": f"LIMIT_DOWN_REOPEN_{stock_id}_{trade_date_str}_{eff_ts.strftime('%H%M%S_%f')}",
                                    "price": float(price),
                                    "change_pct": float(change_pct),
                                    "delta_vol": int(latest_match_vol or 0),
                                    "window_size": 0,
                                    "mean_vol": 0.0,
                                    "ratio": 0.0,
                                    "z_score": 0.0,
                                    "amount_wan": 0.0,
                                    "triggered_at": eff_ts,
                                }
                            )
                    state.was_locked_limit_down = False
                    state.limit_down_hit_count = 0

            # ------------------------------------------------------------------
            # 3. VWAP Breakout (突破均價線)
            # ------------------------------------------------------------------
            if 910 <= hhmm <= 1325 and vwap is not None and float(vwap) > 0:
                vwap_f = float(vwap)
                if state.prev_price is not None and state.prev_vwap is not None:
                    if state.prev_price <= state.prev_vwap + 1e-6:
                        state.was_below_vwap = True
                if float(price) <= vwap_f + 1e-6:
                    state.was_below_vwap = True
                elif (
                    state.was_below_vwap
                    and float(price) >= vwap_f * VWAP_BREAKOUT_BUFFER
                    and state.vwap_breakout_count < MAX_VWAP_BREAKOUTS_PER_DAY
                ):
                    can_vwap = (
                        state.last_vwap_ts is None
                        or (eff_ts - state.last_vwap_ts).total_seconds() >= COOLDOWN_SECONDS
                    )
                    if can_vwap:
                        state.last_vwap_ts = eff_ts
                        state.vwap_breakout_count += 1
                        state.was_below_vwap = False
                        events.append(
                            {
                                "stock_id": stock_id,
                                "stock_name": stock_name,
                                "market": market,
                                "strategy_tags": active_tags,
                                "spike_type": "突破均價線",
                                "title": f"【{tags_str}・突破均價線】{stock_name}({stock_id})",
                                "message": (
                                    f"成交價 {float(price):.2f} ({float(change_pct):+.2f}%) "
                                    f"突破當日均價 {vwap_f:.2f}｜總量 {int(cum_volume):,} 張"
                                ),
                                "speech_text": f"{stock_name}，{speech_tags}突破均價線",
                                "event_key": f"VWAP_BREAKOUT_{stock_id}_{trade_date_str}_{eff_ts.strftime('%H%M%S_%f')}",
                                "price": float(price),
                                "change_pct": float(change_pct),
                                "delta_vol": int(latest_match_vol or 0),
                                "window_size": 0,
                                "mean_vol": 0.0,
                                "ratio": 0.0,
                                "z_score": 0.0,
                                "amount_wan": 0.0,
                                "triggered_at": eff_ts,
                            }
                        )
                state.prev_price = float(price)
                state.prev_vwap = vwap_f

        return events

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
        **kwargs: Any,
    ) -> Optional[dict[str, Any]]:
        """Backward-compatible single-event wrapper around evaluate_tick."""
        evts = self.evaluate_tick(
            stock_id=stock_id,
            stock_name=stock_name,
            strategy_tags=strategy_tags,
            price=price,
            change_pct=change_pct,
            cum_volume=cum_volume,
            day_low=day_low,
            timestamp=timestamp,
            market=market,
            **kwargs,
        )
        return evts[0] if evts else None


volume_spike_monitor = VolumeSpikeMonitor()
