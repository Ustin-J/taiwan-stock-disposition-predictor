"""FastAPI REST & SSE endpoints implementing docs/API_SPEC.md."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time as pytime
from datetime import date, datetime, timedelta, timezone
from typing import Any, AsyncGenerator, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import desc, func, select, text, update
from sqlalchemy.orm import Session

from backend.api.auth import require_auth
from backend.crawler.issued_shares import compute_turnover_rate
from backend.crawler.trading_flags import get_trading_flags
from backend.api.schemas import (
    AdminSyncResponse,
    AlertReadAllResponse,
    AlertReadResponse,
    AlertsResponse,
    DailyReportResponse,
    DispositionPerformanceResponse,
    DispositionsResponse,
    DoubleBladeDetailResponse,
    DoubleBladePairsResponse,
    HealthResponse,
    PredictionsResponse,
    RealtimeQuotesResponse,
    SignalBacktestResponse,
)
from backend.db.crud import ensure_active_flags_for_today
from backend.db.database import get_db
from backend.db.models import Alert, AttentionHistory, DailyQuote, DispositionHistory
from backend.engine.alerts_engine import (
    ALLOWED_ALERT_TYPES,
    _alert_to_dict,
    compute_ma20_pullback,
    count_business_days,
    evaluate_all_alerts,
)
from backend.engine.indicators import update_quote_indicators
from backend.engine.stats_engine import compute_disposition_performance
from backend.engine.tingpai import (
    evaluate_predictions,
    invalidate_official_tingpai_cache,
    is_taiwan_market_open,
)
from backend.services.double_blade import get_double_blade_pairs, get_pair_detail
from backend.services.stats_service import compute_signal_backtest
from backend.services.volume_spike_monitor import volume_spike_monitor
from backend import sync_state as sync_state_mod
from backend.sync_state import get_sync_state

TZ_TAIPEI = timezone(timedelta(hours=8))

_REFRESH_LOCK = threading.Lock()
_LAST_REFRESH_TS = 0.0
_REFRESH_COOLDOWN_SEC = 2.0


def _is_tdr(stock_id: str) -> bool:
    """Return True if stock_id is a Taiwan Depositary Receipt (91xxxx)."""
    return bool(re.fullmatch(r"91\d{4}", (stock_id or "").strip()))


def _get_market_sync_status() -> dict[str, Any]:
    """Safely read dual-market announcement sync status from sync_state."""
    fn = getattr(sync_state_mod, "get_announcement_sync_status", None)
    if callable(fn):
        res = fn()
        return res if isinstance(res, dict) else {}
    return {}

public_router = APIRouter(prefix="/api")
router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])


def _taipei_now_iso() -> str:
    return datetime.now(TZ_TAIPEI).isoformat(timespec="seconds")


def _fetch_realtime_map(db: Session, stock_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch realtime quotes via crawler if available, falling back to latest DailyQuote."""
    result: dict[str, dict[str, Any]] = {}
    if not stock_ids:
        return result

    # Try optional crawler realtime module
    try:
        from backend.crawler import realtime as rt_mod  # type: ignore

        fetcher = getattr(rt_mod, "fetch_realtime_quotes", None) or getattr(rt_mod, "get_realtime_quotes", None)
        if callable(fetcher):
            mkt_rows = db.execute(
                select(DailyQuote.stock_id, DailyQuote.market)
                .where(DailyQuote.stock_id.in_(stock_ids))
                .distinct()
            ).all()
            mkt_map = {r[0]: r[1] for r in mkt_rows}
            fetched = fetcher(stock_ids, mkt_map)
            if isinstance(fetched, dict):
                for sid, q in fetched.items():
                    if isinstance(q, dict) and q.get("price"):
                        result[sid] = q
            elif isinstance(fetched, list):
                for q in fetched:
                    if isinstance(q, dict) and q.get("stock_id") and q.get("price"):
                        result[q["stock_id"]] = q
    except Exception:
        pass

    # Fallback to latest DailyQuote for any missing stock_ids
    missing = [sid for sid in stock_ids if sid not in result]
    if missing:
        for sid in missing:
            latest_q = db.scalar(
                select(DailyQuote)
                .where(DailyQuote.stock_id == sid)
                .order_by(desc(DailyQuote.trade_date))
                .limit(1)
            )
            if latest_q:
                result[sid] = {
                    "price": float(latest_q.close),
                    "change_pct": float(latest_q.change_pct or 0.0),
                    "volume_lots": int(latest_q.volume_lots or 0),
                    "est_volume_lots": int(latest_q.volume_lots or 0),
                }
    return result


