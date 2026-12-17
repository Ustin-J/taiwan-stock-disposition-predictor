"""APScheduler daily post-market sync job (14:30 Asia/Taipei)."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any, Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import Session

from backend.crawler.backfill import (
    compute_all_indicators,
    populate_disposition_base_prices,
)
from backend.crawler.tpex import TPExCrawler
from backend.crawler.twse import TAIPEI_TZ, TWSECrawler
from backend.db.crud import (
    bulk_upsert_attention_history,
    bulk_upsert_daily_quotes,
    bulk_upsert_disposition_history,
    refresh_disposition_active_flags,
)
from backend.db.database import SessionLocal

logger = logging.getLogger(__name__)

_scheduler: Optional[BackgroundScheduler] = None
_intraday_monitor_lock = threading.Lock()


def run_daily_sync(
    db: Optional[Session] = None,
    target_date: Optional[date] = None,
    att_lookback_days: int = 45,
    disp_lookback_days: int = 45,
) -> dict[str, Any]:
    """Crawl today's TWSE & TPEx quotes, attentions, dispositions, and update indicators."""
    owns_session = db is None
    session = db if db is not None else SessionLocal()
    eff_date = target_date or datetime.now(TAIPEI_TZ).date()
    att_lookback_start = eff_date - timedelta(days=att_lookback_days)
    disp_lookback_start = eff_date - timedelta(days=disp_lookback_days)

    try:
        twse = TWSECrawler()
        tpex = TPExCrawler()

        quotes = twse.fetch_daily_quotes_all() + tpex.fetch_daily_quotes_all()
        quotes_saved = bulk_upsert_daily_quotes(session, quotes)

        twse_attentions = twse.fetch_attention_notices(att_lookback_start, eff_date)
        tpex_attentions = tpex.fetch_attention_notices(att_lookback_start, eff_date)
        attentions_saved = bulk_upsert_attention_history(session, twse_attentions + tpex_attentions)

        twse_dispositions = twse.fetch_dispositions(disp_lookback_start, eff_date)
        tpex_dispositions = tpex.fetch_dispositions(disp_lookback_start, eff_date)
        dispositions_saved = bulk_upsert_disposition_history(session, twse_dispositions + tpex_dispositions)

        refresh_disposition_active_flags(session, eff_date)
        populate_disposition_base_prices(session)
        indicators_updated = compute_all_indicators(session)

        from backend.sync_state import update_announcement_sync_status

        sync_ts = datetime.now(TAIPEI_TZ).isoformat()
        update_announcement_sync_status(
            twse_latest_date=_max_announce_date(twse_attentions + twse_dispositions),
            tpex_latest_date=_max_announce_date(tpex_attentions + tpex_dispositions),
            twse_last_sync_at=sync_ts,
            tpex_last_sync_at=sync_ts,
            twse_att_count=len(twse_attentions),
            tpex_att_count=len(tpex_attentions),
            twse_disp_count=len(twse_dispositions),
            tpex_disp_count=len(tpex_dispositions),
        )

        result = {
            "sync_date": eff_date.isoformat(),
            "quotes_saved": quotes_saved,
            "attentions_saved": attentions_saved,
            "dispositions_saved": dispositions_saved,
            "indicators_updated": indicators_updated,
        }
        logger.info("Daily sync completed: %s", result)
        return result
    finally:
        if owns_session:
            session.close()


def _max_announce_date(rows: list[dict[str, Any]]) -> Optional[str]:
    dates = [r["announce_date"] for r in rows if r.get("announce_date") is not None]
    return max(dates).isoformat() if dates else None


