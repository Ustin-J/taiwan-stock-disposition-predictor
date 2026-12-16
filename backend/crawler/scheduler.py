"""APScheduler daily post-market sync job (14:30 Asia/Taipei)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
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