# 1. GET /api/predictions
@router.get("/predictions", response_model=PredictionsResponse)
def get_predictions(
    market: str = Query("ALL"),
    rule_type: str = Query("ALL"),
    search: str = Query(""),
    sort_by: str = Query("days_asc"),
    show_all: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sync = get_sync_state()
    if sync["is_initializing"]:
        return {
            "data_date": datetime.now(TZ_TAIPEI).date().isoformat(),
            "is_market_open": is_taiwan_market_open(),
            "is_live_quote": True,
            "live_quote_count": 0,
            "total": 0,
            "items": [],
            "is_initializing": True,
            "sync_message": sync["sync_message"],
            "market_sync_status": _get_market_sync_status(),
        }
    res = evaluate_predictions(
        db=db,
        market=market,
        rule_type=rule_type,
        search=search,
        sort_by=sort_by,
        show_all=show_all,
    )
    sync = get_sync_state()
    res["is_initializing"] = sync["is_initializing"]
    res["sync_message"] = sync["sync_message"]
    res["market_sync_status"] = _get_market_sync_status()
    return res


@router.post("/predictions/refresh")
def refresh_predictions_announcements(
    backfill_days: Optional[int] = Query(None, ge=1, le=365),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Manually refresh TWSE/TPEx disposition & warning announcements (2s debounce)."""
    global _LAST_REFRESH_TS
    now_ts = pytime.monotonic()
    with _REFRESH_LOCK:
        elapsed = now_ts - _LAST_REFRESH_TS
        if backfill_days is None and _LAST_REFRESH_TS > 0 and elapsed < _REFRESH_COOLDOWN_SEC:
            return {
                "status": "throttled",
                "retry_after_sec": round(_REFRESH_COOLDOWN_SEC - elapsed, 1),
                "synced_at": _taipei_now_iso(),
            }
        _LAST_REFRESH_TS = now_ts

    from backend.crawler.scheduler import run_announcement_sync

    invalidate_official_tingpai_cache()
    days = int(backfill_days) if backfill_days is not None else 45
    raw_details = run_announcement_sync(db=db, att_lookback_days=days, disp_lookback_days=days) or {}
    market_sync = _get_market_sync_status()
    details = dict(raw_details)
    details.setdefault("twse_latest_date", market_sync.get("twse_latest_date"))
    details.setdefault("tpex_latest_date", market_sync.get("tpex_latest_date"))
    details.setdefault("attentions_saved", raw_details.get("attentions_saved", 0))
    details.setdefault("dispositions_saved", raw_details.get("dispositions_saved", 0))
    return {
        "status": "ok",
        "throttled": False,
        "synced_at": _taipei_now_iso(),
        "details": details,
    }


def _compute_dispositions_payload(
    db: Session,
    *,
    market: str = "ALL",
    interval: str = "ALL",
    offense_type: str = "ALL",
    total_days: str = "ALL",
    sort_by: str = "cumulative_return_asc",
    search: str = "",
    as_of_date: Optional[date] = None,
) -> dict[str, Any]:
    today_tw = as_of_date or datetime.now(TZ_TAIPEI).date()
    ensure_active_flags_for_today(db, today_tw)
    latest_quote_date = db.scalar(select(DailyQuote.trade_date).order_by(desc(DailyQuote.trade_date)).limit(1))
    data_date = latest_quote_date or today_tw

    active_stmt = (
        select(DispositionHistory)
        .where(
            DispositionHistory.start_date <= today_tw,
            DispositionHistory.end_date >= today_tw,
        )
        .order_by(DispositionHistory.start_date.asc())
    )
    if market != "ALL":
        active_stmt = active_stmt.where(DispositionHistory.market == market)

    active_disps = list(db.scalars(active_stmt).all())
    active_ids = sorted({d.stock_id for d in active_disps})

    grouped: dict[str, list[DispositionHistory]] = {}
    if active_ids:
        cutoff_hist = today_tw - timedelta(days=45)
        all_hist_disps = list(
            db.scalars(
                select(DispositionHistory)
                .where(
                    DispositionHistory.stock_id.in_(active_ids),
                    DispositionHistory.start_date >= cutoff_hist,
                    DispositionHistory.start_date <= today_tw,
                )
                .order_by(DispositionHistory.stock_id.asc(), DispositionHistory.start_date.asc())
            ).all()
        )
        hist_by_sid: dict[str, list[DispositionHistory]] = {}
        for d in all_hist_disps:
            hist_by_sid.setdefault(d.stock_id, []).append(d)

        def _next_weekday(d_val: date) -> date:
            nxt = d_val + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            return nxt

        for sid, recs in hist_by_sid.items():
            recs.sort(key=lambda x: x.start_date)
            # Start from the active records (end_date >= today_tw) and walk backwards
            # to include any overlapping or back-to-back earlier periods in the same chain.
            active_idx = next((idx for idx, r in enumerate(recs) if r.end_date >= today_tw), None)
            if active_idx is None:
                continue
            chain = recs[active_idx:]
            for idx in range(active_idx - 1, -1, -1):
                prev_r = recs[idx]
                if prev_r.end_date >= chain[0].start_date or _next_weekday(prev_r.end_date) >= chain[0].start_date:
                    chain.insert(0, prev_r)
                else:
                    break
            grouped[sid] = chain

    search_lower = search.strip().lower()
    rt_map: dict[str, dict[str, Any]] = {}
    sync_state_now = get_sync_state()
    if grouped and not sync_state_now["is_initializing"]:
        try:
            from backend.crawler.realtime import fetch_realtime_quotes

            rt_quotes = fetch_realtime_quotes(
                list(grouped.keys()),
                {sid: grp[-1].market for sid, grp in grouped.items()},
                non_blocking_stale=True,
            )
            rt_map = {q["stock_id"]: q for q in rt_quotes}
        except Exception:
            rt_map = {}

    items: list[dict[str, Any]] = []
    spike_alerts_created = False
    quotes_by_stock: dict[str, list[DailyQuote]] = {}
    if grouped:
        cutoff_45d = today_tw - timedelta(days=45)
        all_disp_quotes = list(
            db.scalars(
                select(DailyQuote)
                .where(
                    DailyQuote.stock_id.in_(list(grouped.keys())),
                    DailyQuote.trade_date >= cutoff_45d,
                )
                .order_by(DailyQuote.stock_id.asc(), DailyQuote.trade_date.asc())
            ).all()
        )
        for q in all_disp_quotes:
            quotes_by_stock.setdefault(q.stock_id, []).append(q)

    for stock_id, group in grouped.items():
        group.sort(key=lambda x: x.start_date)
        earliest = group[0]
        latest = group[-1]

        if search_lower and search_lower not in stock_id.lower() and search_lower not in latest.stock_name.lower():
            continue

        is_extended = len(group) >= 2
        merged_start = min(x.start_date for x in group)
        merged_end = max(x.end_date for x in group)
        if is_extended:
            extended_detail: Optional[str] = (
                f"原 {earliest.start_date.strftime('%m/%d')}~{earliest.end_date.strftime('%m/%d')} "
                f"延長至 {merged_end.strftime('%m/%d')}"
            )
            disposition_periods = [
                {
                    "start_date": p.start_date.isoformat(),
                    "end_date": p.end_date.isoformat(),
                    "label": "原" if idx == 0 else "新",
                }
                for idx, p in enumerate(group)
            ]
            merged_total_days = sum(
                1
                for i in range((merged_end - merged_start).days + 1)
                if (merged_start + timedelta(days=i)).weekday() < 5
            )
            eff_offense = "累犯"
        else:
            extended_detail = None
            disposition_periods = [
                {
                    "start_date": earliest.start_date.isoformat(),
                    "end_date": earliest.end_date.isoformat(),
                    "label": "",
                }
            ]
            merged_total_days = latest.total_days
            eff_offense = latest.offense_type

        if interval != "ALL" and interval.isdigit() and latest.matching_interval_min != int(interval):
            continue
        if offense_type != "ALL" and eff_offense != offense_type:
            continue
        if total_days != "ALL" and total_days.isdigit() and merged_total_days != int(total_days):
            continue

        latest_q = db.scalar(
            select(DailyQuote)
            .where(DailyQuote.stock_id == stock_id)
            .order_by(desc(DailyQuote.trade_date))
            .limit(1)
        )
        rt_raw = rt_map.get(stock_id)
        use_rt = False
        if rt_raw and rt_raw.get("price") is not None:
            rt_date_str = rt_raw.get("quote_date")
            try:
                rt_date = date.fromisoformat(rt_date_str) if rt_date_str else today_tw
            except ValueError:
                rt_date = today_tw
            if latest_q is None or rt_date >= latest_q.trade_date:
                use_rt = True
                if rt_date > data_date:
                    data_date = rt_date
        rt_q = rt_raw if use_rt else None

        base_price = (
            float(latest.base_close_price)
            if latest.base_close_price is not None and latest.base_close_price > 0
            else 0.0
        )
        if base_price <= 0:
            prev_q = db.scalar(
                select(DailyQuote)
                .where(DailyQuote.stock_id == stock_id, DailyQuote.trade_date < latest.start_date)
                .order_by(desc(DailyQuote.trade_date))
                .limit(1)
            )
            if prev_q and prev_q.close > 0:
                base_price = float(prev_q.close)

        current_price = float(rt_q["price"] if rt_q and rt_q.get("price") is not None else (latest_q.close if latest_q else base_price))
        daily_change_pct = float(rt_q["change_pct"] if rt_q and rt_q.get("change_pct") is not None else (latest_q.change_pct or 0.0 if latest_q else 0.0))
        volume_lots = int(rt_q["volume_lots"] if rt_q and rt_q.get("volume_lots") is not None else (latest_q.volume_lots or 0 if latest_q else 0))
        cum_ret = round(((current_price - base_price) / base_price) * 100.0, 2) if base_price > 0 else 0.0

        if today_tw >= merged_end:
            elapsed_days = merged_total_days
        elif today_tw < merged_start:
            elapsed_days = 1
        else:
            inclusive_days = sum(
                1
                for i in range((today_tw - merged_start).days + 1)
                if (merged_start + timedelta(days=i)).weekday() < 5
            )
            elapsed_days = max(1, min(merged_total_days, inclusive_days))
        remaining_days = max(1, merged_total_days - elapsed_days + 1)

        stock_quotes = quotes_by_stock.get(stock_id, [])
        rt_low = rt_q.get("low") if rt_q else None
        eff_low = (
            float(rt_low)
            if rt_low is not None and float(rt_low) > 0
            else (
                float(latest_q.low)
                if latest_q and latest_q.trade_date == data_date and latest_q.low and float(latest_q.low) > 0
                else None
            )
        )
        eff_q_date = data_date if rt_q else (latest_q.trade_date if latest_q else None)
        ma20_val, dist_ma20_pct, is_ma20_pullback = compute_ma20_pullback(
            stock_quotes,
            current_price,
            effective_quote_date=eff_q_date,
            intraday_low=eff_low,
        )

        # Feed intraday volume spike monitor for disposition stocks in strategy watch zones
        if (
            as_of_date is None
            and not sync_state_now["is_initializing"]
            and rt_q is not None
            and rt_q.get("quote_date") == today_tw.isoformat()
            and volume_lots > 0
            and current_price > 0
        ):
            spike_strategy_tags: list[str] = []
            if cum_ret <= -10.0 or daily_change_pct <= -9.5:
                spike_strategy_tags.append("浪子回頭")
            if cum_ret <= -20.0:
                spike_strategy_tags.append("日落西山")
            if is_ma20_pullback:
                spike_strategy_tags.append("柳暗花明")
            if spike_strategy_tags:
                ma20_vols = [
                    int(q.volume_lots)
                    for q in stock_quotes
                    if q.trade_date < today_tw and q.volume_lots is not None
                ][-20:]
                ma20_vol_lots = (sum(ma20_vols) / float(len(ma20_vols))) if ma20_vols else None
                limit_down_raw = rt_q.get("limit_down_price")
                limit_down_p = float(limit_down_raw) if limit_down_raw is not None else None
                trade_ts = None
                if rt_q.get("last_trade_ts"):
                    try:
                        trade_ts = datetime.fromisoformat(str(rt_q["last_trade_ts"]))
                    except Exception:
                        trade_ts = None

                spike_events = volume_spike_monitor.evaluate_tick(
                    stock_id=stock_id,
                    stock_name=latest.stock_name,
                    strategy_tags=spike_strategy_tags,
                    price=current_price,
                    change_pct=daily_change_pct,
                    cum_volume=volume_lots,
                    ma20_vol_lots=ma20_vol_lots,
                    day_low=eff_low,
                    limit_down_price=limit_down_p,
                    bid1_price=rt_q.get("bid1_price"),
                    bid1_vol=rt_q.get("bid1_vol"),
                    ask1_price=rt_q.get("ask1_price"),
                    ask1_vol=rt_q.get("ask1_vol"),
                    vwap=rt_q.get("vwap"),
                    match_history=rt_q.get("match_history"),
                    trade_timestamp=trade_ts,
                    timestamp=datetime.now(TZ_TAIPEI),
                    quote_source=str(rt_q.get("source") or "public"),
                    market=latest.market,
                )
                for spike_event in spike_events:
                    db.add(
                        Alert(
                            stock_id=spike_event["stock_id"],
                            stock_name=spike_event["stock_name"],
                            market=spike_event["market"],
                            alert_type="VOLUME_SPIKE",
                            severity="CRITICAL",
                            title=spike_event["title"],
                            message=spike_event["message"],
                            trigger_value=float(spike_event["delta_vol"]),
                            threshold_value=round(float(spike_event["mean_vol"]) * 3.0, 2),
                            trigger_date=today_tw,
                            triggered_at=spike_event["triggered_at"],
                            is_read=False,
                            metadata_json={
                                "event_key": spike_event["event_key"],
                                "event_date": today_tw.isoformat(),
                                "silent": False,
                                "voice_enabled": True,
                                "speech_text": spike_event["speech_text"],
                                "spike_type": spike_event["spike_type"],
                                "strategy_tags": spike_event["strategy_tags"],
                                "delta_vol": spike_event["delta_vol"],
                                "mean_vol": spike_event["mean_vol"],
                                "ratio": spike_event["ratio"],
                                "z_score": spike_event["z_score"],
                                "amount_wan": spike_event["amount_wan"],
                            },
                        )
                    )
                    spike_alerts_created = True

        # Compute reason_tags (漲太兇 / 跌太兇 / 當沖過高 / 其他異常)
        reason_text = latest.reason or ""
        disp_reason_tags: list[str] = []
        has_day_trade = ("當日沖銷" in reason_text) or ("沖銷" in reason_text) or ("當沖" in reason_text)
        if has_day_trade:
            disp_reason_tags.append("當沖過高")
        has_price_or_streak = (
            not has_day_trade
            or any(
                k in reason_text
                for k in ("連續", "營業日", "累計", "漲跌幅", "漲跌", "第一款", "第二款", "第三款", "第四款", "第五款", "第六款", "第七款", "第八款", "30日", "10日", "三十", "十個")
            )
        )
        if has_price_or_streak:
            pre_q_list = [q for q in stock_quotes if q.trade_date < latest.start_date and q.close and float(q.close) > 0]
            if len(pre_q_list) >= 2:
                b_close = float(pre_q_list[-1].close)
                r_close = float(pre_q_list[max(0, len(pre_q_list) - 7)].close)
                if r_close > 0:
                    pre_6d_ret = ((b_close - r_close) / r_close) * 100.0
                    if pre_6d_ret > 0:
                        disp_reason_tags.append("漲太兇")
                    elif pre_6d_ret < 0:
                        disp_reason_tags.append("跌太兇")
        if any(k in reason_text for k in ("存託憑證", "溢價", "折價")):
            if "溢折價" not in disp_reason_tags:
                disp_reason_tags.append("溢折價")
        if not disp_reason_tags:
            disp_reason_tags.append("其他異常")

        items.append(
            {
                "stock_id": stock_id,
                "stock_name": latest.stock_name,
                "market": latest.market,
                "matching_interval_min": latest.matching_interval_min,
                "offense_type": eff_offense,
                "start_date": merged_start.isoformat(),
                "end_date": merged_end.isoformat(),
                "total_days": merged_total_days,
                "remaining_days": remaining_days,
                "elapsed_days": elapsed_days,
                "current_price": round(current_price, 2),
                "daily_change_pct": round(daily_change_pct, 2),
                "base_close_price": round(base_price, 2),
                "cumulative_return_pct": cum_ret,
                "is_prodigal_zone": cum_ret <= -10.0,
                "ma20_slope": float(latest_q.ma20_slope) if latest_q and latest_q.ma20_slope is not None else None,
                "bb_position": float(latest_q.bb_position) if latest_q and latest_q.bb_position is not None else None,
                "ma20": ma20_val,
                "dist_to_ma20_pct": dist_ma20_pct,
                "is_ma20_pullback": is_ma20_pullback,
                "volume_lots": volume_lots,
                "turnover_rate": (
                    compute_turnover_rate(volume_lots, stock_id, latest.market)
                    or (float(latest_q.turnover_rate or 0.0) if latest_q else 0.0)
                ),
                "reason": latest.reason,
                "reason_tags": disp_reason_tags,
                "is_extended": is_extended,
                "extended_detail": extended_detail,
                "disposition_periods": disposition_periods,
                "trading_flags": get_trading_flags(stock_id),
                "is_tdr": _is_tdr(stock_id),
                "updated_at": _taipei_now_iso(),
            }
        )

    if spike_alerts_created:
        try:
            db.commit()
        except Exception:
            db.rollback()

    if sort_by == "cumulative_return_desc":
        items.sort(key=lambda x: x["cumulative_return_pct"], reverse=True)
    elif sort_by == "daily_change_asc":
        items.sort(
            key=lambda x: (
                x.get("daily_change_pct") is None,
                x.get("daily_change_pct") if x.get("daily_change_pct") is not None else 0.0,
            )
        )
    elif sort_by == "daily_change_desc":
        items.sort(
            key=lambda x: (
                x.get("daily_change_pct") is None,
                -(x.get("daily_change_pct") if x.get("daily_change_pct") is not None else 0.0),
            )
        )
    elif sort_by == "remaining_days_asc":
        items.sort(key=lambda x: x["remaining_days"])
    elif sort_by == "remaining_days_desc":
        items.sort(key=lambda x: x["elapsed_days"])
    elif sort_by == "volume_desc":
        items.sort(key=lambda x: x.get("volume_lots") or 0, reverse=True)
    else:  # cumulative_return_asc
        items.sort(key=lambda x: x["cumulative_return_pct"])

    from backend.services.stock_providers import get_stock_provider

    sync = get_sync_state()
    has_yuanta = any(q.get("source") == "yuanta" for q in rt_map.values())
    quote_source = "yuanta" if has_yuanta else get_stock_provider().provider_name
    return {
        "data_date": data_date.isoformat(),
        "total": len(items),
        "items": items,
        "quote_source": quote_source,
        "is_initializing": sync["is_initializing"],
        "sync_message": sync["sync_message"],
    }


# 2. GET /api/dispositions
@router.get("/dispositions", response_model=DispositionsResponse)
def get_dispositions(
    market: str = Query("ALL"),
    interval: str = Query("ALL"),
    offense_type: str = Query("ALL"),
    total_days: str = Query("ALL"),
    sort_by: str = Query("cumulative_return_asc"),
    search: str = Query(""),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _compute_dispositions_payload(
        db=db,
        market=market,
        interval=interval,
        offense_type=offense_type,
        total_days=total_days,
        sort_by=sort_by,
        search=search,
    )


# 3. GET /api/daily-report
@router.get("/daily-report", response_model=DailyReportResponse)
def get_daily_report(
    date_str: Optional[str] = Query(None, alias="date"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if date_str:
        try:
            report_date = date.fromisoformat(date_str)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid date format, expected YYYY-MM-DD") from exc
    else:
        latest_att = db.scalar(select(AttentionHistory.announce_date).order_by(desc(AttentionHistory.announce_date)).limit(1))
        latest_q = db.scalar(select(DailyQuote.trade_date).order_by(desc(DailyQuote.trade_date)).limit(1))
        latest_disp = db.scalar(select(DispositionHistory.announce_date).order_by(desc(DispositionHistory.announce_date)).limit(1))
        candidates = [d for d in (latest_att, latest_q, latest_disp) if d is not None]
        report_date = max(candidates) if candidates else datetime.now(TZ_TAIPEI).date()

    # 1. New dispositions announced on report_date
    new_disps = list(
        db.scalars(
            select(DispositionHistory)
            .where(DispositionHistory.announce_date == report_date)
            .order_by(DispositionHistory.stock_id.asc())
        ).all()
    )
    new_dispositions_list = [
        {
            "stock_id": d.stock_id,
            "stock_name": d.stock_name,
            "market": d.market,
            "matching_interval_min": d.matching_interval_min,
            "offense_type": d.offense_type,
            "start_date": d.start_date.isoformat(),
            "end_date": d.end_date.isoformat(),
            "base_close_price": d.base_close_price,
            "reason": d.reason,
            "trading_flags": get_trading_flags(d.stock_id),
            "is_tdr": _is_tdr(d.stock_id),
        }
        for d in new_disps
    ]

    # 2. Upcoming releases (remaining_days <= 2)
    today_tw = datetime.now(TZ_TAIPEI).date()
    active_disps = list(
        db.scalars(
            select(DispositionHistory).where(
                DispositionHistory.start_date <= today_tw,
                DispositionHistory.end_date >= today_tw,
            )
        ).all()
    )
    upcoming_releases_list: list[dict[str, Any]] = []
    for d in active_disps:
        rem = count_business_days(report_date, d.end_date)
        if 0 < rem <= 2:
            latest_q = db.scalar(
                select(DailyQuote)
                .where(DailyQuote.stock_id == d.stock_id)
                .order_by(desc(DailyQuote.trade_date))
                .limit(1)
            )
            base_p = float(d.base_close_price) if d.base_close_price is not None and d.base_close_price > 0 else 0.0
            curr_p = float(latest_q.close if latest_q else base_p)
            cum_ret = round(((curr_p - base_p) / base_p) * 100.0, 2) if base_p > 0 else 0.0
            upcoming_releases_list.append(
                {
                    "stock_id": d.stock_id,
                    "stock_name": d.stock_name,
                    "market": d.market,
                    "matching_interval_min": d.matching_interval_min,
                    "end_date": d.end_date.isoformat(),
                    "remaining_days": rem,
                    "cumulative_return_pct": cum_ret,
                    "current_price": round(curr_p, 2),
                    "trading_flags": get_trading_flags(d.stock_id),
                    "is_tdr": _is_tdr(d.stock_id),
                }
            )
    upcoming_releases_list.sort(key=lambda x: x["remaining_days"])

    # 3. New attentions on report_date
    attentions = list(
        db.scalars(
            select(AttentionHistory)
            .where(AttentionHistory.announce_date == report_date)
            .order_by(desc(AttentionHistory.consecutive_days), AttentionHistory.stock_id.asc())
        ).all()
    )
    new_attentions_list = [
        {
            "stock_id": a.stock_id,
            "stock_name": a.stock_name,
            "market": a.market,
            "clause": a.clause,
            "consecutive_days": a.consecutive_days,
            "close_price": a.close_price,
            "change_pct": a.change_pct,
            "turnover_rate": a.turnover_rate,
            "reason": a.reason,
            "trading_flags": get_trading_flags(a.stock_id),
            "is_tdr": _is_tdr(a.stock_id),
        }
        for a in attentions
    ]

    # 4. Triggered alerts on report_date
    alerts = list(
        db.scalars(
            select(Alert)
            .where(Alert.trigger_date == report_date)
            .order_by(desc(Alert.triggered_at))
        ).all()
    )
    triggered_alerts_list = [
        {
            "id": a.id,
            "stock_id": a.stock_id,
            "stock_name": a.stock_name,
            "alert_type": a.alert_type,
            "title": a.title,
            "message": a.message,
            "triggered_at": (
                a.triggered_at.replace(tzinfo=TZ_TAIPEI) if a.triggered_at.tzinfo is None else a.triggered_at
            )
            .astimezone(TZ_TAIPEI)
            .isoformat(timespec="seconds"),
            "is_tdr": _is_tdr(a.stock_id),
        }
        for a in alerts
    ]

    sync = get_sync_state()
    return {
        "report_date": report_date.isoformat(),
        "summary": {
            "new_dispositions_count": len(new_dispositions_list),
            "upcoming_releases_count": len(upcoming_releases_list),
            "new_attentions_count": len(new_attentions_list),
            "triggered_alerts_count": len(triggered_alerts_list),
        },
        "new_dispositions": new_dispositions_list,
        "upcoming_releases": upcoming_releases_list,
        "new_attentions": new_attentions_list,
        "triggered_alerts_summary": triggered_alerts_list,
        "is_initializing": sync["is_initializing"],
        "sync_message": sync["sync_message"],
    }


# 4. GET /api/stats/disposition-performance
@router.get("/stats/disposition-performance", response_model=DispositionPerformanceResponse)
def get_disposition_performance(
    market: str = Query("ALL"),
    interval: str = Query("ALL"),
    offense_type: str = Query("ALL"),
    total_days: str = Query("ALL"),
    lookback_days: int = Query(60, ge=1, le=3650),
    since_date: Optional[str] = Query(None, description="Optional YYYY-MM-DD lower bound for start_date"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    since_dt: Optional[date] = None
    if since_date and since_date.strip():
        try:
            since_dt = date.fromisoformat(since_date.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid since_date format; expected YYYY-MM-DD") from exc
    res = compute_disposition_performance(
        db=db,
        market=market,
        interval=interval,
        offense_type=offense_type,
        total_days=total_days,
        lookback_days=lookback_days,
        since_date=since_dt,
    )
    sync = get_sync_state()
    res["is_initializing"] = sync["is_initializing"]
    res["sync_message"] = sync["sync_message"]
    return res


def _compute_signal_backtest_sync(
    start_dt: date, exclude_last_day: bool, exit_timing: str, only_bullish: bool
) -> dict[str, Any]:
    from backend.db.database import SessionLocal

    with SessionLocal() as thread_db:
        return compute_signal_backtest(
            thread_db,
            start_date=start_dt,
            exclude_last_day=exclude_last_day,
            exit_timing=exit_timing,
            only_bullish=only_bullish,
        )


# 4b. GET /api/stats/signal-backtest
@router.get("/stats/signal-backtest", response_model=SignalBacktestResponse)
async def get_signal_backtest(
    start_date: str = Query("2026-08-10"),
    exclude_last_day: bool = Query(False),
    exit_timing: str = Query("release_day"),
    only_bullish: bool = Query(True),
) -> dict[str, Any]:
    if exit_timing not in ("release_day", "last_disp_day"):
        raise HTTPException(
            status_code=400,
            detail="Invalid exit_timing, expected 'release_day' or 'last_disp_day'",
        )
    try:
        start_dt = date.fromisoformat(start_date.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail="Invalid start_date format, expected YYYY-MM-DD"
        ) from exc

    sync = get_sync_state()
    if sync["is_initializing"]:
        empty_sum = {
            "triggered_count": 0,
            "settled_count": 0,
            "win_count": 0,
            "win_rate_pct": 0.0,
            "avg_return_pct": 0.0,
            "median_return_pct": 0.0,
            "max_gain_pct": 0.0,
            "max_loss_pct": 0.0,
        }
        return {
            "start_date": start_dt.isoformat(),
            "data_date": datetime.now(TZ_TAIPEI).date().isoformat(),
            "exit_timing": exit_timing,
            "earliest_sample_date": None,
            "total_bullish_dispositions": 0,
            "summary": {
                "prodigal": dict(empty_sum),
                "sunset": dict(empty_sum),
                "ma20_pullback": dict(empty_sum),
            },
            "trades": [],
            "is_initializing": True,
            "sync_message": sync["sync_message"],
        }

    res = await asyncio.to_thread(
        _compute_signal_backtest_sync, start_dt, exclude_last_day, exit_timing, only_bullish
    )
    res["is_initializing"] = sync["is_initializing"]
    res["sync_message"] = sync["sync_message"]
    return res


# 5. GET /api/alerts
@router.get("/alerts", response_model=AlertsResponse)
def get_alerts(
    unread_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    unread_count = (
        db.scalar(
            select(func.count(Alert.id)).where(
                Alert.is_read.is_(False),
                Alert.alert_type.in_(ALLOWED_ALERT_TYPES),
            )
        )
        or 0
    )
    stmt = select(Alert).where(Alert.alert_type.in_(ALLOWED_ALERT_TYPES))
    if unread_only:
        stmt = stmt.where(Alert.is_read.is_(False))
    stmt = stmt.order_by(desc(Alert.triggered_at), desc(Alert.id)).limit(limit)
    rows = list(db.scalars(stmt).all())
    return {
        "unread_count": int(unread_count),
        "items": [_alert_to_dict(a) for a in rows],
    }


# 6. POST /api/alerts/{id}/read
@router.post("/alerts/{alert_id}/read", response_model=AlertReadResponse)
def mark_alert_read(alert_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    alert = db.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found")
    if not alert.is_read:
        alert.is_read = True
        db.commit()
    unread_count = (
        db.scalar(
            select(func.count(Alert.id)).where(
                Alert.is_read.is_(False),
                Alert.alert_type.in_(ALLOWED_ALERT_TYPES),
            )
        )
        or 0
    )
    return {
        "id": alert.id,
        "is_read": True,
        "unread_count": int(unread_count),
    }


# 7. POST /api/alerts/read-all
@router.post("/alerts/read-all", response_model=AlertReadAllResponse)
def mark_all_alerts_read(db: Session = Depends(get_db)) -> dict[str, Any]:
    res = db.execute(update(Alert).where(Alert.is_read.is_(False)).values(is_read=True))
    db.commit()
    return {
        "updated": int(res.rowcount or 0),
        "unread_count": 0,
    }


def _build_realtime_payload(db: Session, stock_ids_param: Optional[str]) -> dict[str, Any]:
    if stock_ids_param:
        target_ids = [s.strip() for s in stock_ids_param.split(",") if s.strip()]
    else:
        preds_initial = evaluate_predictions(db)
        pred_ids = [item["stock_id"] for item in preds_initial.get("items", [])]
        today_tw = datetime.now(TZ_TAIPEI).date()
        ensure_active_flags_for_today(db, today_tw)
        active_ids = list(
            db.scalars(
                select(DispositionHistory.stock_id).where(
                    DispositionHistory.start_date <= today_tw,
                    DispositionHistory.end_date >= today_tw,
                )
            ).all()
        )
        target_ids = list(dict.fromkeys(pred_ids + active_ids))

    rt_map = _fetch_realtime_map(db, target_ids)
    preds = evaluate_predictions(db, realtime_overrides=rt_map)
    tingpai_reached_map = {item["stock_id"]: item["is_tingpai_reached"] for item in preds.get("items", [])}

    quotes_list = []
    for sid in target_ids:
        q = rt_map.get(sid)
        if not q:
            continue
        vol = int(q.get("volume_lots", 0))
        est_vol = int(q.get("est_volume_lots", vol))
        quotes_list.append(
            {
                "stock_id": sid,
                "price": round(float(q.get("price", 0.0)), 2),
                "change_pct": round(float(q.get("change_pct", 0.0)), 2),
                "volume_lots": vol,
                "current_volume": vol,
                "est_volume_lots": est_vol,
                "estimated_volume": est_vol,
                "turnover_rate": compute_turnover_rate(vol, sid),
                "is_tingpai_reached": bool(tingpai_reached_map.get(sid, False)),
            }
        )

    new_alerts = evaluate_all_alerts(db, realtime_overrides=rt_map)

    market_open_now = is_taiwan_market_open()
    return {
        "is_market_open": market_open_now,
        "is_live_quote": (len(quotes_list) > 0) if market_open_now else True,
        "live_quote_count": len(quotes_list),
        "last_updated": _taipei_now_iso(),
        "quotes": quotes_list,
        "new_alerts": new_alerts,
    }


# 8. GET /api/realtime/quotes
@router.get("/realtime/quotes", response_model=RealtimeQuotesResponse)
def get_realtime_quotes(
    stock_ids: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _build_realtime_payload(db, stock_ids)


def _build_realtime_payload_sync(stock_ids_param: Optional[str]) -> dict[str, Any]:
    from backend.db.database import SessionLocal

    with SessionLocal() as thread_db:
        return _build_realtime_payload(thread_db, stock_ids_param)


# 8.5 GET /api/quotes/live (Zero-DB in-memory fast quotes for 2s Yuanta polling)
@router.get("/quotes/live")
def get_live_memory_quotes(stock_ids: str = Query("")) -> dict[str, Any]:
    from backend.crawler.issued_shares import compute_turnover_rate
    from backend.crawler.realtime import get_cached_realtime_quote
    from backend.services.stock_providers import get_stock_provider

    clean_ids = [s.strip() for s in stock_ids.split(",") if s.strip()]
    prov = get_stock_provider()
    quotes_map: dict[str, dict[str, Any]] = {}

    if prov.provider_name == "yuanta" and hasattr(prov, "get_memory_quotes"):
        if hasattr(prov, "ensure_list_subscribed"):
            prov.ensure_list_subscribed(clean_ids)
        for q in prov.get_memory_quotes(clean_ids):
            sid = q["stock_id"]
            vol = int(q.get("volume_lots") or 0)
            est_vol = int(q.get("est_volume_lots") or vol)
            quotes_map[sid] = {
                "price": round(float(q["price"]), 2),
                "change_pct": round(float(q.get("change_pct") or 0.0), 2),
                "volume_lots": vol,
                "est_volume_lots": est_vol,
                "turnover_rate": compute_turnover_rate(vol, sid),
            }
    else:
        for sid in clean_ids:
            q = get_cached_realtime_quote(sid)
            if q and q.get("price") is not None:
                vol = int(q.get("volume_lots") or 0)
                est_vol = int(q.get("est_volume_lots") or vol)
                quotes_map[sid] = {
                    "price": round(float(q["price"]), 2),
                    "change_pct": round(float(q.get("change_pct") or 0.0), 2),
                    "volume_lots": vol,
                    "est_volume_lots": est_vol,
                    "turnover_rate": compute_turnover_rate(vol, sid),
                }

    return {
        "quote_source": prov.provider_name,
        "is_market_open": is_taiwan_market_open(),
        "last_updated": _taipei_now_iso(),
        "quotes": quotes_map,
    }


# 9. GET /api/realtime/stream (SSE)
@router.get("/realtime/stream")
async def stream_realtime_quotes(
    request: Request,
    stock_ids: Optional[str] = Query(None),
) -> StreamingResponse:
    async def event_generator() -> AsyncGenerator[str, None]:
        while True:
            if await request.is_disconnected():
                break
            payload = await asyncio.to_thread(_build_realtime_payload_sync, stock_ids)
            yield f"event: quote_update\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            if payload.get("new_alerts"):
                yield f"event: alert\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            await asyncio.sleep(15)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# 10. GET /api/health
@public_router.get("/health", response_model=HealthResponse)
def health_check(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    db_status = "connected"
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_status = "disconnected"

    scheduler = getattr(request.app.state, "scheduler", None)
    is_running = bool(scheduler is not None and getattr(scheduler, "running", False))
    if not is_running:
        try:
            from backend.crawler.scheduler import is_scheduler_running  # type: ignore

            is_running = bool(is_scheduler_running())
        except Exception:
            pass
    sched_status = "running" if is_running else "stopped"
    sync = get_sync_state()

    from backend.crawler.issued_shares import get_issued_shares_count
    from backend.crawler.trading_flags import get_trading_flags_count

    today_tw = datetime.now(TZ_TAIPEI).date()
    try:
        active_disps_count = int(
            db.scalar(
                select(func.count(DispositionHistory.id)).where(
                    DispositionHistory.start_date <= today_tw,
                    DispositionHistory.end_date >= today_tw,
                )
            )
            or 0
        )
    except Exception:
        active_disps_count = 0

    from backend.services.stock_providers import get_stock_provider

    return {
        "status": "ok",
        "db": db_status,
        "scheduler": sched_status,
        "quote_source": get_stock_provider().provider_name,
        "is_initializing": sync["is_initializing"],
        "is_syncing": sync["is_syncing"],
        "sync_message": sync["sync_message"],
        "sync_status": {
            "initial_sync_done": sync["initial_sync_done"],
            "is_backfilling": sync["is_backfilling"],
            "trading_flags_count": get_trading_flags_count(),
            "issued_shares_count": get_issued_shares_count(),
            "active_dispositions_count": active_disps_count,
            "last_error": sync["last_error"],
        },
    }


# 11. POST /api/admin/sync
@router.post("/admin/sync", response_model=AdminSyncResponse)
def admin_sync(db: Session = Depends(get_db)) -> dict[str, Any]:
    details: dict[str, Any] = {}

    # Optional: invoke crawler daily sync if available
    try:
        from backend.crawler.scheduler import run_daily_sync  # type: ignore

        details["crawler"] = run_daily_sync(db=db)
    except Exception as exc:
        details["crawler_note"] = f"skipped ({exc})"

    updated_indicators = update_quote_indicators(db)
    new_alerts = evaluate_all_alerts(db)
    details["indicators_updated"] = updated_indicators
    details["new_alerts_created"] = len(new_alerts)

    return {
        "status": "ok",
        "synced_at": _taipei_now_iso(),
        "details": details,
    }


# 12. Double Blade (雙刀戰法)
@router.get("/double-blade/pairs", response_model=DoubleBladePairsResponse)
def double_blade_pairs(
    strict_only: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if get_sync_state()["is_initializing"]:
        return {
            "strict_count": 0,
            "total_count": 0,
            "data_date": datetime.now(TZ_TAIPEI).date().isoformat(),
            "pairs": [],
        }
    return get_double_blade_pairs(db, strict_only=strict_only)


@router.get("/double-blade/detail/{long_id}/{short_id}", response_model=DoubleBladeDetailResponse)
def double_blade_detail(
    long_id: str,
    short_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    long_clean = long_id.strip()
    short_clean = short_id.strip()
    if not long_clean or not short_clean:
        raise HTTPException(status_code=400, detail="多方與空方股票代號皆不可為空")
    try:
        return get_pair_detail(db, long_id=long_clean, short_id=short_clean)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
