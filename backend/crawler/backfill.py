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
