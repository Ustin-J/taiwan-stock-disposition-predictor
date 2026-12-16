"""Signal Backtest Service (處置訊號歷史勝率回測引擎：2026/08/10 新制起)."""

from __future__ import annotations

import statistics
import threading
import time as pytime
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.db.models import DailyQuote, DispositionHistory

TZ_TAIPEI = timezone(timedelta(hours=8))

_CACHE_LOCK = threading.Lock()
_BACKTEST_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SEC = 600.0  # 10 minutes


def invalidate_signal_backtest_cache() -> None:
    """Clear in-memory signal backtest cache (e.g. after historical backfill)."""
    with _CACHE_LOCK:
        _BACKTEST_CACHE.clear()

SIGNAL_LABELS: dict[str, str] = {
    "PRODIGAL": "浪子回頭 (-10%)",
    "SUNSET": "日落西山 (-20%)",
    "MA20_PULLBACK": "柳暗花明 (20MA)",
}


def _is_convertible_bond(stock_id: str, stock_name: str) -> bool:
    """Exclude convertible bonds (5-digit numeric codes or bond names) & warrants."""
    sid = (stock_id or "").strip()
    name = (stock_name or "").strip()
    if not sid:
        return True
    # Common Taiwan equities are 4-digit numeric codes; 5+ digit numeric codes are usually CBs
    if sid.isdigit() and len(sid) != 4:
        return True
    if not sid.isdigit():
        return True
    if "購" in name or "售" in name or "展" in name or "CB" in name.upper():
        return True
    return False


def _empty_signal_summary() -> dict[str, Any]:
    return {
        "triggered_count": 0,
        "settled_count": 0,
        "win_count": 0,
        "win_rate_pct": 0.0,
        "avg_return_pct": 0.0,
        "median_return_pct": 0.0,
        "max_gain_pct": 0.0,
        "max_loss_pct": 0.0,
    }


def _aggregate_signal(trades: list[dict[str, Any]], signal_type: str) -> dict[str, Any]:
    matched = [t for t in trades if t["signal_type"] == signal_type]
    if not matched:
        return _empty_signal_summary()

    settled = [t for t in matched if t["status"] in ("win", "loss") and t["return_pct"] is not None]
    returns = [float(t["return_pct"]) for t in settled]
    wins = sum(1 for t in settled if t["status"] == "win")

    if not settled:
        return {
            "triggered_count": len(matched),
            "settled_count": 0,
            "win_count": 0,
            "win_rate_pct": 0.0,
            "avg_return_pct": 0.0,
            "median_return_pct": 0.0,
            "max_gain_pct": 0.0,
            "max_loss_pct": 0.0,
        }

    return {
        "triggered_count": len(matched),
        "settled_count": len(settled),
        "win_count": wins,
        "win_rate_pct": round((wins / len(settled)) * 100.0, 1),
        "avg_return_pct": round(sum(returns) / len(returns), 2),
        "median_return_pct": round(float(statistics.median(returns)), 2),
        "max_gain_pct": round(max(returns), 2),
        "max_loss_pct": round(min(returns), 2),
    }


