"""Historical backfill and technical indicator computation."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.crawler.tpex import TPExCrawler
from backend.crawler.twse import TAIPEI_TZ, TWSECrawler
from backend.db.crud import (
    bulk_upsert_attention_history,
    bulk_upsert_daily_quotes,
    bulk_upsert_disposition_history,
    refresh_disposition_active_flags,
)
from backend.db.models import DailyQuote, DispositionHistory

logger = logging.getLogger(__name__)


def compute_indicators_for_stock(db: Session, stock_id: str) -> int:
    """Compute ma20, ma20_slope, bb_upper, bb_lower, bb_position for one stock."""
    stmt = (
        select(DailyQuote)
        .where(DailyQuote.stock_id == stock_id)
        .order_by(DailyQuote.trade_date.asc())
    )
    rows = list(db.execute(stmt).scalars().all())
    if not rows:
        return 0

    closes = pd.Series([r.close for r in rows], dtype="float64")
    ma20 = closes.rolling(window=20, min_periods=20).mean()
    std20 = closes.rolling(window=20, min_periods=20).std(ddof=0)
    prev_ma20 = ma20.shift(1)

    updated = 0
    for idx, row in enumerate(rows):
        if idx > 0 and row.prev_close is None:
            row.prev_close = rows[idx - 1].close
        if row.prev_close and row.prev_close > 0 and row.change_pct is None:
            row.change_pct = round((row.close - row.prev_close) / row.prev_close * 100, 2)
        if row.open > 0 and row.open_close_diff_pct is None:
            row.open_close_diff_pct = round((row.close - row.open) / row.open * 100, 2)

        m_val = ma20.iloc[idx]
        s_val = std20.iloc[idx]
        pm_val = prev_ma20.iloc[idx]

        if pd.notna(m_val):
            m_float = float(m_val)
            row.ma20 = round(m_float, 2)
            if pd.notna(pm_val) and float(pm_val) > 0:
                row.ma20_slope = round(((m_float - float(pm_val)) / float(pm_val)) * 100, 2)
            if pd.notna(s_val):
                s_float = float(s_val)
                row.bb_upper = round(m_float + 2.0 * s_float, 2)
                row.bb_lower = round(m_float - 2.0 * s_float, 2)
                if s_float > 0:
                    raw_pos = ((row.close - m_float) / (2.0 * s_float)) * 10.0
                    clamped = float(np.clip(raw_pos, -10.0, 10.0))
                    row.bb_position = round(clamped, 2)
                else:
                    row.bb_position = 0.0
            updated += 1

    return updated


def compute_all_indicators(db: Session) -> int:
    """Recompute rolling 20MA and Bollinger indicators for all stocks in daily_quotes."""
    stock_ids = list(db.execute(select(DailyQuote.stock_id).distinct()).scalars().all())
    total_updated = 0
    for sid in stock_ids:
        total_updated += compute_indicators_for_stock(db, sid)
    db.commit()
    return total_updated


BASE_PRICE_MAX_GAP_DAYS = 7


def _fetch_single_stock_yfinance_quotes(
    db: Session, stock_id: str, stock_name: str, market: str
) -> int:
    """Fetch 3-month unadjusted daily quotes for a single stock via yfinance and upsert."""
    try:
        import yfinance as yf
    except ImportError:
        logger.warning("yfinance not installed; cannot backfill single stock %s", stock_id)
        return 0

    suffix = ".TWO" if str(market).upper() == "TPEX" else ".TW"
    ticker_sym = f"{stock_id}{suffix}"
    try:
        hist = yf.Ticker(ticker_sym).history(period="3mo", auto_adjust=False)
    except Exception as exc:
        logger.warning("yfinance fetch failed for %s: %s", ticker_sym, exc)
        return 0

    if hist is None or hist.empty:
        return 0

    rows: list[dict[str, Any]] = []
    for idx, rec in hist.iterrows():
        close_val = rec.get("Close")
        if close_val is None or pd.isna(close_val) or float(close_val) <= 0:
            continue
        close_f = round(float(close_val), 2)
        open_val = rec.get("Open")
        high_val = rec.get("High")
        low_val = rec.get("Low")
        vol_val = rec.get("Volume")
        open_f = round(float(open_val), 2) if open_val is not None and pd.notna(open_val) else close_f
        high_f = round(float(high_val), 2) if high_val is not None and pd.notna(high_val) else close_f
        low_f = round(float(low_val), 2) if low_val is not None and pd.notna(low_val) else close_f
        vol_lots = int(round(float(vol_val) / 1000.0)) if vol_val is not None and pd.notna(vol_val) else 0
        trade_day = idx.date() if hasattr(idx, "date") else pd.Timestamp(idx).date()
        rows.append(
            {
                "stock_id": stock_id,
                "stock_name": stock_name,
                "market": str(market).upper(),
                "trade_date": trade_day,
                "open": open_f,
                "high": high_f,
                "low": low_f,
                "close": close_f,
                "volume_lots": max(0, vol_lots),
            }
        )

    if not rows:
        return 0
    return bulk_upsert_daily_quotes(db, rows)


def _find_prev_trading_quote(db: Session, stock_id: str, start_date: date) -> Optional[DailyQuote]:
    """Return the latest DailyQuote strictly before start_date within BASE_PRICE_MAX_GAP_DAYS."""
    prev_quote = db.execute(
        select(DailyQuote)
        .where(
            DailyQuote.stock_id == stock_id,
            DailyQuote.trade_date < start_date,
        )
        .order_by(DailyQuote.trade_date.desc())
        .limit(1)
    ).scalar_one_or_none()
    if prev_quote is None:
        return None
    if (start_date - prev_quote.trade_date).days > BASE_PRICE_MAX_GAP_DAYS:
        return None
    return prev_quote


def populate_disposition_base_prices(db: Session, refresh_recent: bool = True) -> int:
    """Fill or refresh base_close_price on DispositionHistory using quote within 7 days before start_date."""
    stmt = select(DispositionHistory)
    if not refresh_recent:
        stmt = stmt.where(DispositionHistory.base_close_price.is_(None))
    dispositions = list(db.execute(stmt).scalars().all())
    cutoff_recent = datetime.now(TAIPEI_TZ).date() - timedelta(days=60)
    fetched_stocks: set[str] = set()
    updated = 0
    for disp in dispositions:
        is_recent_or_active = bool(disp.is_active or disp.start_date >= cutoff_recent)
        if disp.base_close_price is not None and not (refresh_recent and is_recent_or_active):
            continue

        prev_quote = _find_prev_trading_quote(db, disp.stock_id, disp.start_date)
        if prev_quote is None and is_recent_or_active and disp.stock_id not in fetched_stocks:
            fetched_stocks.add(disp.stock_id)
            _fetch_single_stock_yfinance_quotes(db, disp.stock_id, disp.stock_name, disp.market)
            prev_quote = _find_prev_trading_quote(db, disp.stock_id, disp.start_date)

        if prev_quote is not None:
            target_price = round(float(prev_quote.close), 2)
            if disp.base_close_price != target_price:
                disp.base_close_price = target_price
                updated += 1
        elif is_recent_or_active and disp.base_close_price is not None:
            # Never lock in stale/out-of-range (>7 days) base prices
            disp.base_close_price = None
            updated += 1
    if updated:
        db.commit()
    return updated


def _iter_weekdays(end_date: date, trading_days_target: int) -> list[date]:
    days: list[date] = []
    cursor = end_date
    while len(days) < trading_days_target:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    days.reverse()
    return days


def run_backfill(
    db: Session,
    days: int = 60,
    end_date: Optional[date] = None,
    rate_limit_sec: float = 0.6,
) -> dict[str, int]:
    """Backfill past 30-60 trading days from TWSE and TPEx and compute indicators."""
    target_end = end_date or datetime.now(TAIPEI_TZ).date()
    weekdays = _iter_weekdays(target_end, days)
    start_date = weekdays[0] if weekdays else target_end - timedelta(days=days)

    twse = TWSECrawler(rate_limit_sec=rate_limit_sec)
    tpex = TPExCrawler(rate_limit_sec=rate_limit_sec)

    quotes_saved = 0
    for trade_day in weekdays:
        twse_quotes = twse.fetch_daily_quotes_all(trade_day)
        if twse_quotes:
            quotes_saved += bulk_upsert_daily_quotes(db, twse_quotes)
        tpex_quotes = tpex.fetch_daily_quotes_all(trade_day)
        if tpex_quotes:
            quotes_saved += bulk_upsert_daily_quotes(db, tpex_quotes)

    attentions = twse.fetch_attention_notices(start_date, target_end) + tpex.fetch_attention_notices(
        start_date, target_end
    )
    attentions_saved = bulk_upsert_attention_history(db, attentions)

    dispositions = twse.fetch_dispositions(start_date, target_end) + tpex.fetch_dispositions(
        start_date, target_end
    )
    dispositions_saved = bulk_upsert_disposition_history(db, dispositions)

    refresh_disposition_active_flags(db, target_end)
    populate_disposition_base_prices(db)
    indicators_updated = compute_all_indicators(db)

    summary = {
        "quotes_saved": quotes_saved,
        "attentions_saved": attentions_saved,
        "dispositions_saved": dispositions_saved,
        "indicators_updated": indicators_updated,
    }
    logger.info("Backfill complete: %s", summary)
    return summary


def _iter_month_ranges(start_date: date, end_date: date) -> list[tuple[date, date]]:
    """Split [start_date, end_date] into calendar-month chunks."""
    ranges: list[tuple[date, date]] = []
    cur = start_date
    while cur <= end_date:
        if cur.month == 12:
            month_end = date(cur.year, 12, 31)
        else:
            month_end = date(cur.year, cur.month + 1, 1) - timedelta(days=1)
        chunk_end = min(month_end, end_date)
        ranges.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return ranges


def backfill_historical_dispositions_and_quotes(
    since_date: date = date(2026, 8, 10),
    quote_start_date: date = date(2026, 7, 1),
) -> dict[str, Any]:
    """Backfill 2026-08-10+ dispositions (chunked by month) and 2026-07-01+ quotes via yfinance.

    Follows strict 'fetch external HTTP first, then short SQLite WAL write' rule.
    """
    import time as pytime
    import yfinance as yf
    from sqlalchemy import func

    from backend.crawler.fast_kline import _build_quote_rows_from_ohlcv, _extract_yf_ticker_records
    from backend.crawler.twse import is_tradable_stock_or_tdr
    from backend.db.database import SessionLocal

    t0 = pytime.monotonic()
    today_tw = datetime.now(TAIPEI_TZ).date()

    # 1. Fetch monthly TWSE & TPEx dispositions outside any DB transaction
    twse = TWSECrawler(rate_limit_sec=0.35)
    tpex = TPExCrawler(rate_limit_sec=0.35)
    merged_disps: dict[tuple[str, date], dict[str, Any]] = {}

    for m_start, m_end in _iter_month_ranges(since_date, today_tw):
        for row in twse.fetch_dispositions(m_start, m_end):
            merged_disps[(row["stock_id"], row["start_date"])] = row
        for row in tpex.fetch_dispositions(m_start, m_end):
            merged_disps[(row["stock_id"], row["start_date"])] = row

    disp_list = list(merged_disps.values())

    # 2. Short DB write for dispositions, then find stocks missing 2026-07-01+ quotes
    disps_saved = 0
    targets: dict[str, tuple[str, str]] = {}
    with SessionLocal() as db:
        if disp_list:
            disps_saved = bulk_upsert_disposition_history(db, disp_list)
            refresh_disposition_active_flags(db, today_tw)

        disp_rows = list(
            db.scalars(
                select(DispositionHistory).where(DispositionHistory.start_date >= since_date)
            ).all()
        )
        all_sids = sorted({d.stock_id for d in disp_rows if is_tradable_stock_or_tdr(d.stock_id)})
        min_date_map: dict[str, date] = {}
        if all_sids:
            for sid, min_dt in db.execute(
                select(DailyQuote.stock_id, func.min(DailyQuote.trade_date))
                .where(DailyQuote.stock_id.in_(all_sids))
                .group_by(DailyQuote.stock_id)
            ).all():
                if min_dt is not None:
                    min_date_map[sid] = min_dt

        need_cutoff = quote_start_date + timedelta(days=14)
        for d in disp_rows:
            if not is_tradable_stock_or_tdr(d.stock_id):
                continue
            min_dt = min_date_map.get(d.stock_id)
            if min_dt is None or min_dt > need_cutoff:
                targets[d.stock_id] = (d.stock_name, d.market)

    # 3. Batch-download yfinance history from 2026-07-01 outside any DB transaction
    all_quote_rows: list[dict[str, Any]] = []
    target_sids = sorted(targets.keys())
    if target_sids:
        end_str = (today_tw + timedelta(days=1)).isoformat()
        start_str = quote_start_date.isoformat()
        chunk_size = 50
        for i in range(0, len(target_sids), chunk_size):
            chunk_sids = target_sids[i : i + chunk_size]
            ticker_map = {
                sid: f"{sid}{'.TWO' if str(targets[sid][1]).upper() == 'TPEX' else '.TW'}"
                for sid in chunk_sids
            }
            chunk_tickers = [ticker_map[sid] for sid in chunk_sids]
            try:
                df = yf.download(
                    tickers=chunk_tickers,
                    start=start_str,
                    end=end_str,
                    auto_adjust=False,
                    group_by="ticker",
                    threads=True,
                    progress=False,
                )
                single_mode = len(chunk_tickers) == 1
                for sid in chunk_sids:
                    recs = _extract_yf_ticker_records(df, ticker_map[sid], single_mode)
                    if recs:
                        sname, smkt = targets[sid]
                        all_quote_rows.extend(
                            _build_quote_rows_from_ohlcv(
                                stock_id=sid,
                                stock_name=sname,
                                market=smkt,
                                records=recs,
                            )
                        )
            except Exception as exc:
                logger.warning("Historical yfinance download failed for chunk %d: %s", i, exc)

    # 4. Short DB write for quotes & indicators, then invalidate signal backtest cache
    quotes_saved = 0
    if all_quote_rows:
        with SessionLocal() as db:
            quotes_saved = bulk_upsert_daily_quotes(db, all_quote_rows)
            for sid in target_sids:
                compute_indicators_for_stock(db, sid)
            db.commit()

    try:
        from backend.services.stats_service import invalidate_signal_backtest_cache

        invalidate_signal_backtest_cache()
    except Exception:
        pass

    summary = {
        "dispositions_fetched": len(disp_list),
        "dispositions_saved": disps_saved,
        "quote_target_stocks": len(target_sids),
        "quotes_saved": quotes_saved,
        "elapsed_sec": round(pytime.monotonic() - t0, 2),
    }
    logger.info("Historical 2026-08-10+ backfill complete: %s", summary)
    return summary


def backfill_365d_attention_and_dispositions(days: int = 365) -> dict[str, Any]:
    """Backfill past 365 days (at least from Jan 1 of current year) of attention & disposition records.

    Fetches month-by-month outside any DB transaction, then upserts cleanly by unique keys.
    """
    import time as pytime

    from backend.db.database import SessionLocal

    t0 = pytime.monotonic()
    today_tw = datetime.now(TAIPEI_TZ).date()
    since_date = min(today_tw - timedelta(days=days), date(today_tw.year, 1, 1))

    twse = TWSECrawler(rate_limit_sec=0.35)
    tpex = TPExCrawler(rate_limit_sec=0.35)

    merged_att: dict[tuple[str, date], dict[str, Any]] = {}
    merged_disp: dict[tuple[str, date], dict[str, Any]] = {}

    for m_start, m_end in _iter_month_ranges(since_date, today_tw):
        try:
            for row in twse.fetch_attention_notices(m_start, m_end):
                merged_att[(row["stock_id"], row["announce_date"])] = row
        except Exception as exc:
            logger.warning("365d TWSE attention fetch failed (%s~%s): %s", m_start, m_end, exc)
        pytime.sleep(0.3)

        try:
            for row in tpex.fetch_attention_notices(m_start, m_end):
                merged_att[(row["stock_id"], row["announce_date"])] = row
        except Exception as exc:
            logger.warning("365d TPEx attention fetch failed (%s~%s): %s", m_start, m_end, exc)
        pytime.sleep(0.3)

        try:
            for row in twse.fetch_dispositions(m_start, m_end):
                merged_disp[(row["stock_id"], row["start_date"])] = row
        except Exception as exc:
            logger.warning("365d TWSE disposition fetch failed (%s~%s): %s", m_start, m_end, exc)
        pytime.sleep(0.3)

        try:
            for row in tpex.fetch_dispositions(m_start, m_end):
                merged_disp[(row["stock_id"], row["start_date"])] = row
        except Exception as exc:
            logger.warning("365d TPEx disposition fetch failed (%s~%s): %s", m_start, m_end, exc)
        pytime.sleep(0.3)

    att_list = list(merged_att.values())
    disp_list = list(merged_disp.values())

    att_saved = 0
    disp_saved = 0
    with SessionLocal() as db:
        if att_list:
            att_saved = bulk_upsert_attention_history(db, att_list)
        if disp_list:
            disp_saved = bulk_upsert_disposition_history(db, disp_list)
            refresh_disposition_active_flags(db, today_tw)

    elapsed = round(pytime.monotonic() - t0, 2)
    logger.info(
        "365d attention/disposition backfill completed in %.2fs (att=%d, disp=%d)",
        elapsed,
        att_saved,
        disp_saved,
    )
    return {
        "since_date": since_date.isoformat(),
        "attention_saved": att_saved,
        "dispositions_saved": disp_saved,
        "elapsed_sec": elapsed,
    }
