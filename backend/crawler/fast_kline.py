"""High-speed historical K-line (OHLCV) sync using yfinance batch download with TWSE/TPEx fallback."""

from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

import pandas as pd
import requests
import yfinance as yf
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.crawler.backfill import compute_indicators_for_stock
from backend.crawler.twse import (
    DEFAULT_HEADERS,
    TAIPEI_TZ,
    parse_int,
    parse_number,
    parse_roc_or_iso_date,
)
from backend.db.crud import bulk_upsert_daily_quotes
from backend.db.models import AttentionHistory, DailyQuote, DispositionHistory

logger = logging.getLogger(__name__)


def _normalize_market(market: Optional[str]) -> str:
    m = (market or "").strip().upper()
    if m in {"TPEX", "OTC", "TWO"}:
        return "TPEx"
    return "TWSE"


def _to_yf_ticker(stock_id: str, market: str) -> str:
    suffix = ".TWO" if _normalize_market(market) == "TPEx" else ".TW"
    return f"{stock_id.strip()}{suffix}"


def _month_starts_back(end_date: date, months: int = 3) -> list[date]:
    """Return first-of-month dates covering the last ``months`` calendar months (oldest first)."""
    result: list[date] = []
    year = end_date.year
    month = end_date.month
    for _ in range(months):
        result.append(date(year, month, 1))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    result.reverse()
    return result


def collect_core_monitor_stocks(
    db: Session, lookback_days: int = 45
) -> tuple[dict[str, str], dict[str, str]]:
    """Collect core monitored stocks (active/upcoming dispositions + recent attention stocks)."""
    today_tw = datetime.now(TAIPEI_TZ).date()
    disp_cutoff = today_tw - timedelta(days=7)
    att_cutoff = today_tw - timedelta(days=lookback_days)

    market_map: dict[str, str] = {}
    name_map: dict[str, str] = {}

    disps = db.scalars(
        select(DispositionHistory).where(
            (DispositionHistory.is_active.is_(True))
            | (DispositionHistory.end_date >= disp_cutoff)
            | (DispositionHistory.start_date > today_tw)
        )
    ).all()
    for d in disps:
        market_map[d.stock_id] = _normalize_market(d.market)
        if d.stock_name:
            name_map[d.stock_id] = d.stock_name

    atts = db.scalars(
        select(AttentionHistory).where(AttentionHistory.announce_date >= att_cutoff)
    ).all()
    for a in atts:
        market_map.setdefault(a.stock_id, _normalize_market(a.market))
        if a.stock_name and a.stock_id not in name_map:
            name_map[a.stock_id] = a.stock_name

    return market_map, name_map