def run_announcement_sync(
    db: Optional[Session] = None,
    target_date: Optional[date] = None,
    att_lookback_days: int = 45,
    disp_lookback_days: int = 45,
) -> dict[str, Any]:
    """Lightweight sync for post-market announcements & manual refresh."""
    from backend.crawler.realtime import invalidate_realtime_cache
    from backend.engine.alerts_engine import evaluate_all_alerts
    from backend.engine.tingpai import invalidate_official_tingpai_cache
    from backend.sync_state import update_announcement_sync_status

    owns_session = db is None
    session = db if db is not None else SessionLocal()
    eff_date = target_date or datetime.now(TAIPEI_TZ).date()
    att_lookback_start = eff_date - timedelta(days=att_lookback_days)
    disp_lookback_start = eff_date - timedelta(days=disp_lookback_days)

    try:
        invalidate_official_tingpai_cache()
        invalidate_realtime_cache()
        twse = TWSECrawler(rate_limit_sec=0.3)
        tpex = TPExCrawler(rate_limit_sec=0.3)

        twse_attentions = twse.fetch_attention_notices(att_lookback_start, eff_date)
        tpex_attentions = tpex.fetch_attention_notices(att_lookback_start, eff_date)
        attentions_saved = bulk_upsert_attention_history(
            session, twse_attentions + tpex_attentions
        )

        twse_dispositions = twse.fetch_dispositions(disp_lookback_start, eff_date)
        tpex_dispositions = tpex.fetch_dispositions(disp_lookback_start, eff_date)
        dispositions_saved = bulk_upsert_disposition_history(
            session, twse_dispositions + tpex_dispositions
        )

        refresh_disposition_active_flags(session, eff_date)
        populate_disposition_base_prices(session)
        _try_cleanup_disallowed_alerts(session)
        new_alerts = evaluate_all_alerts(session)

        sync_ts = datetime.now(TAIPEI_TZ).isoformat()
        twse_latest_date = _max_announce_date(twse_attentions + twse_dispositions)
        tpex_latest_date = _max_announce_date(tpex_attentions + tpex_dispositions)
        update_announcement_sync_status(
            twse_latest_date=twse_latest_date,
            tpex_latest_date=tpex_latest_date,
            twse_last_sync_at=sync_ts,
            tpex_last_sync_at=sync_ts,
            twse_att_count=len(twse_attentions),
            tpex_att_count=len(tpex_attentions),
            twse_disp_count=len(twse_dispositions),
            tpex_disp_count=len(tpex_dispositions),
        )

        result = {
            "sync_date": eff_date.isoformat(),
            "twse_latest_date": twse_latest_date,
            "tpex_latest_date": tpex_latest_date,
            "twse_last_sync_at": sync_ts,
            "tpex_last_sync_at": sync_ts,
            "attentions_saved": attentions_saved,
            "dispositions_saved": dispositions_saved,
            "new_alerts": len(new_alerts),
        }
        logger.info("Announcement sync completed: %s", result)
        return result
    finally:
        if owns_session:
            session.close()


def refresh_active_flags_job() -> None:
    """Midnight / pre-market rollover job to keep DispositionHistory.is_active synced to today_tw."""
    from backend.engine.tingpai import invalidate_official_tingpai_cache

    today_tw = datetime.now(TAIPEI_TZ).date()
    invalidate_official_tingpai_cache()
    with SessionLocal() as session:
        changed = refresh_disposition_active_flags(session, today_tw)
        logger.info("Active disposition flags refreshed for %s (changed=%d).", today_tw, changed)


def refresh_closing_quotes_cache_job() -> None:
    """Invalidate realtime cache and pre-warm quotes for all active dispositions & predictions."""
    from sqlalchemy import select

    from backend.crawler.realtime import fetch_realtime_quotes, invalidate_realtime_cache
    from backend.db.models import DispositionHistory
    from backend.engine.tingpai import evaluate_predictions

    invalidate_realtime_cache()
    today_tw = datetime.now(TAIPEI_TZ).date()
    with SessionLocal() as session:
        preds = evaluate_predictions(session)
        pred_ids = [item["stock_id"] for item in preds.get("items", [])]
        pred_mkt = {item["stock_id"]: item["market"] for item in preds.get("items", [])}
        active_disps = list(
            session.scalars(
                select(DispositionHistory).where(
                    DispositionHistory.start_date <= today_tw,
                    DispositionHistory.end_date >= today_tw,
                )
            ).all()
        )
        disp_ids = [d.stock_id for d in active_disps]
        mkt_map = {**pred_mkt, **{d.stock_id: d.market for d in active_disps}}
        all_ids = list(dict.fromkeys(disp_ids + pred_ids))
        if all_ids:
            quotes = fetch_realtime_quotes(all_ids, mkt_map)
            logger.info("Pre-warmed realtime quotes cache (%d/%d stocks).", len(quotes), len(all_ids))


