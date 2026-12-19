"""Service layer for individual stock intraday, K-line, chips, and attention monitor."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import logging
import os
import re
import threading
import time as pytime
from typing import Any, Optional

import requests
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.crawler.trading_flags import get_trading_flags
from backend.db.models import (
    AttentionHistory,
    DailyQuote,
    DispositionHistory,
    MarketDailyKline,
    StockDailyChips,
)
from backend.engine.tingpai import _is_clause_1_to_8, _is_tdr
from backend.services.stock_providers import get_stock_provider
from backend.services.stock_providers.public_free import (
    TAIPEI_TZ,
    YAHOO_CHART_URL,
    YAHOO_HEADERS,
    is_tw_market_open,
)

logger = logging.getLogger(__name__)

FINMIND_DATA_URL = "https://api.finmindtrade.com/api/v4/data"

_CHIPS_SYNC_LOCK = threading.Lock()
_CHIPS_SYNC_CACHE: dict[str, float] = {}
_CHIPS_SYNC_COOLDOWN_SEC = 1800.0  # 30 minutes per stock
_INTRADAY_META_LOCK = threading.Lock()
_INTRADAY_META_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_INTRADAY_META_TTL_SEC = 60.0

CLAUSE_TITLES: list[tuple[int, str]] = [
    (1, "第一款：6日累積漲跌"),
    (2, "第二款：30/60/90日漲跌異常"),
    (3, "第三款：成交量放大"),
    (4, "第四款：漲跌＋週轉率"),
    (5, "第五款：券商買賣集中度"),
    (6, "第六款：本益比／股價淨值比異常"),
    (7, "第七款：資券異常"),
    (8, "第八款：溢價率過高"),
    (13, "第十三款：當日沖銷佔比過高（加關天數條件）"),
]

_CN_CLAUSE_NUM = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "十三": 13,
}


def _clean_reason_text(text: Optional[str]) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<br\s*/?>", "；", str(text), flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = re.sub(r"[；;\s]{2,}", "；", cleaned).strip("； \t\r\n")
    return cleaned


def _extract_all_clause_codes(row: AttentionHistory) -> list[int]:
    """Extract all matching clause numbers (1..8, 13) from an AttentionHistory record."""
    found: list[int] = []
    if row.clause_code is not None:
        code_int = int(row.clause_code)
        if 1 <= code_int <= 8 or code_int == 13:
            found.append(code_int)
    text = f"{row.clause or ''} {row.reason or ''}"
    for m in re.findall(r"第(十三|[一二三四五六七八]|13|[1-8])款", text):
        num = _CN_CLAUSE_NUM.get(m) or (int(m) if m.isdigit() else None)
        if num is not None and (1 <= num <= 8 or num == 13) and num not in found:
            found.append(num)
    if (
        (row.clause_code == 13 or "第十三款" in text or "當日沖銷" in text or "當沖" in text or "沖銷標準" in text)
        and 13 not in found
    ):
        found.append(13)
    return found


def _resolve_stock_meta(db: Session, stock_id: str) -> dict[str, Any]:
    """Resolve stock_name and market from local DB tables."""
    sid = stock_id.strip()
    q_row = db.execute(
        select(DailyQuote.stock_name, DailyQuote.market)
        .where(DailyQuote.stock_id == sid)
        .order_by(desc(DailyQuote.trade_date))
        .limit(1)
    ).first()
    if q_row:
        return {"stock_name": q_row[0], "market": q_row[1]}

    d_row = db.execute(
        select(DispositionHistory.stock_name, DispositionHistory.market)
        .where(DispositionHistory.stock_id == sid)
        .order_by(desc(DispositionHistory.start_date))
        .limit(1)
    ).first()
    if d_row:
        return {"stock_name": d_row[0], "market": d_row[1]}

    a_row = db.execute(
        select(AttentionHistory.stock_name, AttentionHistory.market)
        .where(AttentionHistory.stock_id == sid)
        .order_by(desc(AttentionHistory.announce_date))
        .limit(1)
    ).first()
    if a_row:
        return {"stock_name": a_row[0], "market": a_row[1]}

    return {"stock_name": sid, "market": None}


def _extract_clause_code(row: AttentionHistory) -> Optional[int]:
    if row.clause_code is not None and 1 <= row.clause_code <= 8:
        return int(row.clause_code)
    text = f"{row.clause or ''} {row.reason or ''}"
    m = re.search(r"第([一二三四五六七八]|[1-8])款", text)
    if not m:
        return None
    tok = m.group(1)
    if tok.isdigit():
        return int(tok)
    return _CN_CLAUSE_NUM.get(tok)


def _estimate_inner_outer_pct(
    points: list[dict[str, Any]], prev_close: Optional[float]
) -> tuple[Optional[float], Optional[float]]:
    """Estimate inner/outer ratio from 1m price moves; return (None, None) if unavailable."""
    if not points:
        return None, None
    inner_vol = 0
    outer_vol = 0
    prev_p = prev_close
    for pt in points:
        price = pt.get("price")
        vol = int(pt.get("volume_lots") or 0)
        if price is None or vol <= 0:
            if price is not None:
                prev_p = float(price)
            continue
        p = float(price)
        if prev_p is not None:
            if p > prev_p:
                outer_vol += vol
            elif p < prev_p:
                inner_vol += vol
        prev_p = p

    total = inner_vol + outer_vol
    if total <= 0:
        return None, None
    inner_pct = round((inner_vol / total) * 100.0, 1)
    outer_pct = round(100.0 - inner_pct, 1)
    return inner_pct, outer_pct


def _compute_disposition_status(
    db: Session, stock_id: str, today_tw: date
) -> dict[str, Any]:
    """Determine active / upcoming / tingpai / none disposition status."""
    active = db.scalar(
        select(DispositionHistory)
        .where(
            DispositionHistory.stock_id == stock_id,
            DispositionHistory.start_date <= today_tw,
            DispositionHistory.end_date >= today_tw,
        )
        .order_by(desc(DispositionHistory.start_date))
        .limit(1)
    )
    if active is not None:
        return {
            "status": "active",
            "badge_color": "red",
            "summary_text": (
                f"處置中（{active.matching_interval_min}分盤，"
                f"{active.start_date.isoformat()}~{active.end_date.isoformat()}）"
            ),
            "start_date": active.start_date.isoformat(),
            "end_date": active.end_date.isoformat(),
            "matching_interval_min": active.matching_interval_min,
            "offense_type": active.offense_type,
        }

    upcoming = db.scalar(
        select(DispositionHistory)
        .where(
            DispositionHistory.stock_id == stock_id,
            DispositionHistory.start_date > today_tw,
        )
        .order_by(DispositionHistory.start_date.asc())
        .limit(1)
    )
    if upcoming is not None:
        return {
            "status": "upcoming",
            "badge_color": "amber",
            "summary_text": (
                f"即將處置（{upcoming.start_date.isoformat()}起 {upcoming.matching_interval_min}分盤）"
            ),
            "start_date": upcoming.start_date.isoformat(),
            "end_date": upcoming.end_date.isoformat(),
            "matching_interval_min": upcoming.matching_interval_min,
            "offense_type": upcoming.offense_type,
        }

    # Check if stock has recent attention records (tingpai warning)
    monitor = get_stock_attention_monitor_payload(db, stock_id)
    w10 = monitor["within_10d"]["current"]
    w30 = monitor["within_30d"]["current"]
    c1 = monitor["clause1_streak"]["current"]
    consec = monitor["consecutive_days"]["current"]
    if w10 >= 1 or c1 >= 1 or consec >= 1 or w30 >= 6:
        return {
            "status": "tingpai",
            "badge_color": "orange",
            "summary_text": f"注意警戒（10日{w10}/6次・連{consec}日）",
            "start_date": None,
            "end_date": None,
            "matching_interval_min": None,
            "offense_type": None,
        }

    return {
        "status": "none",
        "badge_color": "slate",
        "summary_text": "正常交易",
        "start_date": None,
        "end_date": None,
        "matching_interval_min": None,
        "offense_type": None,
    }


def get_stock_intraday_payload(db: Session, stock_id: str) -> dict[str, Any]:
    """Build full intraday quote, 5-level orderbook, flags, and disposition status (with 60s DB meta cache)."""
    sid = stock_id.strip()
    now_m = pytime.monotonic()
    with _INTRADAY_META_LOCK:
        cached_meta = _INTRADAY_META_CACHE.get(sid)

    if cached_meta and (now_m - cached_meta[0]) < _INTRADAY_META_TTL_SEC:
        m_info = cached_meta[1]
        meta = m_info["meta"]
        prev_close_db = m_info["prev_close_db"]
        prev_volume = m_info["prev_volume"]
        disp_status = m_info["disp_status"]
    else:
        meta = _resolve_stock_meta(db, sid)
        today_tw_q = datetime.now(TAIPEI_TZ).date()
        prev_q = db.scalar(
            select(DailyQuote)
            .where(DailyQuote.stock_id == sid, DailyQuote.trade_date < today_tw_q)
            .order_by(desc(DailyQuote.trade_date))
            .limit(1)
        )
        if prev_q is None:
            prev_q = db.scalar(
                select(DailyQuote)
                .where(DailyQuote.stock_id == sid)
                .order_by(desc(DailyQuote.trade_date))
                .limit(1)
            )
        prev_close_db = float(prev_q.close) if prev_q is not None and prev_q.close is not None else None
        prev_volume = int(prev_q.volume_lots) if prev_q is not None and prev_q.volume_lots is not None else None
        disp_status = _compute_disposition_status(db, sid, today_tw_q)
        with _INTRADAY_META_LOCK:
            _INTRADAY_META_CACHE[sid] = (
                now_m,
                {
                    "meta": meta,
                    "prev_close_db": prev_close_db,
                    "prev_volume": prev_volume,
                    "disp_status": disp_status,
                },
            )

    provider = get_stock_provider()
    quote = provider.get_stock_intraday(sid, market_hint=meta["market"])

    stock_name = meta["stock_name"] if meta["stock_name"] != sid else (quote.get("name") or sid)
    market = meta["market"] or quote.get("market") or "TWSE"
    today_tw = datetime.now(TAIPEI_TZ).date()

    price = quote.get("price")
    prev_close = quote.get("prev_close")
    high_p = quote.get("high")
    low_p = quote.get("low")

    data_date_str = quote.get("data_date") or today_tw.isoformat()
    if prev_close is None:
        prev_close = prev_close_db

    change: Optional[float] = None
    change_pct: Optional[float] = None
    if price is not None and prev_close is not None and prev_close > 0:
        change = round(float(price) - float(prev_close), 2)
        change_pct = round((change / float(prev_close)) * 100.0, 2)

    high_low_diff: Optional[float] = None
    amplitude_pct: Optional[float] = None
    if high_p is not None and low_p is not None:
        high_low_diff = round(float(high_p) - float(low_p), 2)
        if prev_close is not None and prev_close > 0:
            amplitude_pct = round((high_low_diff / float(prev_close)) * 100.0, 2)

    points = quote.get("points") or []
    # Only Yuanta real-tick provider has true inner/outer tick ratios; public provider shows bid/ask 5-level ratio instead
    if quote.get("inner_pct") is not None and quote.get("outer_pct") is not None:
        inner_pct = quote["inner_pct"]
        outer_pct = quote["outer_pct"]
    elif (quote.get("provider") or provider.provider_name) == "yuanta":
        inner_pct, outer_pct = _estimate_inner_outer_pct(points, prev_close)
    else:
        inner_pct, outer_pct = None, None

    if prev_close is not None and prev_close > 0 and (quote.get("limit_up") is None or quote.get("limit_down") is None):
        from backend.services.stock_providers.public_free import calc_tw_limit_prices

        calc_up, calc_dn = calc_tw_limit_prices(float(prev_close))
        if quote.get("limit_up") is None:
            quote["limit_up"] = calc_up
        if quote.get("limit_down") is None:
            quote["limit_down"] = calc_dn

    bids = quote.get("bids") or []
    asks = quote.get("asks") or []
    flags = get_trading_flags(sid)

    return {
        "stock_id": sid,
        "stock_name": stock_name,
        "market": market,
        "is_tdr": _is_tdr(sid),
        "data_date": data_date_str,
        "is_market_open": bool(quote.get("is_market_open")),
        "provider": quote.get("provider") or provider.provider_name,
        "last_updated": quote.get("last_updated") or datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
        "last_point_time": quote.get("last_point_time"),
        "is_delayed": bool(quote.get("is_delayed")),
        "price": price,
        "change": change,
        "change_pct": change_pct,
        "open": quote.get("open"),
        "high": high_p,
        "low": low_p,
        "prev_close": prev_close,
        "limit_up": quote.get("limit_up"),
        "limit_down": quote.get("limit_down"),
        "high_low_diff": high_low_diff,
        "amplitude_pct": amplitude_pct,
        "volume_lots": quote.get("volume_lots"),
        "prev_volume": prev_volume,
        "trade_volume_lots": quote.get("trade_volume_lots"),
        "inner_pct": inner_pct,
        "outer_pct": outer_pct,
        "trading_flags": flags,
        "disposition_status": disp_status,
        "points": points,
        "orderbook": {
            "bids": bids,
            "asks": asks,
            "total_bid_lots": sum(int(b.get("volume_lots") or 0) for b in bids),
            "total_ask_lots": sum(int(a.get("volume_lots") or 0) for a in asks),
        },
    }


# ----------------------------------------------------------------------
# Yahoo Finance K-line & FinMind 1-Year Chips Sync
# ----------------------------------------------------------------------
def _fetch_yahoo_kline_bars(
    stock_id: str,
    market_hint: Optional[str],
    period: str,
) -> tuple[list[dict[str, Any]], str]:
    """Fetch OHLCV bars from Yahoo Finance for day/week/month/adj_day/5m/15m/60m."""
    sid = stock_id.strip()
    is_tpex = (market_hint or "").strip().upper() in {"TPEX", "OTC", "TWO"}
    symbols = [f"{sid}.TWO", f"{sid}.TW"] if is_tpex else [f"{sid}.TW", f"{sid}.TWO"]

    period_map = {
        "day": ("1d", "5y", False),
        "adj_day": ("1d", "5y", True),
        "week": ("1wk", "5y", False),
        "month": ("1mo", "5y", False),
        "5m": ("5m", "5d", False),
        "15m": ("15m", "1mo", False),
        "60m": ("60m", "3mo", False),
    }
    interval, rng, use_adj = period_map[period]
    is_intraday = period in {"5m", "15m", "60m"}

    for sym in symbols:
        try:
            resp = requests.get(
                YAHOO_CHART_URL.format(symbol=sym),
                params={"interval": interval, "range": rng},
                headers=YAHOO_HEADERS,
                timeout=12.0,
            )
            if resp.status_code != 200:
                continue
            data = resp.json()
            result = ((data.get("chart") or {}).get("result") or [None])[0]
            if not result:
                continue
            timestamps = result.get("timestamp") or []
            indicators = result.get("indicators") or {}
            quote = (indicators.get("quote") or [{}])[0]
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            closes = quote.get("close") or []
            volumes = quote.get("volume") or []
            adj_list = ((indicators.get("adjclose") or [{}])[0]).get("adjclose") or []

            bars_by_key: dict[str, dict[str, Any]] = {}
            for idx, ts in enumerate(timestamps):
                o = opens[idx] if idx < len(opens) else None
                h = highs[idx] if idx < len(highs) else None
                l = lows[idx] if idx < len(lows) else None
                c = closes[idx] if idx < len(closes) else None
                if None in (o, h, l, c) or float(c) <= 0:
                    continue

                factor = 1.0
                if use_adj and idx < len(adj_list) and adj_list[idx] is not None and float(c) > 0:
                    factor = float(adj_list[idx]) / float(c)

                dt_tw = datetime.fromtimestamp(int(ts), tz=TAIPEI_TZ)
                key = (
                    dt_tw.strftime("%Y-%m-%d %H:%M")
                    if is_intraday
                    else dt_tw.date().isoformat()
                )
                v_raw = volumes[idx] if idx < len(volumes) else 0
                vol_lots = int(round(float(v_raw) / 1000.0)) if v_raw is not None and v_raw > 0 else 0

                bars_by_key[key] = {
                    "timestamp": int(ts) * 1000,
                    "date": key,
                    "open": round(float(o) * factor, 2),
                    "high": round(float(h) * factor, 2),
                    "low": round(float(l) * factor, 2),
                    "close": round(float(c) * factor, 2),
                    "volume_lots": vol_lots,
                }

            if bars_by_key:
                resolved_mkt = "TPEX" if sym.endswith(".TWO") else "TWSE"
                bars = [bars_by_key[k] for k in sorted(bars_by_key.keys())]
                return bars, resolved_mkt
        except Exception as exc:
            logger.debug("Yahoo kline fetch failed for %s (%s): %s", sym, period, exc)

    return [], ("TPEX" if is_tpex else "TWSE")


def _fetch_finmind_dataset(
    dataset: str, stock_id: str, start_date: str, end_date: str
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "dataset": dataset,
        "data_id": stock_id,
        "start_date": start_date,
        "end_date": end_date,
    }
    token = os.getenv("FINMIND_API_TOKEN", "").strip()
    headers = dict(YAHOO_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for attempt in range(3):
        try:
            resp = requests.get(
                FINMIND_DATA_URL,
                params=params,
                headers=headers,
                timeout=12.0,
            )
            if resp.status_code == 400 or resp.status_code == 402:
                return []
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < 2:
                    pytime.sleep(0.5 * (attempt + 1))
                    continue
                return []
            if resp.status_code != 200:
                return []
            payload = resp.json()
            if isinstance(payload, dict) and payload.get("status") == 200:
                rows = payload.get("data")
                return rows if isinstance(rows, list) else []
            return []
        except Exception as exc:
            if attempt < 2:
                pytime.sleep(0.4 * (attempt + 1))
                continue
            logger.debug("FinMind %s fetch failed for %s: %s", dataset, stock_id, exc)
    return []


def _compute_target_chip_date(
    bar_dates: list[date],
    now_tw: Optional[datetime] = None,
) -> date:
    """Determine the latest trading date for which post-close chips should be available."""
    cur = now_tw or datetime.now(TAIPEI_TZ)
    today_tw = cur.date()
    hhmm = cur.hour * 100 + cur.minute
    valid_bars = sorted(d for d in set(bar_dates) if d <= today_tw)

    if valid_bars:
        latest = valid_bars[-1]
        if latest < today_tw:
            return latest
        if hhmm >= 1730:
            return today_tw
        prior = [d for d in valid_bars if d < today_tw]
        if prior:
            return prior[-1]

    probe = today_tw if (today_tw.weekday() < 5 and hhmm >= 1730) else (today_tw - timedelta(days=1))
    while probe.weekday() >= 5:
        probe -= timedelta(days=1)
    return probe


def _sync_stock_chips_1y(
    db: Session,
    stock_id: str,
    bar_vol_map: dict[date, int],
    *,
    now_tw: Optional[datetime] = None,
    force: bool = False,
) -> None:
    """Sync individual stock chips via FinMind into stock_daily_chips (incremental when history exists)."""
    sid = stock_id.strip()
    now_m = pytime.monotonic()
    if not force:
        with _CHIPS_SYNC_LOCK:
            last_ts = _CHIPS_SYNC_CACHE.get(sid)
            if last_ts is not None and (now_m - last_ts) < _CHIPS_SYNC_COOLDOWN_SEC:
                return

    cur_now = now_tw or datetime.now(TAIPEI_TZ)
    today_tw = cur_now.date()
    hist_start_dt = today_tw - timedelta(days=365)
    target_chip_date = _compute_target_chip_date(list(bar_vol_map.keys()), now_tw=cur_now)

    recent_rows = db.execute(
        select(
            StockDailyChips.trade_date,
            StockDailyChips.foreign,
            StockDailyChips.margin_balance,
        ).where(
            StockDailyChips.stock_id == sid,
            StockDailyChips.trade_date >= hist_start_dt,
        )
    ).all()
    has_full_history = bool(
        recent_rows
        and len(recent_rows) >= 150
        and any(r[1] is not None for r in recent_rows[-10:])
        and any(r[2] is not None for r in recent_rows[-10:])
    )
    max_chip_date = max((r[0] for r in recent_rows), default=None)

    if not force and has_full_history and max_chip_date is not None and max_chip_date >= target_chip_date:
        with _CHIPS_SYNC_LOCK:
            _CHIPS_SYNC_CACHE[sid] = now_m
        return

    start_dt = (
        max_chip_date - timedelta(days=5)
        if (has_full_history and max_chip_date is not None)
        else hist_start_dt
    )
    start_str = start_dt.isoformat()
    end_str = today_tw.isoformat()

    datasets = [
        "TaiwanStockInstitutionalInvestorsBuySell",
        "TaiwanStockMarginPurchaseShortSale",
        "TaiwanStockDayTrading",
        "TaiwanStockSecuritiesLending",
    ]
    results: dict[str, list[dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="finmind") as pool:
        futs = {
            pool.submit(_fetch_finmind_dataset, ds, sid, start_str, end_str): ds
            for ds in datasets
        }
        for fut, ds in futs.items():
            try:
                results[ds] = fut.result()
            except Exception:
                results[ds] = []

    by_date: dict[date, dict[str, Any]] = {}

    def _entry(dt: date) -> dict[str, Any]:
        return by_date.setdefault(dt, {"stock_id": sid, "trade_date": dt})

    # 1. Institutional investors (shares -> lots)
    inst_acc: dict[date, dict[str, float]] = {}
    for row in results.get("TaiwanStockInstitutionalInvestorsBuySell", []):
        d_str = str(row.get("date") or "").strip()
        try:
            dt = date.fromisoformat(d_str)
        except ValueError:
            continue
        net_shares = float(row.get("buy") or 0) - float(row.get("sell") or 0)
        net_lots = net_shares / 1000.0
        name = str(row.get("name") or "").strip()
        acc = inst_acc.setdefault(
            dt, {"foreign": 0.0, "trust": 0.0, "dealer_self": 0.0, "dealer_hedge": 0.0}
        )
        if name in {"Foreign_Investor", "Foreign_Dealer_Self"}:
            acc["foreign"] += net_lots
        elif name == "Investment_Trust":
            acc["trust"] += net_lots
        elif name == "Dealer_self":
            acc["dealer_self"] += net_lots
        elif name == "Dealer_Hedging":
            acc["dealer_hedge"] += net_lots

    for dt, acc in inst_acc.items():
        e = _entry(dt)
        f_val = round(acc["foreign"], 2)
        t_val = round(acc["trust"], 2)
        ds_val = round(acc["dealer_self"], 2)
        dh_val = round(acc["dealer_hedge"], 2)
        dt_val = round(ds_val + dh_val, 2)
        e["foreign"] = f_val
        e["trust"] = t_val
        e["dealer_self"] = ds_val
        e["dealer_hedge"] = dh_val
        e["dealer_total"] = dt_val
        e["three_inst_total"] = round(f_val + t_val + dt_val, 2)

    # 2. Margin & Short Sale
    for row in results.get("TaiwanStockMarginPurchaseShortSale", []):
        d_str = str(row.get("date") or "").strip()
        try:
            dt = date.fromisoformat(d_str)
        except ValueError:
            continue
        m_bal = float(row.get("MarginPurchaseTodayBalance") or 0)
        m_prev = float(row.get("MarginPurchaseYesterdayBalance") or 0)
        s_bal = float(row.get("ShortSaleTodayBalance") or 0)
        s_prev = float(row.get("ShortSaleYesterdayBalance") or 0)
        e = _entry(dt)
        e["margin_balance"] = round(m_bal, 2)
        e["margin_change"] = round(m_bal - m_prev, 2)
        e["short_balance"] = round(s_bal, 2)
        e["short_change"] = round(s_bal - s_prev, 2)
        e["short_margin_ratio"] = round((s_bal / m_bal) * 100.0, 2) if m_bal > 0 else 0.0

    # 3. Day Trading
    for row in results.get("TaiwanStockDayTrading", []):
        d_str = str(row.get("date") or "").strip()
        try:
            dt = date.fromisoformat(d_str)
        except ValueError:
            continue
        vol_shares = float(row.get("Volume") or 0)
        dt_lots = round(vol_shares / 1000.0, 2)
        e = _entry(dt)
        e["day_trade_lots"] = dt_lots
        bar_vol = bar_vol_map.get(dt)
        if bar_vol and bar_vol > 0:
            e["day_trade_ratio"] = round(min(100.0, (dt_lots / bar_vol) * 100.0), 2)

    # 4. Securities Lending (SBL)
    for row in results.get("TaiwanStockSecuritiesLending", []):
        d_str = str(row.get("date") or "").strip()
        try:
            dt = date.fromisoformat(d_str)
        except ValueError:
            continue
        e = _entry(dt)
        vol = row.get("volume")
        bal = row.get("ShortSaleBalance") or row.get("balance")
        if vol is not None:
            e["sbl_short_sell"] = round(float(vol) / 1000.0, 2)
        if bal is not None:
            e["sbl_short_balance"] = round(float(bal) / 1000.0, 2)

    # 5. TDCC Holding Shares (weekly -> forward-fill to trading dates)
    tdcc_by_date: dict[date, dict[str, float]] = {}
    for row in results.get("TaiwanStockHoldingSharesPer", []):
        d_str = str(row.get("date") or "").strip()
        try:
            dt = date.fromisoformat(d_str)
        except ValueError:
            continue
        lvl = str(row.get("HoldingSharesLevel") or "").strip()
        pct = float(row.get("percent") or 0.0)
        acc = tdcc_by_date.setdefault(
            dt, {"major_1000_pct": 0.0, "major_400_pct": 0.0, "retail_100_pct": 0.0}
        )
        if "more than 1,000" in lvl or "1,000,001" in lvl:
            acc["major_1000_pct"] += pct
            acc["major_400_pct"] += pct
        elif any(k in lvl for k in ("400,001", "600,001", "800,001")):
            acc["major_400_pct"] += pct
        elif any(
            k in lvl
            for k in (
                "1-999",
                "1,000-5,000",
                "5,001-10,000",
                "10,001-15,000",
                "15,001-20,000",
                "20,001-30,000",
                "30,001-40,000",
                "40,001-50,000",
                "50,001-100,000",
            )
        ):
            acc["retail_100_pct"] += pct

    if tdcc_by_date:
        tdcc_dates = sorted(tdcc_by_date.keys())
        target_dates = sorted(set(bar_vol_map.keys()) | set(by_date.keys()))
        t_idx = 0
        latest_tdcc: Optional[dict[str, float]] = None
        for d in target_dates:
            if d < start_dt:
                continue
            while t_idx < len(tdcc_dates) and tdcc_dates[t_idx] <= d:
                latest_tdcc = tdcc_by_date[tdcc_dates[t_idx]]
                t_idx += 1
            if latest_tdcc is not None:
                e = _entry(d)
                e["major_1000_pct"] = round(latest_tdcc["major_1000_pct"], 2)
                e["major_400_pct"] = round(latest_tdcc["major_400_pct"], 2)
                e["retail_100_pct"] = round(latest_tdcc["retail_100_pct"], 2)

    if by_date:
        existing_rows = {
            r.trade_date: r
            for r in db.scalars(
                select(StockDailyChips).where(
                    StockDailyChips.stock_id == sid,
                    StockDailyChips.trade_date.in_(list(by_date.keys())),
                )
            ).all()
        }
        for dt, vals in by_date.items():
            row = existing_rows.get(dt)
            if row is None:
                db.add(StockDailyChips(**vals))
            else:
                for k, v in vals.items():
                    if k not in {"stock_id", "trade_date"} and v is not None:
                        setattr(row, k, v)
        db.commit()

    with _CHIPS_SYNC_LOCK:
        _CHIPS_SYNC_CACHE[sid] = pytime.monotonic()


def get_stock_kline_payload(
    db: Session,
    stock_id: str,
    period: str = "day",
    limit: int = 800,
    force: bool = False,
) -> dict[str, Any]:
    """Return K-line bars, chips (for day/adj_day), attention markers, and disposition periods."""
    sid = stock_id.strip()
    meta = _resolve_stock_meta(db, sid)
    bars, resolved_mkt = _fetch_yahoo_kline_bars(sid, meta["market"], period)
    if not bars and period == "day":
        db_quotes = db.scalars(
            select(DailyQuote)
            .where(DailyQuote.stock_id == sid)
            .order_by(DailyQuote.trade_date.asc())
        ).all()
        bars = [
            {
                "timestamp": int(
                    datetime(q.trade_date.year, q.trade_date.month, q.trade_date.day, 9, 0, tzinfo=TAIPEI_TZ).timestamp()
                ) * 1000,
                "date": q.trade_date.isoformat(),
                "open": round(float(q.open), 2),
                "high": round(float(q.high), 2),
                "low": round(float(q.low), 2),
                "close": round(float(q.close), 2),
                "volume_lots": int(q.volume_lots or 0),
            }
            for q in db_quotes
            if q.close is not None and float(q.close) > 0
        ]
    market = meta["market"] or resolved_mkt
    stock_name = meta["stock_name"]

    today_tw = datetime.now(TAIPEI_TZ).date()
    today_str = today_tw.isoformat()

    # Filter out Yahoo Taiwan-holiday zero-volume flat K-bars (e.g., 2026-10-23)
    if period in {"day", "adj_day"} and bars:
        mkt_dates = {
            d.isoformat()
            for d in db.scalars(select(MarketDailyKline.trade_date)).all()
        }
        mkt_min = min(mkt_dates) if mkt_dates else None
        mkt_max = max(mkt_dates) if mkt_dates else None
        cleaned_bars: list[dict[str, Any]] = []
        for b in bars:
            d_str = b["date"]
            is_zero_flat = (
                d_str < today_str
                and int(b.get("volume_lots") or 0) == 0
                and b["open"] == b["high"] == b["low"] == b["close"]
            )
            if is_zero_flat:
                # Drop if outside known TWSE trading calendar or not in MarketDailyKline
                if not mkt_dates or d_str < (mkt_min or "") or d_str > (mkt_max or "") or d_str not in mkt_dates:
                    continue
            cleaned_bars.append(b)
        bars = cleaned_bars

    # Merge today's live MIS bar for daily/adj_day if today is a trading day
    if period in {"day", "adj_day"} and today_tw.weekday() < 5:
        try:
            snap = get_stock_provider().get_stock_intraday(sid, market_hint=market)
            if stock_name == sid and snap.get("name"):
                stock_name = snap["name"]
            snap_date = snap.get("data_date")
            if (
                snap_date == today_tw.isoformat()
                and snap.get("open") is not None
                and snap.get("high") is not None
                and snap.get("low") is not None
                and snap.get("price") is not None
            ):
                today_ts = int(datetime(today_tw.year, today_tw.month, today_tw.day, 9, 0, tzinfo=TAIPEI_TZ).timestamp()) * 1000
                live_bar = {
                    "timestamp": today_ts,
                    "date": snap_date,
                    "open": float(snap["open"]),
                    "high": float(snap["high"]),
                    "low": float(snap["low"]),
                    "close": float(snap["price"]),
                    "volume_lots": int(snap.get("volume_lots") or 0),
                }
                if not bars or bars[-1]["date"] < snap_date:
                    bars.append(live_bar)
                elif bars[-1]["date"] == snap_date and is_tw_market_open():
                    bars[-1] = live_bar
        except Exception as exc:
            logger.debug("Live MIS bar merge skipped for %s: %s", sid, exc)

    if len(bars) > limit:
        bars = bars[-limit:]

    chips_by_date: dict[str, StockDailyChips] = {}
    if period in {"day", "adj_day"} and bars:
        bar_vol_map: dict[date, int] = {}
        for b in bars:
            try:
                bar_vol_map[date.fromisoformat(b["date"])] = int(b["volume_lots"])
            except ValueError:
                pass
        try:
            _sync_stock_chips_1y(db, sid, bar_vol_map, force=force)
        except Exception as exc:
            logger.warning("Stock chips sync failed for %s: %s", sid, exc)

        chips_rows = db.scalars(
            select(StockDailyChips)
            .where(StockDailyChips.stock_id == sid)
            .order_by(StockDailyChips.trade_date.asc())
        ).all()
        chips_by_date = {r.trade_date.isoformat(): r for r in chips_rows}

    # Build items with cumulative sums and forward-fill gaps within synced chip range
    cum_foreign = 0.0
    cum_trust = 0.0
    cum_dealer_total = 0.0
    cum_dealer_self = 0.0
    cum_dealer_hedge = 0.0
    cum_three = 0.0

    has_inst = False
    has_margin = False
    has_day_trade = False
    has_tdcc = False
    has_sbl = False

    max_inst_date = max(
        (d for d, r in chips_by_date.items() if r.foreign is not None or r.trust is not None or r.three_inst_total is not None),
        default="",
    )
    max_margin_date = max(
        (d for d, r in chips_by_date.items() if r.margin_balance is not None),
        default="",
    )
    max_sbl_date = max(
        (d for d, r in chips_by_date.items() if r.sbl_short_sell is not None or r.sbl_short_balance is not None),
        default="",
    )
    max_dt_date = max(
        (d for d, r in chips_by_date.items() if r.day_trade_lots is not None or r.day_trade_ratio is not None),
        default="",
    )
    max_tdcc_date = max(
        (d for d, r in chips_by_date.items() if r.major_1000_pct is not None or r.major_400_pct is not None),
        default="",
    )

    last_margin_bal: Optional[float] = None
    last_short_bal: Optional[float] = None
    last_sm_ratio: Optional[float] = None
    last_sbl_bal: Optional[float] = None
    last_m1000: Optional[float] = None
    last_m400: Optional[float] = None
    last_r100: Optional[float] = None

    items: list[dict[str, Any]] = []
    for b in bars:
        d_str = b["date"]
        c = chips_by_date.get(d_str)
        item: dict[str, Any] = dict(b)

        # Institutional investors (0-fill & carry forward cumulative within synced range)
        if c is not None and c.foreign is not None:
            cum_foreign = round(cum_foreign + c.foreign, 2)
            item["foreign"] = c.foreign
            item["foreign_cum"] = cum_foreign
            has_inst = True
        elif has_inst and d_str <= max_inst_date:
            item["foreign"] = 0.0
            item["foreign_cum"] = cum_foreign

        if c is not None and c.trust is not None:
            cum_trust = round(cum_trust + c.trust, 2)
            item["trust"] = c.trust
            item["trust_cum"] = cum_trust
            has_inst = True
        elif has_inst and d_str <= max_inst_date:
            item["trust"] = 0.0
            item["trust_cum"] = cum_trust

        if c is not None and c.dealer_total is not None:
            cum_dealer_total = round(cum_dealer_total + c.dealer_total, 2)
            item["dealer_total"] = c.dealer_total
            item["dealer_total_cum"] = cum_dealer_total
            has_inst = True
        elif has_inst and d_str <= max_inst_date:
            item["dealer_total"] = 0.0
            item["dealer_total_cum"] = cum_dealer_total

        if c is not None and c.dealer_self is not None:
            cum_dealer_self = round(cum_dealer_self + c.dealer_self, 2)
            item["dealer_self"] = c.dealer_self
            item["dealer_self_cum"] = cum_dealer_self
        elif has_inst and d_str <= max_inst_date:
            item["dealer_self"] = 0.0
            item["dealer_self_cum"] = cum_dealer_self

        if c is not None and c.dealer_hedge is not None:
            cum_dealer_hedge = round(cum_dealer_hedge + c.dealer_hedge, 2)
            item["dealer_hedge"] = c.dealer_hedge
            item["dealer_hedge_cum"] = cum_dealer_hedge
        elif has_inst and d_str <= max_inst_date:
            item["dealer_hedge"] = 0.0
            item["dealer_hedge_cum"] = cum_dealer_hedge

        if c is not None and c.three_inst_total is not None:
            cum_three = round(cum_three + c.three_inst_total, 2)
            item["three_inst_total"] = c.three_inst_total
            item["three_inst_cum"] = cum_three
            has_inst = True
        elif has_inst and d_str <= max_inst_date:
            item["three_inst_total"] = 0.0
            item["three_inst_cum"] = cum_three

        # Margin & Short Sale (forward-fill balances within synced range)
        if c is not None and c.margin_balance is not None:
            has_margin = True
            last_margin_bal = c.margin_balance
            last_short_bal = c.short_balance
            last_sm_ratio = c.short_margin_ratio
            item["margin_balance"] = c.margin_balance
            item["margin_change"] = c.margin_change
            item["short_balance"] = c.short_balance
            item["short_change"] = c.short_change
            item["short_margin_ratio"] = c.short_margin_ratio
        elif has_margin and d_str <= max_margin_date:
            item["margin_balance"] = last_margin_bal
            item["margin_change"] = 0.0
            item["short_balance"] = last_short_bal
            item["short_change"] = 0.0
            item["short_margin_ratio"] = last_sm_ratio

        # SBL Short Sell (forward-fill balance within synced range)
        if c is not None and (c.sbl_short_sell is not None or c.sbl_short_balance is not None):
            has_sbl = True
            if c.sbl_short_balance is not None:
                last_sbl_bal = c.sbl_short_balance
            item["sbl_short_sell"] = c.sbl_short_sell if c.sbl_short_sell is not None else 0.0
            item["sbl_short_balance"] = c.sbl_short_balance if c.sbl_short_balance is not None else last_sbl_bal
        elif has_sbl and d_str <= max_sbl_date:
            item["sbl_short_sell"] = 0.0
            item["sbl_short_balance"] = last_sbl_bal

        # Day Trading
        if c is not None and (c.day_trade_lots is not None or c.day_trade_ratio is not None):
            has_day_trade = True
            item["day_trade_lots"] = c.day_trade_lots
            item["day_trade_ratio"] = c.day_trade_ratio
        elif has_day_trade and d_str <= max_dt_date:
            item["day_trade_lots"] = 0.0
            item["day_trade_ratio"] = 0.0

        # TDCC Holding Shares (forward-fill within synced range)
        if c is not None and (c.major_1000_pct is not None or c.major_400_pct is not None):
            has_tdcc = True
            last_m1000 = c.major_1000_pct
            last_m400 = c.major_400_pct
            last_r100 = c.retail_100_pct
            item["major_1000_pct"] = c.major_1000_pct
            item["major_400_pct"] = c.major_400_pct
            item["retail_100_pct"] = c.retail_100_pct
        elif has_tdcc and d_str <= max_tdcc_date:
            item["major_1000_pct"] = last_m1000
            item["major_400_pct"] = last_m400
            item["retail_100_pct"] = last_r100

        items.append(item)

    available_indicators = ["VOL_MA50", "KD", "MACD", "RSI"]
    if has_inst:
        available_indicators.append("INSTITUTIONAL")
    if has_margin:
        available_indicators.append("MARGIN")
    if has_day_trade:
        available_indicators.append("DAY_TRADE")
    if has_tdcc:
        available_indicators.append("TDCC")
    if has_sbl:
        available_indicators.append("SBL")

    att_rows = db.scalars(
        select(AttentionHistory)
        .where(AttentionHistory.stock_id == sid)
        .order_by(AttentionHistory.announce_date.asc())
    ).all()
    attention_markers = [
        {
            "date": r.announce_date.isoformat(),
            "clause": r.clause,
            "clause_code": _extract_clause_code(r),
            "reason": _clean_reason_text(r.reason),
            "is_red": True,
        }
        for r in att_rows
    ]

    disp_rows = db.scalars(
        select(DispositionHistory)
        .where(DispositionHistory.stock_id == sid)
        .order_by(DispositionHistory.start_date.asc())
    ).all()
    disposition_periods = [
        {
            "start_date": d.start_date.isoformat(),
            "end_date": d.end_date.isoformat(),
            "total_days": d.total_days,
            "matching_interval_min": d.matching_interval_min,
            "offense_type": d.offense_type,
            "reason": _clean_reason_text(d.reason),
            "is_active": bool(d.start_date <= today_tw <= d.end_date),
        }
        for d in disp_rows
    ]

    data_date = items[-1]["date"][:10] if items else today_tw.isoformat()

    return {
        "stock_id": sid,
        "stock_name": stock_name,
        "market": market,
        "period": period,
        "data_date": data_date,
        "total": len(items),
        "available_indicators": available_indicators,
        "items": items,
        "attention_markers": attention_markers,
        "disposition_periods": disposition_periods,
    }


# ----------------------------------------------------------------------
# Attention Monitor (Exact Tingpai Business-Day Calendar Logic)
# ----------------------------------------------------------------------
def get_stock_attention_monitor_payload(db: Session, stock_id: str) -> dict[str, Any]:
    """Compute exact 10d/30d/consecutive/clause1 progress & Clause 1-8 status."""
    sid = stock_id.strip()
    meta = _resolve_stock_meta(db, sid)
    today_tw = datetime.now(TAIPEI_TZ).date()

    # Exact same business-day calendar logic as backend/engine/tingpai.py
    trading_dates = list(
        db.scalars(
            select(DailyQuote.trade_date).distinct().order_by(DailyQuote.trade_date.asc())
        ).all()
    )
    latest_quote_date = trading_dates[-1] if trading_dates else None
    latest_att_date = db.scalar(
        select(AttentionHistory.announce_date)
        .order_by(desc(AttentionHistory.announce_date))
        .limit(1)
    )
    data_date = latest_att_date or latest_quote_date or today_tw

    cal_dates = [d for d in trading_dates if d <= data_date]
    if not cal_dates or cal_dates[-1] < data_date:
        cal_dates.append(data_date)

    win_10d_dates = set(cal_dates[-10:])
    if len(cal_dates) >= 29:
        win_29d_dates: Optional[set[date]] = set(cal_dates[-29:])
        win_30d_dates: Optional[set[date]] = set(cal_dates[-30:]) if len(cal_dates) >= 30 else None
        cutoff_30d = min(win_30d_dates or win_29d_dates)
    else:
        win_30d_dates = None
        cutoff_30d = data_date - timedelta(days=43)

    latest_disp_start = db.scalar(
        select(DispositionHistory.start_date)
        .where(
            DispositionHistory.stock_id == sid,
            DispositionHistory.start_date <= today_tw,
        )
        .order_by(desc(DispositionHistory.start_date))
        .limit(1)
    )

    att_rows = list(
        db.scalars(
            select(AttentionHistory)
            .where(
                AttentionHistory.stock_id == sid,
                AttentionHistory.announce_date >= cutoff_30d,
            )
            .order_by(desc(AttentionHistory.announce_date), desc(AttentionHistory.id))
        ).all()
    )

    all_date_map: dict[date, AttentionHistory] = {}
    streak_date_map: dict[date, AttentionHistory] = {}
    clause_latest: dict[int, AttentionHistory] = {}

    is_active_disp = (
        db.scalar(
            select(DispositionHistory.id)
            .where(
                DispositionHistory.stock_id == sid,
                DispositionHistory.start_date <= today_tw,
                DispositionHistory.end_date >= today_tw,
            )
            .limit(1)
        )
        is not None
    )

    for row in att_rows:
        matched_codes = _extract_all_clause_codes(row)
        if not (_is_clause_1_to_8(row) or matched_codes):
            continue
        # 10日內、30日內與八款條款永遠保留近30個營業日真實紀錄（不可因正在處置中就清空歸零）
        if row.announce_date not in all_date_map:
            all_date_map[row.announce_date] = row
        for c_code in matched_codes:
            if c_code not in clause_latest:
                clause_latest[c_code] = row
        # 連續天數進度：未處置時只計最新一次處置起算；處置中則依實際未中斷日計算
        if is_active_disp or latest_disp_start is None or row.announce_date >= latest_disp_start:
            if row.announce_date not in streak_date_map:
                streak_date_map[row.announce_date] = row

    distinct_10d = sum(1 for d in all_date_map if d in win_10d_dates)
    distinct_30d = (
        sum(1 for d in all_date_map if d in win_30d_dates)
        if win_30d_dates is not None
        else len(all_date_map)
    )

    streak = 0
    clause1_streak = 0
    start_idx = len(cal_dates) - 1
    if cal_dates[start_idx] not in streak_date_map:
        if start_idx >= 1 and cal_dates[start_idx - 1] in streak_date_map:
            start_idx -= 1
        else:
            start_idx = -1

    if start_idx >= 0:
        for idx in range(start_idx, -1, -1):
            d = cal_dates[idx]
            if d in streak_date_map:
                streak += 1
            else:
                break
        for idx in range(start_idx, -1, -1):
            d = cal_dates[idx]
            rec = streak_date_map.get(d)
            if rec is not None and (rec.clause_code == 1 or "第一款" in (rec.reason or "")):
                clause1_streak += 1
            else:
                break

    clauses_out: list[dict[str, Any]] = []
    for code, title in CLAUSE_TITLES:
        rec = clause_latest.get(code)
        if rec is None:
            clauses_out.append(
                {
                    "clause_code": code,
                    "title": title,
                    "status": "safe",
                    "status_label": "安全",
                    "detail_text": "近30個交易日未觸發",
                    "last_triggered_date": None,
                }
            )
        elif rec.announce_date in win_10d_dates:
            clauses_out.append(
                {
                    "clause_code": code,
                    "title": title,
                    "status": "triggered",
                    "status_label": "已觸發",
                    "detail_text": _clean_reason_text(rec.reason) or "達公布注意交易資訊標準",
                    "last_triggered_date": rec.announce_date.isoformat(),
                }
            )
        else:
            clauses_out.append(
                {
                    "clause_code": code,
                    "title": title,
                    "status": "warning",
                    "status_label": "近30日曾觸發",
                    "detail_text": _clean_reason_text(rec.reason) or "達公布注意交易資訊標準",
                    "last_triggered_date": rec.announce_date.isoformat(),
                }
            )

    return {
        "stock_id": sid,
        "stock_name": meta["stock_name"],
        "market": meta["market"] or "TWSE",
        "is_tdr": _is_tdr(sid),
        "data_date": data_date.isoformat(),
        "within_10d": {"current": distinct_10d, "target": 6},
        "within_30d": {"current": distinct_30d, "target": 12},
        "consecutive_days": {"current": streak, "target": 5},
        "clause1_streak": {"current": clause1_streak, "target": 3},
        "clauses": clauses_out,
    }


def push_stock_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Push realtime tick or orderbook into active stock provider."""
    provider = get_stock_provider()
    kind = str(payload.get("kind") or "tick").strip().lower()
    if kind == "orderbook":
        return provider.push_orderbook(payload)
    return provider.push_tick(payload)