def _resolve_stock_names(
    db: Session,
    stock_ids: list[str],
    initial_names: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    """Resolve human-readable stock names from caller map and existing DB tables."""
    names: dict[str, str] = dict(initial_names or {})
    missing = [sid for sid in stock_ids if not names.get(sid)]
    if not missing:
        return names

    for sid, sname in db.execute(
        select(DispositionHistory.stock_id, DispositionHistory.stock_name).where(
            DispositionHistory.stock_id.in_(missing)
        )
    ).all():
        if sname and sid not in names:
            names[sid] = sname

    missing = [sid for sid in stock_ids if not names.get(sid)]
    if missing:
        for sid, sname in db.execute(
            select(AttentionHistory.stock_id, AttentionHistory.stock_name).where(
                AttentionHistory.stock_id.in_(missing)
            )
        ).all():
            if sname and sid not in names:
                names[sid] = sname

    missing = [sid for sid in stock_ids if not names.get(sid)]
    if missing:
        for sid, sname in db.execute(
            select(DailyQuote.stock_id, DailyQuote.stock_name).where(
                DailyQuote.stock_id.in_(missing)
            )
        ).all():
            if sname and sid not in names:
                names[sid] = sname

    for sid in stock_ids:
        names.setdefault(sid, sid)
    return names


def _build_quote_rows_from_ohlcv(
    stock_id: str,
    stock_name: str,
    market: str,
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Sort OHLCV records by trade_date ascending and compute prev_close / change_pct."""
    by_date: dict[date, dict[str, Any]] = {}
    for rec in records:
        td = rec.get("trade_date")
        if td is not None:
            by_date[td] = rec

    sorted_dates = sorted(by_date.keys())
    rows: list[dict[str, Any]] = []
    prev_close_val: Optional[float] = None

    for td in sorted_dates:
        rec = by_date[td]
        open_p = round(float(rec["open"]), 2)
        high_p = round(float(rec["high"]), 2)
        low_p = round(float(rec["low"]), 2)
        close_p = round(float(rec["close"]), 2)
        vol_lots = max(0, int(rec.get("volume_lots") or 0))

        change_pct = (
            round(((close_p - prev_close_val) / prev_close_val) * 100.0, 2)
            if prev_close_val and prev_close_val > 0
            else None
        )
        oc_diff_pct = (
            round(((close_p - open_p) / open_p) * 100.0, 2) if open_p > 0 else None
        )

        rows.append(
            {
                "stock_id": stock_id,
                "stock_name": stock_name,
                "market": market,
                "trade_date": td,
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "prev_close": prev_close_val,
                "change_pct": change_pct,
                "open_close_diff_pct": oc_diff_pct,
                "volume_lots": vol_lots,
                "turnover_value": rec.get("turnover_value"),
                "turnover_rate": None,
            }
        )
        prev_close_val = close_p

    return rows


def _extract_yf_ticker_records(df: pd.DataFrame, yf_ticker: str, single_ticker: bool) -> list[dict[str, Any]]:
    """Extract raw OHLCV records for one ticker from a yfinance.download DataFrame."""
    if df is None or df.empty:
        return []

    sub: Optional[pd.DataFrame] = None
    if isinstance(df.columns, pd.MultiIndex):
        lvl0 = df.columns.get_level_values(0)
        lvl1 = df.columns.get_level_values(1)
        if yf_ticker in lvl0:
            sub = df[yf_ticker]
        elif yf_ticker in lvl1:
            sub = df.xs(yf_ticker, axis=1, level=1)
    elif single_ticker:
        sub = df

    if sub is None or sub.empty:
        return []

    records: list[dict[str, Any]] = []
    for idx, row in sub.iterrows():
        close_val = row.get("Close")
        open_val = row.get("Open")
        high_val = row.get("High")
        low_val = row.get("Low")
        if any(
            v is None or (isinstance(v, float) and math.isnan(v)) or pd.isna(v)
            for v in (close_val, open_val, high_val, low_val)
        ):
            continue
        close_f = float(close_val)
        if close_f <= 0:
            continue

        vol_val = row.get("Volume", 0)
        vol_shares = 0 if (vol_val is None or pd.isna(vol_val)) else int(float(vol_val))

        if isinstance(idx, pd.Timestamp):
            td = idx.date()
        elif isinstance(idx, datetime):
            td = idx.date()
        elif isinstance(idx, date):
            td = idx
        else:
            parsed = parse_roc_or_iso_date(str(idx)[:10])
            if parsed is None:
                continue
            td = parsed

        records.append(
            {
                "trade_date": td,
                "open": float(open_val),
                "high": float(high_val),
                "low": float(low_val),
                "close": close_f,
                "volume_lots": vol_shares // 1000,
                "turnover_value": None,
            }
        )
    return records


def _fetch_single_stock_monthly_fallback(
    stock_id: str, market: str, months: int = 3, timeout: float = 10.0
) -> list[dict[str, Any]]:
    """Fallback to TWSE STOCK_DAY or TPEx tradingStock monthly endpoint for one stock."""
    today_tw = datetime.now(TAIPEI_TZ).date()
    month_dates = _month_starts_back(today_tw, months=months)
    norm_mkt = _normalize_market(market)
    session = requests.Session()
    session.verify = False
    session.headers.update(DEFAULT_HEADERS)
    records: list[dict[str, Any]] = []

    if norm_mkt == "TWSE":
        session.headers["Referer"] = "https://www.twse.com.tw/"
        for m_date in month_dates:
            try:
                resp = session.get(
                    "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY",
                    params={
                        "date": m_date.strftime("%Y%m%d"),
                        "stockNo": stock_id,
                        "response": "json",
                    },
                    timeout=timeout,
                )
                resp.raise_for_status()
                payload = resp.json()
                for row in payload.get("data", []) or []:
                    if len(row) < 7:
                        continue
                    td = parse_roc_or_iso_date(row[0])
                    shares = parse_int(row[1], default=0) or 0
                    turnover_val = parse_number(row[2])
                    open_p = parse_number(row[3])
                    high_p = parse_number(row[4])
                    low_p = parse_number(row[5])
                    close_p = parse_number(row[6])
                    if td is None or None in (open_p, high_p, low_p, close_p):
                        continue
                    records.append(
                        {
                            "trade_date": td,
                            "open": open_p,
                            "high": high_p,
                            "low": low_p,
                            "close": close_p,
                            "volume_lots": shares // 1000,
                            "turnover_value": turnover_val,
                        }
                    )
            except Exception as exc:
                logger.debug("TWSE fallback failed for %s (%s): %s", stock_id, m_date, exc)
            time.sleep(0.25)
    else:
        session.headers["Referer"] = "https://www.tpex.org.tw/"
        for m_date in month_dates:
            try:
                resp = session.get(
                    "https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock",
                    params={
                        "date": m_date.strftime("%Y/%m/%d"),
                        "code": stock_id,
                        "response": "json",
                    },
                    timeout=timeout,
                )
                resp.raise_for_status()
                payload = resp.json()
                tables = payload.get("tables") or []
                rows = tables[0].get("data", []) if tables else payload.get("aaData", [])
                for row in rows or []:
                    if len(row) < 7:
                        continue
                    td = parse_roc_or_iso_date(row[0])
                    lots = parse_int(row[1], default=0) or 0
                    turnover_thousand = parse_number(row[2])
                    open_p = parse_number(row[3])
                    high_p = parse_number(row[4])
                    low_p = parse_number(row[5])
                    close_p = parse_number(row[6])
                    if td is None or None in (open_p, high_p, low_p, close_p):
                        continue
                    records.append(
                        {
                            "trade_date": td,
                            "open": open_p,
                            "high": high_p,
                            "low": low_p,
                            "close": close_p,
                            "volume_lots": lots,
                            "turnover_value": (
                                turnover_thousand * 1000.0
                                if turnover_thousand is not None
                                else None
                            ),
                        }
                    )
            except Exception as exc:
                logger.debug("TPEx fallback failed for %s (%s): %s", stock_id, m_date, exc)
            time.sleep(0.25)

    return records


def sync_target_stocks_klines(
    db: Session,
    stock_market_map: Optional[dict[str, str]] = None,
    *,
    stock_name_map: Optional[dict[str, str]] = None,
    period: str = "3mo",
    include_db_targets: bool = True,
) -> dict[str, Any]:
    """Batch-download 3-month unadjusted OHLCV via yfinance and compute MA20/BB indicators.

    Args:
        db: SQLAlchemy session.
        stock_market_map: Mapping of ``stock_id -> market`` ('TWSE' or 'TPEx').
        stock_name_map: Optional mapping of ``stock_id -> stock_name``.
        period: yfinance download period (default '3mo' -> ~60 trading days).
        include_db_targets: If True, merge active/upcoming dispositions and recent attention stocks from DB.

    Returns:
        Summary dictionary with counts and elapsed time.
    """
    t0 = time.monotonic()

    target_markets: dict[str, str] = {}
    inferred_names: dict[str, str] = dict(stock_name_map or {})

    if include_db_targets:
        db_markets, db_names = collect_core_monitor_stocks(db)
        target_markets.update(db_markets)
        for sid, sname in db_names.items():
            inferred_names.setdefault(sid, sname)

    if stock_market_map:
        for sid, mkt in stock_market_map.items():
            target_markets[sid.strip()] = _normalize_market(mkt)

    if not target_markets:
        return {
            "target_count": 0,
            "yfinance_ok": 0,
            "fallback_ok": 0,
            "missing_stocks": [],
            "quotes_saved": 0,
            "indicators_updated": 0,
            "elapsed_sec": 0.0,
        }

    stock_ids = sorted(target_markets.keys())
    resolved_names = _resolve_stock_names(db, stock_ids, inferred_names)
    yf_ticker_map = {sid: _to_yf_ticker(sid, target_markets[sid]) for sid in stock_ids}

    # Release any implicit read transaction before making external HTTP requests
    db.rollback()

    all_records_by_stock: dict[str, list[dict[str, Any]]] = {sid: [] for sid in stock_ids}
    chunk_size = 80
    for i in range(0, len(stock_ids), chunk_size):
        chunk_sids = stock_ids[i : i + chunk_size]
        chunk_tickers = [yf_ticker_map[sid] for sid in chunk_sids]
        try:
            df = yf.download(
                tickers=chunk_tickers,
                period=period,
                auto_adjust=False,
                group_by="ticker",
                threads=True,
                progress=False,
            )
            single_mode = len(chunk_tickers) == 1
            for sid in chunk_sids:
                recs = _extract_yf_ticker_records(df, yf_ticker_map[sid], single_mode)
                if recs:
                    all_records_by_stock[sid] = recs
        except Exception as exc:
            logger.warning("yfinance batch download failed for chunk %d: %s", i, exc)

    yfinance_ok = 0
    fallback_ok = 0
    missing_stocks: list[str] = []
    all_quote_rows: list[dict[str, Any]] = []

    for sid in stock_ids:
        recs = all_records_by_stock[sid]
        if len(recs) >= 20:
            yfinance_ok += 1
        else:
            fb_recs = _fetch_single_stock_monthly_fallback(sid, target_markets[sid], months=3)
            if fb_recs:
                merged = {r["trade_date"]: r for r in recs}
                for r in fb_recs:
                    merged[r["trade_date"]] = r
                recs = list(merged.values())
                fallback_ok += 1
            elif recs:
                yfinance_ok += 1
            else:
                missing_stocks.append(sid)
                continue

        quote_rows = _build_quote_rows_from_ohlcv(
            stock_id=sid,
            stock_name=resolved_names.get(sid, sid),
            market=target_markets[sid],
            records=recs,
        )
        all_quote_rows.extend(quote_rows)

    quotes_saved = bulk_upsert_daily_quotes(db, all_quote_rows)

    indicators_updated = 0
    for sid in stock_ids:
        if sid not in missing_stocks:
            indicators_updated += compute_indicators_for_stock(db, sid)
    db.commit()

    elapsed = round(time.monotonic() - t0, 2)
    summary = {
        "target_count": len(stock_ids),
        "yfinance_ok": yfinance_ok,
        "fallback_ok": fallback_ok,
        "missing_stocks": missing_stocks,
        "quotes_saved": quotes_saved,
        "indicators_updated": indicators_updated,
        "elapsed_sec": elapsed,
    }
    logger.info("Fast K-line sync complete: %s", summary)
    return summary


def sync_single_stock_kline(
    db: Session,
    stock_id: str,
    market: str = "TWSE",
    stock_name: Optional[str] = None,
    period: str = "3mo",
) -> int:
    """Sync 3-month K-line and indicators for a single stock; returns saved quote count."""
    summary = sync_target_stocks_klines(
        db,
        stock_market_map={stock_id: market},
        stock_name_map={stock_id: stock_name} if stock_name else None,
        period=period,
        include_db_targets=False,
    )
    return int(summary.get("quotes_saved", 0))