def sync_missing_recent_quotes(db: Session, lookback_weekdays: int = 3) -> int:
    """Check recent weekdays in daily_quotes and backfill any missing trading days."""
    from sqlalchemy import func, select

    from backend.db.models import DailyQuote

    now_tw = datetime.now(TAIPEI_TZ)
    today_tw = now_tw.date()
    # Before 14:35 on a weekday, latest official EOD daily_quotes expected is yesterday
    check_end = today_tw if (now_tw.hour > 14 or (now_tw.hour == 14 and now_tw.minute >= 35)) else today_tw - timedelta(days=1)

    target_days: list[date] = []
    cur = check_end
    while len(target_days) < lookback_weekdays:
        if cur.weekday() < 5:
            target_days.append(cur)
        cur -= timedelta(days=1)

    twse = TWSECrawler(rate_limit_sec=0.3)
    tpex = TPExCrawler(rate_limit_sec=0.3)
    total_saved = 0
    for d in reversed(target_days):
        cnt = db.scalar(select(func.count(DailyQuote.id)).where(DailyQuote.trade_date == d)) or 0
        if cnt >= 100:
            continue
        quotes = twse.fetch_daily_quotes_all(trade_date=d) + tpex.fetch_daily_quotes_all(trade_date=d)
        if quotes:
            total_saved += bulk_upsert_daily_quotes(db, quotes)

    if total_saved > 0:
        populate_disposition_base_prices(db, refresh_recent=True)
        compute_all_indicators(db)
        logger.info("Synced missing recent daily_quotes: %d rows.", total_saved)
    return total_saved


def _try_cleanup_disallowed_alerts(session: Session) -> None:
    """Clean up disallowed alerts if the helper is available."""
    try:
        from backend.engine.alerts_engine import cleanup_disallowed_alerts
    except ImportError:
        return
    try:
        cleanup_disallowed_alerts(session)
    except Exception as exc:
        logger.warning("cleanup_disallowed_alerts failed: %s", exc)


