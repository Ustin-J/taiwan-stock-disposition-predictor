"""FastAPI application entrypoint for Taiwan Stock Disposition Predictor."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path
import threading
from typing import Any, AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.auth import router as auth_router
from backend.api.routes import public_router, router as api_router
from backend.routers.market import (
    internal_router as market_internal_router,
    router as market_router,
)
from backend.routers.stock_detail import (
    internal_router as stock_detail_internal_router,
    router as stock_detail_router,
)

logger = logging.getLogger(__name__)

FRONTEND_OUT_DIR = Path(__file__).resolve().parent.parent / "frontend" / "out"


def _collect_monitored_stock_market_map(db: Any, today_tw: Any) -> dict[str, str]:
    """Collect active/recent disposition & attention stocks for fast K-line sync."""
    from datetime import timedelta

    from sqlalchemy import select

    from backend.db.models import AttentionHistory, DispositionHistory

    stock_market_map: dict[str, str] = {}

    disp_cutoff = today_tw - timedelta(days=45)
    disp_rows = db.execute(
        select(DispositionHistory.stock_id, DispositionHistory.market).where(
            DispositionHistory.end_date >= disp_cutoff
        )
    ).all()
    for sid, mkt in disp_rows:
        if sid and mkt:
            stock_market_map[sid] = mkt

    att_cutoff = today_tw - timedelta(days=7)
    att_rows = db.execute(
        select(AttentionHistory.stock_id, AttentionHistory.market).where(
            AttentionHistory.announce_date >= att_cutoff
        )
    ).all()
    for sid, mkt in att_rows:
        if sid and mkt and sid not in stock_market_map:
            stock_market_map[sid] = mkt

    return stock_market_map


def _run_phase1_core_sync(is_retry: bool = False) -> int:
    """Phase 1: Fast complete startup (< 25s) with 45-day notices, 3mo K-lines, base prices, flags & alerts."""
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    import time as pytime

    from sqlalchemy import func, select

    from backend.crawler.backfill import populate_disposition_base_prices
    from backend.crawler.issued_shares import refresh_issued_shares
    from backend.crawler.scheduler import refresh_closing_quotes_cache_job
    from backend.crawler.tpex import TPExCrawler
    from backend.crawler.trading_flags import refresh_trading_flags
    from backend.crawler.twse import TWSECrawler
    from backend.db.crud import (
        bulk_upsert_attention_history,
        bulk_upsert_disposition_history,
        refresh_disposition_active_flags,
    )
    from backend.db.database import SessionLocal
    from backend.db.models import DispositionHistory
    from backend.engine.alerts_engine import evaluate_all_alerts
    from backend.engine.tingpai import invalidate_official_tingpai_cache
    from backend.sync_state import set_sync_state

    today_tw = datetime.now(timezone(timedelta(hours=8))).date()
    tag = "retry" if is_retry else "startup"
    phase1_t0 = pytime.monotonic()

    # Launch independent metadata caches (trading flags & issued shares) in parallel;
    # industry map is deferred until after initial_sync completes to avoid startup CPU/network contention.
    meta_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="phase1-meta")
    flags_future = meta_executor.submit(refresh_trading_flags)
    shares_future = meta_executor.submit(refresh_issued_shares)

    # Step 1: 45-day (or 65-day if DB has no 91xxxx TDR history) official attention notices + dispositions
    set_sync_state(stage="正在同步近45日注意股與處置公告...")
    t0 = pytime.monotonic()
    try:
        from backend.db.models import AttentionHistory

        invalidate_official_tingpai_cache()
        with SessionLocal() as check_db:
            has_recent_tdr = (
                check_db.scalar(
                    select(AttentionHistory.id)
                    .where(
                        AttentionHistory.stock_id.like("91%"),
                        AttentionHistory.announce_date >= today_tw - timedelta(days=60),
                    )
                    .limit(1)
                )
                is not None
            )
        lookback_days = 45 if has_recent_tdr else 65
        if not has_recent_tdr:
            logger.info("[Phase1:%s] No 91xxxx TDR history in last 60d; expanding lookback to %dd.", tag, lookback_days)
        start_45d = today_tw - timedelta(days=lookback_days)

        def _fetch_twse() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            twse = TWSECrawler(rate_limit_sec=0.3)
            return twse.fetch_attention_notices(start_45d, today_tw), twse.fetch_dispositions(
                start_45d, today_tw
            )

        def _fetch_tpex() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            tpex = TPExCrawler(rate_limit_sec=0.3)
            return tpex.fetch_attention_notices(start_45d, today_tw), tpex.fetch_dispositions(
                start_45d, today_tw
            )

        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="phase1-crawl") as crawl_pool:
            twse_fut = crawl_pool.submit(_fetch_twse)
            tpex_fut = crawl_pool.submit(_fetch_tpex)
            twse_att, twse_disp = twse_fut.result()
            tpex_att, tpex_disp = tpex_fut.result()

        attentions = twse_att + tpex_att
        dispositions = twse_disp + tpex_disp

        with SessionLocal() as db:
            att_saved = bulk_upsert_attention_history(db, attentions)
            disp_saved = bulk_upsert_disposition_history(db, dispositions)
            refresh_disposition_active_flags(db, today_tw)

        logger.info(
            "[Phase1:%s] Step 1 (45d notices=%d, disp=%d) done in %.2fs",
            tag,
            att_saved,
            disp_saved,
            pytime.monotonic() - t0,
        )
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 1 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step1: {exc}")

    # Step 2: Fast 3-month K-line & indicator sync for monitored stocks
    set_sync_state(stage="正在高速補齊監控股3個月K線與技術指標...")
    t0 = pytime.monotonic()
    try:
        from backend.crawler.fast_kline import sync_target_stocks_klines

        with SessionLocal() as db:
            stock_market_map = _collect_monitored_stock_market_map(db, today_tw)
            kline_res = sync_target_stocks_klines(db, stock_market_map, include_db_targets=False)
        logger.info(
            "[Phase1:%s] Step 2 (fast_kline stocks=%d, res=%s) done in %.2fs",
            tag,
            len(stock_market_map),
            kline_res,
            pytime.monotonic() - t0,
        )
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 2 (fast_kline) failed: %s", tag, exc)
        set_sync_state(last_error=f"Step2: {exc}")

    # Step 3: Disposition base price recalculation (after K-lines are populated)
    set_sync_state(stage="正在精準重算處置基準價...")
    t0 = pytime.monotonic()
    try:
        with SessionLocal() as db:
            base_updated = populate_disposition_base_prices(db, refresh_recent=True)
        logger.info(
            "[Phase1:%s] Step 3 (base_prices updated=%d) done in %.2fs",
            tag,
            base_updated,
            pytime.monotonic() - t0,
        )
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 3 (base_prices) failed: %s", tag, exc)
        set_sync_state(last_error=f"Step3: {exc}")

    # Step 4: Closing / intraday realtime quotes cache
    set_sync_state(stage="正在抓取最新收盤與即時報價...")
    t0 = pytime.monotonic()
    try:
        refresh_closing_quotes_cache_job()
        logger.info("[Phase1:%s] Step 4 (realtime quotes) done in %.2fs", tag, pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 4 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step4: {exc}")

    # Step 5 & 6: Await parallel trading flags & issued shares caches
    set_sync_state(stage="正在確認資／券／沖／期與已發行股數快取...")
    try:
        flags_future.result(timeout=20)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 5 (trading flags) failed: %s", tag, exc)
        set_sync_state(last_error=f"Step5: {exc}")
    try:
        shares_future.result(timeout=20)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 6 (issued shares) failed: %s", tag, exc)
        set_sync_state(last_error=f"Step6: {exc}")
    finally:
        meta_executor.shutdown(wait=False)

    # Step 7: Strategy alerts evaluation
    set_sync_state(stage="正在重算處置策略警示...")
    t0 = pytime.monotonic()
    try:
        with SessionLocal() as db:
            evaluate_all_alerts(db)
        logger.info("[Phase1:%s] Step 7 (alerts) done in %.2fs", tag, pytime.monotonic() - t0)
    except Exception as exc:
        logger.warning("[Phase1:%s] Step 7 failed: %s", tag, exc)
        set_sync_state(last_error=f"Step7: {exc}")

    logger.info("[Phase1:%s] Total Phase 1 completed in %.2fs", tag, pytime.monotonic() - phase1_t0)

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
    """Phase 2: Lightweight fallback if Phase 1 fast K-line sync left < 30 trading days."""
    from datetime import datetime, timedelta, timezone
    import os
    import time as pytime

    from sqlalchemy import func, select

    from backend.crawler.backfill import (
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

        if os.getenv("RENDER"):
            logger.info("[Phase2] Running on Render with %d trading days; skipping heavy full-market crawl.", distinct_days)
            return

        logger.info("[Phase2] DB has %d trading days (< 30); running lightweight 5-day backfill...", distinct_days)
        set_sync_state(is_backfilling=True)
        t0 = pytime.monotonic()
        today_tw = datetime.now(timezone(timedelta(hours=8))).date()
        with SessionLocal() as db:
            run_backfill(db, days=5, end_date=today_tw, rate_limit_sec=0.45)
            populate_disposition_base_prices(db, refresh_recent=True)
            evaluate_all_alerts(db)
        logger.info("[Phase2] Lightweight backfill completed in %.2fs", pytime.monotonic() - t0)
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

    # Defer industry map fetch until 15s after initial_sync completes so it never competes with startup
    def _deferred_industry_refresh() -> None:
        try:
            pytime.sleep(15.0)
            from backend.services.industry_service import refresh_industry_map

            refresh_industry_map(force=False)
        except Exception as exc:
            logger.debug("Deferred industry map refresh skipped: %s", exc)

    threading.Thread(
        target=_deferred_industry_refresh,
        name="deferred-industry-refresh",
        daemon=True,
    ).start()

    def _deferred_market_warmup() -> None:
        try:
            pytime.sleep(5.0)
            from backend.db.database import SessionLocal
            from backend.services.market_service import sync_market_kline_and_chips

            with SessionLocal() as db:
                sync_market_kline_and_chips(db, lookback_days=1200, chips_days=90)
        except Exception as exc:
            logger.debug("Deferred market kline/chips warmup skipped: %s", exc)

    threading.Thread(
        target=_deferred_market_warmup,
        name="deferred-market-warmup",
        daemon=True,
    ).start()

    _run_phase2_backfill_if_needed()

    # Background 2026-08-10+ disposition & quote backfill (only if missing Aug/Sep history)
    try:
        from datetime import date
        from sqlalchemy import func, select
        from backend.crawler.backfill import backfill_historical_dispositions_and_quotes
        from backend.db.database import SessionLocal
        from backend.db.models import DispositionHistory

        need_hist_backfill = False
        with SessionLocal() as db:
            min_disp_dt = db.scalar(select(func.min(DispositionHistory.start_date)))
            if min_disp_dt is None or min_disp_dt > date(2026, 8, 25):
                need_hist_backfill = True
        if need_hist_backfill:
            backfill_historical_dispositions_and_quotes()
    except Exception as exc:
        logger.warning("Background 2026-08-10+ historical backfill skipped: %s", exc)

    # Background 365-day attention & disposition backfill (only if earliest attention is newer than today - 300d)
    try:
        from datetime import datetime, timedelta, timezone
        from sqlalchemy import func, select
        from backend.crawler.backfill import backfill_365d_attention_and_dispositions
        from backend.db.database import SessionLocal
        from backend.db.models import AttentionHistory

        today_tw = datetime.now(timezone(timedelta(hours=8))).date()
        need_365d = False
        with SessionLocal() as db:
            min_att_dt = db.scalar(select(func.min(AttentionHistory.announce_date)))
            if min_att_dt is None or min_att_dt > (today_tw - timedelta(days=300)):
                need_365d = True
        if need_365d:
            backfill_365d_attention_and_dispositions(days=365)
    except Exception as exc:
        logger.warning("Background 365d attention backfill skipped: %s", exc)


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
        from backend.services.taifex_backfill import trigger_taifex_backfill_async

        trigger_taifex_backfill_async(force=True)
    except Exception as exc:
        logger.debug("Startup TAIFEX backfill trigger skipped: %s", exc)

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
        try:
            from backend.services.stock_providers import close_stock_providers

            close_stock_providers()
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
app.include_router(market_router)
app.include_router(market_internal_router)
app.include_router(stock_detail_router)
app.include_router(stock_detail_internal_router)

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
