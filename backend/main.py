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


def _run_phase1_core_sync(is_retry: bool = False) -> int:
    """Phase 1: Fast core startup (10-20s) with independent fault-tolerant steps."""
    from datetime import datetime, timedelta, timezone
    import time as pytime

    from sqlalchemy import func, select

    from backend.crawler.issued_shares import refresh_issued_shares
    from backend.crawler.scheduler import (
        refresh_closing_quotes_cache_job,
        run_announcement_sync,
        run_daily_sync,
    )
    from backend.crawler.trading_flags import refresh_trading_flags
    from backend.db.crud import refresh_disposition_active_flags
    from backend.db.database import SessionLocal
    from backend.db.models import DailyQuote, DispositionHistory
    from backend.engine.alerts_engine import evaluate_all_alerts
    from backend.sync_state import set_sync_state

    today_tw = datetime.now(timezone(timedelta(hours=8))).date()
    tag = "retry" if is_retry else "startup"

    # Step 1: Active disposition flags + official announcements + latest 1-day daily sync
    set_sync_state(stage="正在同步最新處置公告、注意股與日線...")
    t0 = pytime.monotonic()
    try:
        with SessionLocal() as db:
            refresh_disposition_active_flags(db, today_tw)
            run_announcement_sync(db=db, target_date=today_tw)
            latest_q_date = db.scalar(select(func.max(DailyQuote.trade_date)))
            if latest_q_date is None or latest_q_date < (today_tw - timedelta(days=3)):
                run_daily_sync(db=db, target_date=today_tw)
        logger.info("[Phase1:%s] Step 1 (announcements & core sync) done in %.2fs", tag, pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 1 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step1: {exc}")

    pytime.sleep(0.4)

    # Step 2: Closing / intraday realtime quotes cache
    set_sync_state(stage="正在抓取最新收盤與即時報價...")
    t0 = pytime.monotonic()
    try:
        refresh_closing_quotes_cache_job()
        logger.info("[Phase1:%s] Step 2 (realtime quotes) done in %.2fs", tag, pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 2 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step2: {exc}")

    pytime.sleep(0.4)

    # Step 3: Trading flags (資/券/沖/期)
    set_sync_state(stage="正在載入資／券／沖／期交易資格名單...")
    t0 = pytime.monotonic()
    try:
        refresh_trading_flags()
        logger.info("[Phase1:%s] Step 3 (trading flags) done in %.2fs", tag, pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 3 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step3: {exc}")

    pytime.sleep(0.4)

    # Step 4: Issued shares (turnover denominator)
    set_sync_state(stage="正在載入上市櫃已發行普通股數...")
    t0 = pytime.monotonic()
    try:
        refresh_issued_shares()
        logger.info("[Phase1:%s] Step 4 (issued shares) done in %.2fs", tag, pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 4 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step4: {exc}")

    pytime.sleep(0.4)

    # Step 5: Strategy alerts evaluation
    set_sync_state(stage="正在重算處置策略警示...")
    t0 = pytime.monotonic()
    try:
        with SessionLocal() as db:
            evaluate_all_alerts(db)
        logger.info("[Phase1:%s] Step 5 (alerts) done in %.2fs", tag, pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 5 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step5: {exc}")

    active_cnt = 0
    try:
        with SessionLocal() as db:
            active_cnt = (
                db.scalar(
                    select(func.count(DispositionHistory.id)).where(
                        DispositionHistory.start_date <= today_tw,
                        DispositionHistory.end_date >= today_tw,
                    )
                )
                or 0
            )
    except Exception:
        pass
    return int(active_cnt)


def _run_phase2_backfill_if_needed() -> None:
    """Phase 2: Background 35-day historical backfill if DB has < 30 trading days."""
    import time as pytime

    from sqlalchemy import func, select

    from backend.crawler.backfill import (
        compute_all_indicators,
        populate_disposition_base_prices,
        run_backfill,
    )
    from backend.db.database import SessionLocal
    from backend.db.models import DailyQuote
    from backend.engine.alerts_engine import evaluate_all_alerts
    from backend.sync_state import set_sync_state

    try:
        with SessionLocal() as db:
            distinct_days = db.scalar(select(func.count(func.distinct(DailyQuote.trade_date)))) or 0
            if distinct_days >= 30:
                logger.info("[Phase2] DB already has %d trading days; skipping backfill.", distinct_days)
                return

        logger.info("[Phase2] DB has %d trading days (< 30); starting 35-day background backfill...", distinct_days)
        set_sync_state(is_backfilling=True)
        t0 = pytime.monotonic()
        with SessionLocal() as db:
            run_backfill(db, days=35, rate_limit_sec=0.45)
            populate_disposition_base_prices(db, refresh_recent=True)
            compute_all_indicators(db)
            evaluate_all_alerts(db)
        logger.info("[Phase2] Historical backfill completed in %.2fs", pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase2] Background backfill failed: %s", exc)
        set_sync_state(last_error=f"Phase2: {exc}")
    finally:
        set_sync_state(is_backfilling=False)


def _bootstrap_empty_db_in_background() -> None:
    """Two-phase startup: fast core sync (unlocks UI), then background historical backfill."""
    import time as pytime

    from backend.sync_state import set_sync_state

    set_sync_state(
        initial_sync_done=False,
        is_syncing=True,
        is_backfilling=False,
        stage="正在同步證交所與櫃買中心最新資料...",
        clear_error=True,
    )
    active_cnt = 0
    try:
        active_cnt = _run_phase1_core_sync(is_retry=False)
    finally:
        set_sync_state(
            initial_sync_done=True,
            is_syncing=False,
            stage="資料同步完成",
        )

    if active_cnt == 0:
        logger.warning("[Phase1] active_dispositions_count == 0; scheduling retry in 15s...")
        pytime.sleep(15.0)
        _run_phase1_core_sync(is_retry=True)

    _run_phase2_backfill_if_needed()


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