def run_intraday_disposition_and_prediction_monitor() -> None:
    """Poll active dispositions & predictions every 15s during Taiwan market hours (09:00-13:31)."""
    now_tw = datetime.now(TAIPEI_TZ)
    hhmm = now_tw.hour * 100 + now_tw.minute
    if now_tw.weekday() >= 5 or not (900 <= hhmm <= 1331):
        return

    if not _intraday_monitor_lock.acquire(blocking=False):
        return

    try:
        from sqlalchemy import select

        from backend.crawler.realtime import fetch_realtime_quotes
        from backend.db.models import Alert, AttentionHistory, DailyQuote, DispositionHistory
        from backend.engine.alerts_engine import compute_ma20_pullback, evaluate_all_alerts
        from backend.services.volume_spike_monitor import (
            is_prodigal_zone_hit,
            volume_spike_monitor,
        )

        today_tw = now_tw.date()

        # Step 1: Short DB read to gather stock IDs, metadata, and recent quotes, then close immediately
        disp_snapshots: dict[str, dict[str, Any]] = {}
        pred_market_map: dict[str, str] = {}
        quotes_by_stock: dict[str, list[dict[str, Any]]] = {}

        with SessionLocal() as session:
            active_disps = list(
                session.scalars(
                    select(DispositionHistory)
                    .where(
                        DispositionHistory.start_date <= today_tw,
                        DispositionHistory.end_date >= today_tw,
                    )
                    .order_by(
                        DispositionHistory.start_date.asc(),
                        DispositionHistory.announce_date.asc(),
                    )
                ).all()
            )
            for d in active_disps:
                disp_snapshots[d.stock_id] = {
                    "stock_id": d.stock_id,
                    "stock_name": d.stock_name,
                    "market": d.market,
                    "base_close_price": float(d.base_close_price or 0.0),
                }

            att_cutoff = today_tw - timedelta(days=14)
            for sid, mkt in session.execute(
                select(AttentionHistory.stock_id, AttentionHistory.market)
                .where(AttentionHistory.announce_date >= att_cutoff)
                .distinct()
            ).all():
                if sid and sid not in disp_snapshots:
                    pred_market_map[sid] = mkt

            if disp_snapshots:
                quote_cutoff = today_tw - timedelta(days=45)
                recent_quotes = list(
                    session.scalars(
                        select(DailyQuote)
                        .where(
                            DailyQuote.stock_id.in_(list(disp_snapshots.keys())),
                            DailyQuote.trade_date >= quote_cutoff,
                        )
                        .order_by(DailyQuote.trade_date.asc())
                    ).all()
                )
                for dq in recent_quotes:
                    quotes_by_stock.setdefault(dq.stock_id, []).append(
                        {
                            "trade_date": dq.trade_date,
                            "close": dq.close,
                            "low": dq.low,
                            "volume_lots": dq.volume_lots,
                        }
                    )

        ma20_vol_map: dict[str, float] = {}
        for sid, q_rows in quotes_by_stock.items():
            vols = [
                int(r["volume_lots"])
                for r in q_rows
                if r["trade_date"] < today_tw and r.get("volume_lots") is not None
            ][-20:]
            if vols:
                ma20_vol_map[sid] = round(sum(vols) / float(len(vols)), 2)

        # Step 2: Fetch MIS/Yahoo realtime quotes OUTSIDE any DB session (timeout=4.0s)
        if disp_snapshots:
            try:
                from backend.services.stock_providers import get_stock_provider

                stk_prov = get_stock_provider()
                if stk_prov.provider_name == "yuanta" and hasattr(stk_prov, "ensure_disposition_subscribed"):
                    stk_prov.ensure_disposition_subscribed(
                        list(disp_snapshots.keys()),
                        {sid: d["market"] for sid, d in disp_snapshots.items()},
                    )
            except Exception:
                pass

        all_market_map = {**pred_market_map, **{sid: d["market"] for sid, d in disp_snapshots.items()}}
        realtime_overrides: dict[str, dict[str, Any]] = {}
        if all_market_map:
            quotes = fetch_realtime_quotes(
                list(all_market_map.keys()),
                all_market_map,
                timeout=4.0,
            )
            realtime_overrides = {
                q["stock_id"]: q for q in quotes if q.get("stock_id")
            }
            if realtime_overrides:
                try:
                    from backend.services.stock_providers import get_stock_provider

                    stk_prov = get_stock_provider()
                    if hasattr(stk_prov, "record_live_tick"):
                        today_iso = today_tw.isoformat()
                        for sid, rt_q in realtime_overrides.items():
                            if (
                                rt_q.get("quote_date") == today_iso
                                and rt_q.get("price")
                                and rt_q.get("source") != "yahoo"
                            ):
                                stk_prov.record_live_tick(
                                    sid,
                                    rt_q.get("price"),
                                    rt_q.get("volume_lots"),
                                    data_date=today_iso,
                                    now_tw=now_tw,
                                )
                except Exception:
                    pass

        # Step 3: Short DB write for volume spike alerts & alert evaluation
        class _QuoteView:
            __slots__ = ("trade_date", "close", "low")
            def __init__(self, d: dict[str, Any]) -> None:
                self.trade_date = d["trade_date"]
                self.close = d["close"]
                self.low = d["low"]

        with SessionLocal() as session:
            spike_alerts_created = False
            for stock_id, disp in disp_snapshots.items():
                rt_q = realtime_overrides.get(stock_id)
                if rt_q is None or rt_q.get("quote_date") != today_tw.isoformat():
                    continue
                current_price = float(rt_q.get("price") or 0.0)
                volume_lots = int(rt_q.get("volume_lots") or 0)
                if current_price <= 0 or volume_lots <= 0:
                    continue

                daily_change_pct = float(
                    rt_q.get("change_pct") if rt_q.get("change_pct") is not None else 0.0
                )
                base_price = disp["base_close_price"]
                cum_ret = (
                    round(((current_price - base_price) / base_price) * 100.0, 2)
                    if base_price > 0
                    else 0.0
                )
                limit_down_raw = rt_q.get("limit_down_price")
                limit_down_price = (
                    float(limit_down_raw) if limit_down_raw is not None else None
                )

                stock_quotes = [_QuoteView(q) for q in quotes_by_stock.get(stock_id, [])]
                latest_q = stock_quotes[-1] if stock_quotes else None
                rt_low = rt_q.get("low")
                eff_low = (
                    float(rt_low)
                    if rt_low is not None and float(rt_low) > 0
                    else (
                        float(latest_q.low)
                        if latest_q
                        and latest_q.trade_date == today_tw
                        and latest_q.low
                        and float(latest_q.low) > 0
                        else None
                    )
                )
                _, _, is_ma20_pullback = compute_ma20_pullback(
                    stock_quotes,
                    current_price,
                    effective_quote_date=today_tw,
                    intraday_low=eff_low,
                )

                spike_strategy_tags: list[str] = []
                if is_prodigal_zone_hit(
                    cum_ret,
                    daily_change_pct,
                    current_price=current_price,
                    limit_down_price=limit_down_price,
                ):
                    spike_strategy_tags.append("浪子回頭")
                if cum_ret <= -20.0:
                    spike_strategy_tags.append("日落西山")
                if is_ma20_pullback:
                    spike_strategy_tags.append("柳暗花明")

                if not spike_strategy_tags:
                    continue

                trade_ts = None
                if rt_q.get("last_trade_ts"):
                    try:
                        trade_ts = datetime.fromisoformat(str(rt_q["last_trade_ts"]))
                    except Exception:
                        trade_ts = None

                spike_events = volume_spike_monitor.evaluate_tick(
                    stock_id=stock_id,
                    stock_name=disp["stock_name"],
                    strategy_tags=spike_strategy_tags,
                    price=current_price,
                    change_pct=daily_change_pct,
                    cum_volume=volume_lots,
                    ma20_vol_lots=ma20_vol_map.get(stock_id),
                    day_low=eff_low,
                    limit_down_price=limit_down_price,
                    bid1_price=rt_q.get("bid1_price"),
                    bid1_vol=rt_q.get("bid1_vol"),
                    ask1_price=rt_q.get("ask1_price"),
                    ask1_vol=rt_q.get("ask1_vol"),
                    vwap=rt_q.get("vwap"),
                    match_history=rt_q.get("match_history"),
                    trade_timestamp=trade_ts,
                    timestamp=now_tw,
                    quote_source=str(rt_q.get("source") or "public"),
                    market=disp["market"],
                )
                for spike_event in spike_events:
                    session.add(
                        Alert(
                            stock_id=spike_event["stock_id"],
                            stock_name=spike_event["stock_name"],
                            market=spike_event["market"],
                            alert_type="VOLUME_SPIKE",
                            severity="CRITICAL",
                            title=spike_event["title"],
                            message=spike_event["message"],
                            trigger_value=float(spike_event["delta_vol"]),
                            threshold_value=round(
                                float(spike_event["mean_vol"]) * 3.0, 2
                            ),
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

            if spike_alerts_created:
                session.commit()

            evaluate_all_alerts(session, realtime_overrides=realtime_overrides)
    except Exception as exc:
        logger.warning("Intraday 15s monitor error: %s", exc)
    finally:
        _intraday_monitor_lock.release()


def start_scheduler() -> BackgroundScheduler:
    """Start the singleton APScheduler with daily 14:30 & 17:00-21:00 5-min jobs."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    scheduler = BackgroundScheduler(timezone="Asia/Taipei")
    scheduler.add_job(
        refresh_active_flags_job,
        trigger=CronTrigger(
            day_of_week="mon-fri", hour=0, minute=5, timezone="Asia/Taipei"
        ),
        id="midnight_active_flags_rollover",
        name="Midnight Active Disposition Flags Rollover (00:05 Asia/Taipei)",
        replace_existing=True,
    )
    for hh, mm in [(13, 35), (14, 0)]:
        scheduler.add_job(
            refresh_closing_quotes_cache_job,
            trigger=CronTrigger(
                day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Taipei"
            ),
            id=f"post_market_rt_cache_{hh:02d}{mm:02d}",
            name=f"Post-Market Closing Quotes Cache Refresh ({hh:02d}:{mm:02d} Asia/Taipei)",
            replace_existing=True,
        )
    for hh, mm in [(14, 30), (15, 0), (16, 0), (17, 30)]:
        scheduler.add_job(
            run_daily_sync,
            trigger=CronTrigger(
                day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Taipei"
            ),
            id=f"daily_post_market_sync_{hh:02d}{mm:02d}",
            name=f"TWSE/TPEx Daily Post-Market Sync ({hh:02d}:{mm:02d} Asia/Taipei)",
            replace_existing=True,
        )
    # 17:20 ~ 20:30: High-frequency 2-minute announcement poll
    for job_id, hour_expr, min_expr in [
        ("post_market_announcement_poll_17", 17, "20-59/2"),
        ("post_market_announcement_poll_18_19", "18-19", "*/2"),
        ("post_market_announcement_poll_20", 20, "0-30/2"),
    ]:
        scheduler.add_job(
            run_announcement_sync,
            trigger=CronTrigger(
                day_of_week="mon-fri",
                hour=hour_expr,
                minute=min_expr,
                timezone="Asia/Taipei",
            ),
            id=job_id,
            name=f"TWSE/TPEx High-Freq Announcement Poll ({hour_expr}:{min_expr} Asia/Taipei)",
            replace_existing=True,
        )

    # 08:30 ~ 17:19 & 20:31 ~ 23:00: 20-minute announcement poll
    for job_id, hour_expr, min_expr in [
        ("announcement_poll_08", 8, "30,50"),
        ("announcement_poll_09_16", "9-16", "*/20"),
        ("announcement_poll_17_early", 17, "0"),
        ("announcement_poll_20_late", 20, "40"),
        ("announcement_poll_21_22", "21-22", "*/20"),
        ("announcement_poll_23", 23, "0"),
    ]:
        scheduler.add_job(
            run_announcement_sync,
            trigger=CronTrigger(
                day_of_week="mon-fri",
                hour=hour_expr,
                minute=min_expr,
                timezone="Asia/Taipei",
            ),
            id=job_id,
            name=f"TWSE/TPEx 20-Min Announcement Poll ({hour_expr}:{min_expr} Asia/Taipei)",
            replace_existing=True,
        )

    from backend.crawler.issued_shares import refresh_issued_shares
    from backend.crawler.trading_flags import refresh_trading_flags

    scheduler.add_job(
        refresh_trading_flags,
        trigger=CronTrigger(
            day_of_week="mon-fri", hour=8, minute=30, timezone="Asia/Taipei"
        ),
        id="trading_flags_pre_market",
        name="Trading Flags Pre-Market Refresh (08:30 Asia/Taipei)",
        replace_existing=True,
    )
    scheduler.add_job(
        refresh_trading_flags,
        trigger=CronTrigger(
            day_of_week="mon-fri", hour=18, minute=30, timezone="Asia/Taipei"
        ),
        id="trading_flags_post_market",
        name="Trading Flags Post-Market Refresh (18:30 Asia/Taipei)",
        replace_existing=True,
    )
    scheduler.add_job(
        refresh_issued_shares,
        trigger=CronTrigger(
            day_of_week="mon-fri", hour=8, minute=30, timezone="Asia/Taipei"
        ),
        id="issued_shares_pre_market",
        name="Issued Shares Pre-Market Refresh (08:30 Asia/Taipei)",
        replace_existing=True,
    )
    scheduler.add_job(
        refresh_issued_shares,
        trigger=CronTrigger(
            day_of_week="mon-fri", hour=18, minute=30, timezone="Asia/Taipei"
        ),
        id="issued_shares_post_market",
        name="Issued Shares Post-Market Refresh (18:30 Asia/Taipei)",
        replace_existing=True,
    )
    scheduler.add_job(
        run_intraday_disposition_and_prediction_monitor,
        trigger=IntervalTrigger(seconds=15, timezone="Asia/Taipei"),
        id="intraday_10s_monitor",
        name="Intraday 15s Disposition & Prediction Monitor (09:00-13:31 Asia/Taipei)",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    with SessionLocal() as session:
        _try_cleanup_disallowed_alerts(session)
    scheduler.start()
    _scheduler = scheduler
    logger.info("APScheduler started (14:30 daily sync + 17:00-21:00 5-min announcement poll).")
    return scheduler


def stop_scheduler() -> None:
    """Shut down the background scheduler if running."""
    global _scheduler
    if _scheduler is not None:
        if _scheduler.running:
            _scheduler.shutdown(wait=False)
        _scheduler = None


def is_scheduler_running() -> bool:
    """Return True if the APScheduler instance is active."""
    return _scheduler is not None and _scheduler.running
