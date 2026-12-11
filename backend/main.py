"""FastAPI application entrypoint for Taiwan Stock Disposition Predictor."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path
import threading
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.auth import router as auth_router
from backend.api.routes import public_router, router as api_router

logger = logging.getLogger(__name__)

FRONTEND_OUT_DIR = Path(__file__).resolve().parent.parent / "frontend" / "out"


def _bootstrap_empty_db_in_background() -> None:
    """Populate SQLite on cold start and refresh active flags for today's Taiwan date."""
    try:
        from datetime import datetime, timedelta, timezone

        from backend.crawler.backfill import run_backfill
        from backend.crawler.scheduler import (
            refresh_closing_quotes_cache_job,
            run_announcement_sync,
            run_daily_sync,
            sync_missing_recent_quotes,
        )
        from backend.db.crud import refresh_disposition_active_flags
        from backend.db.database import SessionLocal
        from backend.db.models import DailyQuote, DispositionHistory
        from backend.engine.alerts_engine import evaluate_all_alerts

        today_tw = datetime.now(timezone(timedelta(hours=8))).date()

        with SessionLocal() as db:
            has_quotes = db.query(DailyQuote).limit(1).count() > 0
            has_disps = db.query(DispositionHistory).limit(1).count() > 0
            if has_quotes and has_disps:
                refresh_disposition_active_flags(db, today_tw)
                sync_missing_recent_quotes(db, lookback_weekdays=3)
                latest_disp = (
                    db.query(DispositionHistory)
                    .order_by(DispositionHistory.announce_date.desc())
                    .first()
                )
                if latest_disp is None or latest_disp.announce_date < (today_tw - timedelta(days=1)):
                    logger.info("Refreshing TWSE/TPEx disposition announcements on startup...")
                    run_announcement_sync(db=db, target_date=today_tw)
                refresh_closing_quotes_cache_job()
                return

        logger.info("Empty database detected on startup; running background backfill...")
        with SessionLocal() as db:
            run_backfill(db, days=22, rate_limit_sec=0.3)
            run_daily_sync(db=db)
            evaluate_all_alerts(db)
        refresh_closing_quotes_cache_job()
        logger.info("Background startup backfill completed.")
    except Exception as exc:
        logger.warning("Background startup backfill failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize database tables, cold-start backfill, and APScheduler."""
    app.state.scheduler = None

    try:
        from backend.db.database import init_db  # type: ignore

        init_db()
    except Exception as exc:
        logger.warning("init_db skipped or failed: %s", exc)

    threading.Thread(
        target=_bootstrap_empty_db_in_background,
        name="startup-db-bootstrap",
        daemon=True,
    ).start()

    try:
        from backend.crawler.trading_flags import refresh_trading_flags

        threading.Thread(
            target=refresh_trading_flags,
            name="startup-trading-flags",
            daemon=True,
        ).start()
    except Exception as exc:
        logger.warning("Trading flags startup thread skipped: %s", exc)

    try:
        from backend.crawler import scheduler as sched_mod  # type: ignore

        start_fn = getattr(sched_mod, "start_scheduler", None) or getattr(
            sched_mod, "create_scheduler", None
        )
        if callable(start_fn):
            sched = start_fn()
            app.state.scheduler = sched
    except Exception as exc:
        logger.info("Scheduler not started: %s", exc)

    try:
        yield
    finally:
        sched = getattr(app.state, "scheduler", None)
        if sched is not None and hasattr(sched, "shutdown"):
            try:
                sched.shutdown(wait=False)
            except Exception:
                pass
        else:
            try:
                from backend.crawler.scheduler import stop_scheduler  # type: ignore

                stop_scheduler()
            except Exception:
                pass


app = FastAPI(
    title="Taiwan Stock Disposition Predictor API",
    version="1.0.0",
    description="台股注意股聽牌預測、處置進度監控與量化統計引擎",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "*",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(public_router)
app.include_router(api_router)

if FRONTEND_OUT_DIR.is_dir():
    app.mount(
        "/",
        StaticFiles(directory=str(FRONTEND_OUT_DIR), html=True),
        name="frontend",
    )
else:
    @app.get("/")
    def root() -> dict[str, str]:
        return {
            "service": "taiwan-stock-disposition-predictor",
            "docs": "/docs",
            "note": "frontend/out not built yet; run 'cd frontend && npm run build'",
        }
