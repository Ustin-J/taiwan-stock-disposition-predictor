"""Double-Blade (雙刀流) Pairs Trading Engine: Long-Disposed x Short-Pre-Disposition."""

from __future__ import annotations

import logging
import math
import threading
import time as pytime
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import numpy as np
import yfinance as yf
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.crawler.realtime import fetch_realtime_quotes
from backend.crawler.trading_flags import get_trading_flags
from backend.db.crud import ensure_active_flags_for_today
from backend.db.models import DailyQuote, DispositionHistory
from backend.engine.alerts_engine import count_business_days
from backend.engine.tingpai import evaluate_predictions
from backend.services.industry_service import (
    get_industry,
    get_stock_market,
    get_stock_name,
)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

_YF_CACHE_LOCK = threading.Lock()
_YF_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_YF_CACHE_TTL_SEC = 300.0


def _taipei_today() -> date:
    return datetime.now(TAIPEI_TZ).date()


def _normalize_market(market: Optional[str]) -> str:
    m = (market or "").strip().upper()
    if m in {"TPEX", "OTC", "TWO"}:
        return "TPEx"
    return "TWSE"


def _fetch_yf_history(
    stock_id: str,
    market: Optional[str] = None,
    min_days: int = 60,
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Fetch historical daily closes from Yahoo Finance (.TW / .TWO) with 5-min cache."""
    sid = stock_id.strip()
    now_ts = pytime.monotonic()
    with _YF_CACHE_LOCK:
        cached = _YF_CACHE.get(sid)
        if cached and (now_ts - cached[0]) < _YF_CACHE_TTL_SEC:
            return list(cached[1]), None

    mkt_norm = _normalize_market(market) if market else ""
    if mkt_norm == "TPEx":
        candidates = [(f"{sid}.TWO", "TPEx"), (f"{sid}.TW", "TWSE")]
    else:
        candidates = [(f"{sid}.TW", "TWSE"), (f"{sid}.TWO", "TPEx")]

    for ticker, inferred_mkt in candidates:
        try:
            df = yf.Ticker(ticker).history(period="6mo", auto_adjust=False)
            if df is None or df.empty or "Close" not in df.columns:
                continue
            closes = df["Close"].dropna()
            if closes.empty:
                continue

            bars: list[dict[str, Any]] = []
            prev_c: Optional[float] = None
            for idx, val in closes.items():
                c_val = float(val)
                if math.isnan(c_val) or c_val <= 0:
                    continue
                d_val = idx.date() if hasattr(idx, "date") else date.fromisoformat(str(idx)[:10])
                chg_pct = (
                    round((c_val - prev_c) / prev_c * 100.0, 2)
                    if prev_c and prev_c > 0
                    else 0.0
                )
                bars.append(
                    {
                        "date": d_val,
                        "close": round(c_val, 2),
                        "change_pct": chg_pct,
                    }
                )
                prev_c = c_val

            if bars:
                with _YF_CACHE_LOCK:
                    _YF_CACHE[sid] = (pytime.monotonic(), list(bars))
                return bars, inferred_mkt
        except Exception as exc:
            logger.debug("yfinance fetch failed for %s: %s", ticker, exc)

    return [], None


def _load_stock_history(
    db: Session,
    stock_id: str,
    market_hint: Optional[str] = None,
    min_db_bars: int = 30,
) -> tuple[list[dict[str, Any]], str, Optional[str]]:
    """Load daily close series from DailyQuote, falling back/merging with yfinance if sparse."""
    sid = stock_id.strip()
    rows = list(
        db.scalars(
            select(DailyQuote)
            .where(DailyQuote.stock_id == sid)
            .order_by(DailyQuote.trade_date.desc())
            .limit(120)
        ).all()
    )
    rows.reverse()

    db_market: Optional[str] = rows[-1].market if rows else None
    db_name: Optional[str] = rows[-1].stock_name if rows else None

    by_date: dict[date, dict[str, Any]] = {}
    prev_close: Optional[float] = None
    for r in rows:
        c = float(r.close)
        if c <= 0:
            continue
        if r.change_pct is not None:
            chg = float(r.change_pct)
        elif prev_close and prev_close > 0:
            chg = round((c - prev_close) / prev_close * 100.0, 2)
        else:
            chg = 0.0
        by_date[r.trade_date] = {
            "date": r.trade_date,
            "close": round(c, 2),
            "change_pct": round(chg, 2),
        }
        prev_close = c

    effective_mkt = market_hint or db_market or get_stock_market(sid) or "TWSE"

    if len(by_date) < min_db_bars:
        yf_bars, yf_mkt = _fetch_yf_history(sid, market=effective_mkt)
        if yf_mkt and not db_market and not market_hint:
            effective_mkt = yf_mkt
        for b in yf_bars:
            by_date.setdefault(b["date"], b)

    merged = [by_date[d] for d in sorted(by_date.keys())]
    return merged, _normalize_market(effective_mkt), db_name


def _align_60_days(
    long_bars: list[dict[str, Any]],
    short_bars: list[dict[str, Any]],
    window: int = 60,
) -> list[tuple[date, dict[str, Any], dict[str, Any]]]:
    """Align two close series on common trading dates, returning the latest ``window`` points."""
    long_map = {b["date"]: b for b in long_bars}
    short_map = {b["date"]: b for b in short_bars}
    common_dates = sorted(set(long_map.keys()) & set(short_map.keys()))
    if not common_dates:
        return []
    recent_dates = common_dates[-window:]
    return [(d, long_map[d], short_map[d]) for d in recent_dates]


def _compute_pair_metrics(
    aligned: list[tuple[date, dict[str, Any], dict[str, Any]]],
    long_price: float,
    short_price: float,
) -> dict[str, Any]:
    """Compute Pearson similarity, 60d avg ratio, current ratio, deviation%, flags."""
    long_closes = np.array([l["close"] for _, l, _ in aligned], dtype=float)
    short_closes = np.array([s["close"] for _, _, s in aligned], dtype=float)

    valid_mask = short_closes > 0
    ratios = long_closes[valid_mask] / short_closes[valid_mask]
    avg_ratio_raw = float(np.mean(ratios)) if len(ratios) > 0 else 0.0
    avg_ratio = round(avg_ratio_raw, 4)

    current_ratio_raw = (long_price / short_price) if short_price > 0 else 0.0
    current_ratio = round(current_ratio_raw, 4)

    if avg_ratio_raw > 0:
        deviation_pct = round((current_ratio_raw - avg_ratio_raw) / avg_ratio_raw * 100.0, 2)
    else:
        deviation_pct = 0.0

    is_flat = -0.5 <= deviation_pct <= 0.5
    is_extreme_warning = deviation_pct <= -40.0

    similarity_pct = 0
    if len(long_closes) >= 2 and np.std(long_closes) > 0 and np.std(short_closes) > 0:
        corr = float(np.corrcoef(long_closes, short_closes)[0, 1])
        if not math.isnan(corr):
            corr = max(-1.0, min(1.0, corr))
            similarity_pct = int(round(corr * 100))

    return {
        "similarity_pct": similarity_pct,
        "avg_ratio": avg_ratio,
        "avg_ratio_raw": avg_ratio_raw,
        "current_ratio": current_ratio,
        "deviation_pct": deviation_pct,
        "is_flat": is_flat,
        "is_extreme_warning": is_extreme_warning,
    }


def _safe_rt_map(
    stock_ids: list[str],
    market_map: dict[str, str],
) -> dict[str, dict[str, Any]]:
    if not stock_ids:
        return {}
    try:
        rows = fetch_realtime_quotes(stock_ids, market_map)
        return {
            q["stock_id"]: q
            for q in rows
            if isinstance(q, dict) and q.get("stock_id") and q.get("price") is not None
        }
    except Exception as exc:
        logger.warning("Realtime quote fetch failed in double_blade: %s", exc)
        return {}


def get_double_blade_pairs(db: Session, strict_only: bool = False) -> dict[str, Any]:
    """Find same-industry Long(disposed) x Short(pre-disposition) pairs."""
    today_tw = _taipei_today()
    ensure_active_flags_for_today(db, today_tw)

    latest_quote_date = db.scalar(
        select(DailyQuote.trade_date).order_by(desc(DailyQuote.trade_date)).limit(1)
    )
    data_date = latest_quote_date or today_tw

    # 1. Long pool: active dispositions excluding already-released or last day (remaining_days == 0)
    active_disps = list(
        db.scalars(
            select(DispositionHistory)
            .where(
                DispositionHistory.start_date <= today_tw,
                DispositionHistory.end_date >= today_tw,
            )
            .order_by(DispositionHistory.start_date.asc())
        ).all()
    )
    disp_grouped: dict[str, list[DispositionHistory]] = {}
    for d in active_disps:
        disp_grouped.setdefault(d.stock_id, []).append(d)

    long_candidates: list[dict[str, Any]] = []
    for sid, group in disp_grouped.items():
        merged_end = max(x.end_date for x in group)
        if today_tw >= merged_end:
            continue
        rem_days = count_business_days(today_tw, merged_end)
        if rem_days <= 0:
            continue
        ind = get_industry(sid)
        if not ind:
            continue
        latest = group[-1]
        long_candidates.append(
            {
                "stock_id": sid,
                "stock_name": get_stock_name(sid) or latest.stock_name or sid,
                "market": _normalize_market(latest.market),
                "industry": ind,
                "remaining_days": rem_days,
            }
        )

    # 2. Short pool: evaluate_predictions where not upcoming, not active disp, days_to_disposition in (1, 2)
    pred_res = evaluate_predictions(db)
    pred_items = pred_res.get("items") or []
    active_disp_ids = set(disp_grouped.keys())

    short_candidates: list[dict[str, Any]] = []
    for item in pred_items:
        sid = item.get("stock_id", "")
        if not sid or sid in active_disp_ids:
            continue
        if item.get("is_upcoming_disposition"):
            continue
        days_to_disp = item.get("days_to_disposition")
        if days_to_disp not in (1, 2):
            continue
        ind = get_industry(sid)
        if not ind:
            continue
        short_candidates.append(
            {
                "stock_id": sid,
                "stock_name": get_stock_name(sid) or item.get("stock_name") or sid,
                "market": _normalize_market(item.get("market")),
                "industry": ind,
                "days_to_disposition": int(days_to_disp),
                "pred_price": float(item.get("current_price") or 0.0),
                "pred_change_pct": float(item.get("change_pct") or 0.0),
                "trading_flags": item.get("trading_flags") or get_trading_flags(sid),
            }
        )

    # 3. Pre-filter candidate pairs by industry & timing: short_days < long_remaining_days
    raw_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for lc in long_candidates:
        for sc in short_candidates:
            if lc["stock_id"] == sc["stock_id"]:
                continue
            if lc["industry"] != sc["industry"]:
                continue
            if sc["days_to_disposition"] < lc["remaining_days"]:
                raw_pairs.append((lc, sc))

    if not raw_pairs:
        return {
            "strict_count": 0,
            "total_count": 0,
            "data_date": data_date.isoformat(),
            "pairs": [],
        }

    # 4. Load histories & realtime quotes only for involved stocks
    involved_markets: dict[str, str] = {}
    for lc, sc in raw_pairs:
        involved_markets[lc["stock_id"]] = lc["market"]
        involved_markets[sc["stock_id"]] = sc["market"]

    rt_map = _safe_rt_map(list(involved_markets.keys()), involved_markets)

    history_cache: dict[str, tuple[list[dict[str, Any]], str, Optional[str]]] = {}
    for sid, mkt in involved_markets.items():
        history_cache[sid] = _load_stock_history(db, sid, market_hint=mkt, min_db_bars=30)

    # 5. Compute pair metrics
    all_pairs: list[dict[str, Any]] = []
    for lc, sc in raw_pairs:
        lid = lc["stock_id"]
        sid = sc["stock_id"]
        l_bars, l_mkt, _ = history_cache[lid]
        s_bars, s_mkt, _ = history_cache[sid]

        aligned = _align_60_days(l_bars, s_bars, window=60)
        if len(aligned) < 5:
            continue

        l_rt = rt_map.get(lid)
        s_rt = rt_map.get(sid)

        l_price = float(l_rt["price"]) if l_rt and l_rt.get("price") else float(l_bars[-1]["close"])
        l_chg = (
            float(l_rt["change_pct"])
            if l_rt and l_rt.get("change_pct") is not None
            else float(l_bars[-1]["change_pct"])
        )

        s_price = (
            float(s_rt["price"])
            if s_rt and s_rt.get("price")
            else (sc["pred_price"] if sc["pred_price"] > 0 else float(s_bars[-1]["close"]))
        )
        s_chg = (
            float(s_rt["change_pct"])
            if s_rt and s_rt.get("change_pct") is not None
            else (sc["pred_change_pct"] if sc["pred_price"] > 0 else float(s_bars[-1]["change_pct"]))
        )

        if l_price <= 0 or s_price <= 0:
            continue

        metrics = _compute_pair_metrics(aligned, l_price, s_price)
        l_flags = get_trading_flags(lid)
        s_flags = sc["trading_flags"] or get_trading_flags(sid)
        s_has_futures = bool(s_flags.get("stock_future", False))

        is_strict = bool(
            metrics["similarity_pct"] >= 90
            and metrics["deviation_pct"] < -0.5
            and s_has_futures
        )

        all_pairs.append(
            {
                "long_id": lid,
                "long_name": lc["stock_name"],
                "long_market": l_mkt,
                "long_price": round(l_price, 2),
                "long_change_pct": round(l_chg, 2),
                "long_has_futures": bool(l_flags.get("stock_future", False)),
                "long_remaining_days": lc["remaining_days"],
                "short_id": sid,
                "short_name": sc["stock_name"],
                "short_market": s_mkt,
                "short_price": round(s_price, 2),
                "short_change_pct": round(s_chg, 2),
                "short_has_futures": s_has_futures,
                "short_days_to_disposition": sc["days_to_disposition"],
                "industry": lc["industry"],
                "similarity_pct": metrics["similarity_pct"],
                "avg_ratio": metrics["avg_ratio"],
                "current_ratio": metrics["current_ratio"],
                "deviation_pct": metrics["deviation_pct"],
                "is_flat": metrics["is_flat"],
                "is_extreme_warning": metrics["is_extreme_warning"],
                "is_strict_match": is_strict,
            }
        )

    all_pairs.sort(key=lambda p: (not p["is_strict_match"], p["deviation_pct"]))
    strict_count = sum(1 for p in all_pairs if p["is_strict_match"])
    total_count = len(all_pairs)
    result_pairs = [p for p in all_pairs if p["is_strict_match"]] if strict_only else all_pairs

    return {
        "strict_count": strict_count,
        "total_count": total_count,
        "data_date": data_date.isoformat(),
        "pairs": result_pairs,
    }


def _get_stock_disposition_info(
    db: Session,
    stock_id: str,
    today_tw: date,
    min_date: date,
    pred_days_map: dict[str, int],
) -> tuple[str, Optional[int], Optional[int], list[dict[str, str]]]:
    """Return (disposition_status, remaining_days, days_to_disposition, periods_in_window)."""
    rows = list(
        db.scalars(
            select(DispositionHistory)
            .where(
                DispositionHistory.stock_id == stock_id,
                DispositionHistory.end_date >= min_date,
            )
            .order_by(DispositionHistory.start_date.asc())
        ).all()
    )
    periods = [
        {"start_date": d.start_date.isoformat(), "end_date": d.end_date.isoformat()}
        for d in rows
    ]

    active_rows = [d for d in rows if d.start_date <= today_tw <= d.end_date]
    if active_rows:
        merged_end = max(d.end_date for d in active_rows)
        rem = count_business_days(today_tw, merged_end)
        return "處置中", rem, None, periods

    if stock_id in pred_days_map:
        return "注意聽牌", None, pred_days_map[stock_id], periods

    return "正常", None, None, periods


def get_pair_detail(db: Session, long_id: str, short_id: str) -> dict[str, Any]:
    """Compute 60-day ratio/correlation detail for ANY two valid stock IDs."""
    lid = (long_id or "").strip()
    sid = (short_id or "").strip()
    if not lid or not sid:
        raise ValueError("請提供有效的做多與做空股票代碼")

    today_tw = _taipei_today()

    l_bars, l_mkt, l_db_name = _load_stock_history(db, lid, min_db_bars=60)
    if not l_bars:
        raise ValueError(f"無法取得做多標的 {lid} 的歷史行情資料")

    s_bars, s_mkt, s_db_name = _load_stock_history(db, sid, min_db_bars=60)
    if not s_bars:
        raise ValueError(f"無法取得做空標的 {sid} 的歷史行情資料")

    aligned = _align_60_days(l_bars, s_bars, window=60)
    if not aligned:
        raise ValueError(f"股票 {lid} 與 {sid} 沒有共同交易日資料")

    rt_map = _safe_rt_map([lid, sid], {lid: l_mkt, sid: s_mkt})
    l_rt = rt_map.get(lid)
    s_rt = rt_map.get(sid)

    l_price = float(l_rt["price"]) if l_rt and l_rt.get("price") else float(l_bars[-1]["close"])
    l_chg = (
        float(l_rt["change_pct"])
        if l_rt and l_rt.get("change_pct") is not None
        else float(l_bars[-1]["change_pct"])
    )

    s_price = float(s_rt["price"]) if s_rt and s_rt.get("price") else float(s_bars[-1]["close"])
    s_chg = (
        float(s_rt["change_pct"])
        if s_rt and s_rt.get("change_pct") is not None
        else float(s_bars[-1]["change_pct"])
    )

    metrics = _compute_pair_metrics(aligned, l_price, s_price)
    avg_ratio_raw = metrics["avg_ratio_raw"]
    min_date = aligned[0][0]

    # Prediction lookup for disposition_status
    pred_days_map: dict[str, int] = {}
    try:
        pred_res = evaluate_predictions(db)
        for item in pred_res.get("items") or []:
            psid = item.get("stock_id")
            if psid in (lid, sid) and not item.get("is_upcoming_disposition"):
                d_val = item.get("days_to_disposition")
                if d_val is not None:
                    pred_days_map[psid] = int(d_val)
    except Exception:
        pass

    l_status, l_rem, l_dtd, l_periods = _get_stock_disposition_info(
        db, lid, today_tw, min_date, pred_days_map
    )
    s_status, s_rem, s_dtd, s_periods = _get_stock_disposition_info(
        db, sid, today_tw, min_date, pred_days_map
    )

    l_ranges = [
        (date.fromisoformat(p["start_date"]), date.fromisoformat(p["end_date"]))
        for p in l_periods
    ]
    s_ranges = [
        (date.fromisoformat(p["start_date"]), date.fromisoformat(p["end_date"]))
        for p in s_periods
    ]

    series: list[dict[str, Any]] = []
    for d, l_bar, s_bar in aligned:
        lc = float(l_bar["close"])
        sc = float(s_bar["close"])
        raw_ratio = (lc / sc) if sc > 0 else 0.0
        ratio = round(raw_ratio, 4)
        dev = (
            round((raw_ratio - avg_ratio_raw) / avg_ratio_raw * 100.0, 2)
            if avg_ratio_raw > 0
            else 0.0
        )
        series.append(
            {
                "date": d.isoformat(),
                "ratio": ratio,
                "deviation_pct": dev,
                "long_close": round(lc, 2),
                "short_close": round(sc, 2),
                "long_chg_pct": round(float(l_bar["change_pct"]), 2),
                "short_chg_pct": round(float(s_bar["change_pct"]), 2),
                "long_in_disposition": any(ps <= d <= pe for ps, pe in l_ranges),
                "short_in_disposition": any(ps <= d <= pe for ps, pe in s_ranges),
            }
        )

    recent_table = list(reversed(series[-20:]))

    l_ind = get_industry(lid)
    s_ind = get_industry(sid)
    same_industry = bool(l_ind and s_ind and l_ind == s_ind)

    l_flags = get_trading_flags(lid)
    s_flags = get_trading_flags(sid)

    return {
        "long_stock": {
            "stock_id": lid,
            "stock_name": get_stock_name(lid) or l_db_name or lid,
            "market": l_mkt,
            "industry": l_ind,
            "current_price": round(l_price, 2),
            "change_pct": round(l_chg, 2),
            "has_futures": bool(l_flags.get("stock_future", False)),
            "future_name": l_flags.get("future_name"),
            "disposition_status": l_status,
            "remaining_days": l_rem,
            "days_to_disposition": l_dtd,
        },
        "short_stock": {
            "stock_id": sid,
            "stock_name": get_stock_name(sid) or s_db_name or sid,
            "market": s_mkt,
            "industry": s_ind,
            "current_price": round(s_price, 2),
            "change_pct": round(s_chg, 2),
            "has_futures": bool(s_flags.get("stock_future", False)),
            "future_name": s_flags.get("future_name"),
            "disposition_status": s_status,
            "remaining_days": s_rem,
            "days_to_disposition": s_dtd,
        },
        "same_industry": same_industry,
        "similarity_pct": metrics["similarity_pct"],
        "avg_ratio": metrics["avg_ratio"],
        "current_ratio": metrics["current_ratio"],
        "deviation_pct": metrics["deviation_pct"],
        "is_flat": metrics["is_flat"],
        "is_extreme_warning": metrics["is_extreme_warning"],
        "long_disposition_periods": l_periods,
        "short_disposition_periods": s_periods,
        "series": series,
        "recent_table": recent_table,
    }