def compute_signal_backtest(
    db: Session,
    start_date: date = date(2026, 8, 10),
    exclude_last_day: bool = False,
    exit_timing: str = "release_day",
    only_bullish: bool = True,
) -> dict[str, Any]:
    """Backtest PRODIGAL, SUNSET, and MA20_PULLBACK signals for dispositions."""
    if exit_timing not in ("release_day", "last_disp_day"):
        exit_timing = "release_day"

    today_tw = datetime.now(TZ_TAIPEI).date()
    latest_q_date = db.scalar(
        select(DailyQuote.trade_date).order_by(desc(DailyQuote.trade_date)).limit(1)
    )
    data_date = latest_q_date or today_tw
    cache_key = (
        f"{start_date.isoformat()}|{data_date.isoformat()}"
        f"|excl={int(exclude_last_day)}|exit={exit_timing}|bull={int(only_bullish)}"
    )

    now_ts = pytime.monotonic()
    with _CACHE_LOCK:
        cached = _BACKTEST_CACHE.get(cache_key)
        if cached and (now_ts - cached[0]) < _CACHE_TTL_SEC:
            return cached[1]

    disps = list(
        db.scalars(
            select(DispositionHistory)
            .where(DispositionHistory.start_date >= start_date)
            .order_by(DispositionHistory.start_date.desc(), DispositionHistory.stock_id.asc())
        ).all()
    )

    eligible_disps = [
        d for d in disps if not _is_convertible_bond(d.stock_id, d.stock_name)
    ]

    if not eligible_disps:
        empty_res = {
            "start_date": start_date.isoformat(),
            "data_date": data_date.isoformat(),
            "exit_timing": exit_timing,
            "earliest_sample_date": None,
            "total_bullish_dispositions": 0,
            "summary": {
                "prodigal": _empty_signal_summary(),
                "sunset": _empty_signal_summary(),
                "ma20_pullback": _empty_signal_summary(),
            },
            "trades": [],
        }
        return empty_res

    stock_ids = sorted({d.stock_id for d in eligible_disps})
    min_disp_start = min(d.start_date for d in eligible_disps)
    quote_cutoff = min_disp_start - timedelta(days=50)

    all_quotes = list(
        db.scalars(
            select(DailyQuote)
            .where(
                DailyQuote.stock_id.in_(stock_ids),
                DailyQuote.trade_date >= quote_cutoff,
            )
            .order_by(DailyQuote.stock_id.asc(), DailyQuote.trade_date.asc())
        ).all()
    )

    quotes_by_stock: dict[str, list[DailyQuote]] = {}
    for q in all_quotes:
        if q.close is not None and float(q.close) > 0:
            quotes_by_stock.setdefault(q.stock_id, []).append(q)

    bullish_count = 0
    earliest_sample_date: Optional[date] = None
    trades: list[dict[str, Any]] = []

    for d in eligible_disps:
        s_quotes = quotes_by_stock.get(d.stock_id, [])
        if not s_quotes:
            continue

        pre_quotes = [q for q in s_quotes if q.trade_date < d.start_date]
        if len(pre_quotes) < 2:
            continue

        base_price = float(pre_quotes[-1].close)
        if base_price <= 0:
            continue

        # 6-trading-day cumulative gain prior to disposition start
        ref_idx = max(0, len(pre_quotes) - 7)
        ref_close = float(pre_quotes[ref_idx].close)
        if ref_close <= 0:
            continue
        pre_6d_return_pct = round(((base_price - ref_close) / ref_close) * 100.0, 2)

        # Keep only stocks that entered disposition due to surging (> 0%) when only_bullish=True
        if only_bullish and pre_6d_return_pct <= 0.0:
            continue

        bullish_count += 1
        if earliest_sample_date is None or d.start_date < earliest_sample_date:
            earliest_sample_date = d.start_date

        during_quotes = [
            q for q in s_quotes if d.start_date <= q.trade_date <= d.end_date
        ]
        if not during_quotes:
            continue

        last_disp_trading_day = during_quotes[-1].trade_date
        post_quotes = [q for q in s_quotes if q.trade_date > d.end_date]
        if exit_timing == "last_disp_day":
            is_disp_finished = (s_quotes[-1].trade_date >= d.end_date) or bool(post_quotes)
            exit_q = during_quotes[-1] if is_disp_finished else None
        else:
            exit_q = post_quotes[0] if post_quotes else None

        # Precompute index map for rolling 20MA lookup
        date_to_idx = {q.trade_date: idx for idx, q in enumerate(s_quotes)}

        first_prodigal: Optional[DailyQuote] = None
        first_sunset: Optional[DailyQuote] = None
        first_ma20: Optional[DailyQuote] = None

        for q in during_quotes:
            c_val = float(q.close)
            cum_pct = ((c_val - base_price) / base_price) * 100.0

            if first_prodigal is None and cum_pct <= -10.0:
                first_prodigal = q

            if first_sunset is None and cum_pct <= -20.0:
                first_sunset = q

            if first_ma20 is None:
                idx = date_to_idx.get(q.trade_date)
                if idx is not None and idx >= 19:
                    last_20 = [float(s_quotes[k].close) for k in range(idx - 19, idx + 1)]
                    ma20 = sum(last_20) / 20.0
                    if ma20 > 0:
                        dist_pct = ((c_val - ma20) / ma20) * 100.0
                        in_band = -2.0 <= dist_pct <= 2.0
                        low_val = float(q.low) if q.low is not None and float(q.low) > 0 else None
                        touched_from_above = bool(
                            low_val is not None and low_val <= ma20 and dist_pct >= -2.0
                        )
                        if in_band or touched_from_above:
                            first_ma20 = q

            if first_prodigal and first_sunset and first_ma20:
                break

        period_str = f"{d.start_date.strftime('%m/%d')}~{d.end_date.strftime('%m/%d')}"

        for sig_type, entry_q in (
            ("PRODIGAL", first_prodigal),
            ("SUNSET", first_sunset),
            ("MA20_PULLBACK", first_ma20),
        ):
            if entry_q is None:
                continue
            if exclude_last_day and (
                entry_q.trade_date == last_disp_trading_day or entry_q.trade_date >= d.end_date
            ):
                continue
            if exit_timing == "last_disp_day" and exit_q is not None and entry_q.trade_date >= exit_q.trade_date:
                continue

            entry_price = round(float(entry_q.close), 2)
            if exit_q is not None and float(exit_q.close) > 0:
                exit_price = round(float(exit_q.close), 2)
                ret_pct = round(((exit_price - entry_price) / entry_price) * 100.0, 2)
                status = "win" if ret_pct > 0 else "loss"
                result_label = "成功" if ret_pct > 0 else "失敗"
                exit_date_str: Optional[str] = exit_q.trade_date.isoformat()
            else:
                exit_price = None
                ret_pct = None
                status = "ongoing"
                result_label = "進行中"
                exit_date_str = None

            trades.append(
                {
                    "stock_id": d.stock_id,
                    "stock_name": d.stock_name,
                    "market": d.market,
                    "signal_type": sig_type,
                    "signal_label": SIGNAL_LABELS[sig_type],
                    "period": period_str,
                    "pre_6d_return_pct": pre_6d_return_pct,
                    "base_price": round(base_price, 2),
                    "entry_date": entry_q.trade_date.isoformat(),
                    "entry_price": entry_price,
                    "exit_date": exit_date_str,
                    "exit_price": exit_price,
                    "return_pct": ret_pct,
                    "status": status,
                    "result_label": result_label,
                }
            )

    trades.sort(key=lambda t: (t["entry_date"], t["stock_id"]), reverse=True)

    result = {
        "start_date": start_date.isoformat(),
        "data_date": data_date.isoformat(),
        "exit_timing": exit_timing,
        "earliest_sample_date": earliest_sample_date.isoformat() if earliest_sample_date else None,
        "total_bullish_dispositions": bullish_count,
        "summary": {
            "prodigal": _aggregate_signal(trades, "PRODIGAL"),
            "sunset": _aggregate_signal(trades, "SUNSET"),
            "ma20_pullback": _aggregate_signal(trades, "MA20_PULLBACK"),
        },
        "trades": trades,
    }

    with _CACHE_LOCK:
        _BACKTEST_CACHE[cache_key] = (pytime.monotonic(), result)

    return result
