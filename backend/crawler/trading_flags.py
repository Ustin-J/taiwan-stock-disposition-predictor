"""Official TWSE / TPEx / TAIFEX Trading Qualification Flags (資/券/沖/期)."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from bs4 import BeautifulSoup
import requests
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, is_tradable_stock_or_tdr, parse_int

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

DEFAULT_FLAGS: dict[str, Any] = {
    "margin_buy": False,
    "margin_sell": False,
    "day_trade": False,
    "stock_future": False,
    "future_name": None,
}

_FLAGS_LOCK = threading.Lock()
_FLAGS_CACHE: dict[str, dict[str, Any]] = {}


def get_trading_flags_count() -> int:
    """Return number of stocks cached in trading_flags."""
    with _FLAGS_LOCK:
        return len(_FLAGS_CACHE)


def _recent_weekdays(start: date, count: int = 5) -> list[date]:
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur -= timedelta(days=1)
    return days


def _fetch_twse_margin(session: requests.Session) -> dict[str, tuple[bool, bool]]:
    """Fetch TWSE margin buy/sell eligibility from MI_MARGN."""
    today = datetime.now(TAIPEI_TZ).date()
    for d in _recent_weekdays(today, 4):
        try:
            params: dict[str, Any] = {"selectType": "ALL", "response": "json"}
            if d < today:
                params["date"] = d.strftime("%Y%m%d")
            resp = session.get(
                "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN",
                params=params,
                timeout=15.0,
            )
            data = resp.json()
            tables = data.get("tables") if isinstance(data, dict) else None
            if not isinstance(tables, list) or len(tables) < 2:
                continue
            rows = tables[1].get("data", [])
            if not rows:
                continue
            out: dict[str, tuple[bool, bool]] = {}
            for row in rows:
                if len(row) < 16:
                    continue
                sid = str(row[0]).strip()
                if not is_tradable_stock_or_tdr(sid):
                    continue
                margin_quota = parse_int(row[7], default=0) or 0
                short_quota = parse_int(row[13], default=0) or 0
                note = str(row[15] or "").strip()
                can_buy = margin_quota > 0 and "停資" not in note
                can_sell = short_quota > 0 and "停券" not in note
                out[sid] = (can_buy, can_sell)
            if out:
                return out
        except Exception as exc:
            logger.warning("TWSE MI_MARGN fetch failed (%s): %s", d, exc)
    return {}


def _fetch_tpex_margin(session: requests.Session) -> dict[str, tuple[bool, bool]]:
    """Fetch TPEx margin buy/sell eligibility from OpenAPI tpex_mainboard_margin_balance."""
    try:
        resp = session.get(
            "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_margin_balance",
            timeout=15.0,
        )
        items = resp.json()
        if not isinstance(items, list):
            return {}
        out: dict[str, tuple[bool, bool]] = {}
        for item in items:
            sid = str(item.get("SecuritiesCompanyCode") or "").strip()
            if not is_tradable_stock_or_tdr(sid):
                continue
            margin_quota = parse_int(item.get("MarginPurchaseQuota"), default=0) or 0
            short_quota = parse_int(item.get("ShortSaleQuota"), default=0) or 0
            note = str(item.get("Note") or "").strip()
            can_buy = margin_quota > 0 and "停資" not in note
            can_sell = short_quota > 0 and "停券" not in note
            out[sid] = (can_buy, can_sell)
        return out
    except Exception as exc:
        logger.warning("TPEx margin fetch failed: %s", exc)
        return {}


def _fetch_twse_day_trade(session: requests.Session) -> set[str]:
    """Fetch TWSE day-trade eligible stocks (latest OpenAPI + 14d-ago snapshot for disposed stocks)."""
    eligible: set[str] = set()
    try:
        resp = session.get(
            "https://openapi.twse.com.tw/v1/exchangeReport/TWTB4U",
            timeout=15.0,
        )
        items = resp.json()
        if isinstance(items, list):
            for item in items:
                sid = str(item.get("Code") or "").strip()
                if not is_tradable_stock_or_tdr(sid):
                    continue
                susp = str(item.get("Suspension") or "").strip()
                if not susp or "暫停" not in susp:
                    eligible.add(sid)
    except Exception as exc:
        logger.warning("TWSE TWTB4U OpenAPI fetch failed: %s", exc)

    # Also check ~14 calendar days ago so stocks currently in 5/7-day disposition keep their base day-trade tag
    past_target = datetime.now(TAIPEI_TZ).date() - timedelta(days=14)
    for d in _recent_weekdays(past_target, 3):
        try:
            resp = session.get(
                "https://www.twse.com.tw/rwd/zh/dayTrading/TWTB4U",
                params={"date": d.strftime("%Y%m%d"), "response": "json"},
                timeout=15.0,
            )
            data = resp.json()
            tables = data.get("tables") if isinstance(data, dict) else None
            if isinstance(tables, list) and len(tables) >= 2 and tables[1].get("data"):
                for row in tables[1]["data"]:
                    if len(row) < 3:
                        continue
                    sid = str(row[0]).strip()
                    if not is_tradable_stock_or_tdr(sid):
                        continue
                    susp = str(row[2] or "").strip()
                    if not susp or "暫停" not in susp:
                        eligible.add(sid)
                break
        except Exception as exc:
            logger.debug("TWSE TWTB4U historical snapshot (%s) failed: %s", d, exc)
    return eligible


def _fetch_tpex_day_trade(session: requests.Session) -> set[str]:
    """Fetch TPEx day-trade eligible stocks (latest + 14d-ago snapshot for disposed stocks)."""
    eligible: set[str] = set()
    today = datetime.now(TAIPEI_TZ).date()

    def _query_date(target_d: date) -> bool:
        try:
            resp = session.get(
                "https://www.tpex.org.tw/www/zh-tw/intraday/stat",
                params={
                    "type": "Daily",
                    "date": target_d.strftime("%Y/%m/%d"),
                    "response": "json",
                },
                timeout=15.0,
            )
            data = resp.json()
            if not isinstance(data, dict) or data.get("stat") != "ok":
                return False
            tables = data.get("tables", [])
            if len(tables) < 2 or not tables[1].get("data"):
                return False
            for row in tables[1]["data"]:
                if len(row) < 3:
                    continue
                sid = str(row[0]).strip()
                if not is_tradable_stock_or_tdr(sid):
                    continue
                susp = str(row[2] or "").strip()
                if susp != "Y" and "暫停" not in susp:
                    eligible.add(sid)
            return True
        except Exception as exc:
            logger.debug("TPEx intraday/stat (%s) failed: %s", target_d, exc)
            return False

    for d in _recent_weekdays(today, 5):
        if _query_date(d):
            break

    past_target = today - timedelta(days=14)
    for d in _recent_weekdays(past_target, 3):
        if _query_date(d):
            break

    return eligible


def _fetch_taifex_futures(session: requests.Session) -> dict[str, str]:
    """Fetch TAIFEX stock futures underlying list (https://www.taifex.com.tw/cht/2/stockLists)."""
    try:
        resp = session.get(
            "https://www.taifex.com.tw/cht/2/stockLists",
            timeout=15.0,
        )
        soup = BeautifulSoup(resp.text, "html.parser")
        out: dict[str, str] = {}
        for tr in soup.select("table tr"):
            tds = [td.get_text(strip=True) for td in tr.select("td")]
            if len(tds) >= 5 and "是股票期貨標的" in tds[4]:
                sid = tds[2].strip()
                if not is_tradable_stock_or_tdr(sid):
                    continue
                name = tds[3].strip()
                if sid not in out:
                    out[sid] = f"{name}期貨" if name else "股票期貨"
        return out
    except Exception as exc:
        logger.warning("TAIFEX stockLists fetch failed: %s", exc)
        return {}


def refresh_trading_flags() -> dict[str, Any]:
    """Fetch all official eligibility lists and atomically update the in-memory cache."""
    session = requests.Session()
    session.verify = False
    session.headers.update(DEFAULT_HEADERS)

    twse_margin = _fetch_twse_margin(session)
    tpex_margin = _fetch_tpex_margin(session)
    twse_dt = _fetch_twse_day_trade(session)
    tpex_dt = _fetch_tpex_day_trade(session)
    futures = _fetch_taifex_futures(session)

    with _FLAGS_LOCK:
        merged: dict[str, dict[str, Any]] = {
            sid: dict(val) for sid, val in _FLAGS_CACHE.items()
        }

        margin_all = {**twse_margin, **tpex_margin}
        if margin_all:
            for sid, (can_buy, can_sell) in margin_all.items():
                entry = merged.setdefault(sid, dict(DEFAULT_FLAGS))
                entry["margin_buy"] = can_buy
                entry["margin_sell"] = can_sell

        dt_all = twse_dt | tpex_dt
        if dt_all:
            for sid in merged:
                if sid in dt_all:
                    merged[sid]["day_trade"] = True
            for sid in dt_all:
                entry = merged.setdefault(sid, dict(DEFAULT_FLAGS))
                entry["day_trade"] = True

        if futures:
            for sid, fut_name in futures.items():
                entry = merged.setdefault(sid, dict(DEFAULT_FLAGS))
                entry["stock_future"] = True
                entry["future_name"] = fut_name

        _FLAGS_CACHE.clear()
        _FLAGS_CACHE.update(merged)

    summary = {
        "twse_margin_count": len(twse_margin),
        "tpex_margin_count": len(tpex_margin),
        "twse_day_trade_count": len(twse_dt),
        "tpex_day_trade_count": len(tpex_dt),
        "taifex_futures_count": len(futures),
        "total_cached_stocks": len(merged),
    }
    logger.info("Trading flags cache refreshed: %s", summary)
    return summary


def get_trading_flags(stock_id: str) -> dict[str, Any]:
    """Return cached trading_flags for a stock_id (or all-false defaults)."""
    sid = (stock_id or "").strip()
    with _FLAGS_LOCK:
        cached = _FLAGS_CACHE.get(sid)
        if cached is not None:
            return dict(cached)
    return dict(DEFAULT_FLAGS)
