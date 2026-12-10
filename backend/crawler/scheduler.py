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
    db: Optional[Session] = None, target_date: Optional[date] = None
) -> dict[str, Any]:
    """Crawl today's TWSE & TPEx quotes, attentions, dispositions, and update indicators."""
    owns_session = db is None
    session = db if db is not None else SessionLocal()
    eff_date = target_date or datetime.now(TAIPEI_TZ).date()
    att_lookback_start = eff_date - timedelta(days=15)
    disp_lookback_start = eff_date - timedelta(days=25)

    try:
        twse = TWSECrawler()
        tpex = TPExCrawler()

        quotes = twse.fetch_daily_quotes_all() + tpex.fetch_daily_quotes_all()
        quotes_saved = bulk_upsert_daily_quotes(session, quotes)

        attentions = twse.fetch_attention_notices(att_lookback_start, eff_date) + (
            tpex.fetch_attention_notices(att_lookback_start, eff_date)
        )
        attentions_saved = bulk_upsert_attention_history(session, attentions)

        dispositions = twse.fetch_dispositions(disp_lookback_start, eff_date) + (
            tpex.fetch_dispositions(disp_lookback_start, eff_date)
        )
        dispositions_saved = bulk_upsert_disposition_history(session, dispositions)

        refresh_disposition_active_flags(session, eff_date)
        populate_disposition_base_prices(session)
        indicators_updated = compute_all_indicators(session)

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


def start_scheduler() -> BackgroundScheduler:
    """Start the singleton APScheduler with daily 14:30 Asia/Taipei post-market job."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    scheduler = BackgroundScheduler(timezone="Asia/Taipei")
    scheduler.add_job(
        run_daily_sync,
        trigger=CronTrigger(
            day_of_week="mon-fri", hour=14, minute=30, timezone="Asia/Taipei"
        ),
        id="daily_post_market_sync",
        name="TWSE/TPEx Daily Post-Market Sync (14:30 Asia/Taipei)",
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info("APScheduler started (daily sync at 14:30 Asia/Taipei).")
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
