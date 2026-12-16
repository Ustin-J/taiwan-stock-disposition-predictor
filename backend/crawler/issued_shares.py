"""Official TWSE & TPEx Issued Common Shares Cache (for Realtime Turnover Rate)."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import requests
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, is_tradable_stock_or_tdr, parse_int

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

TWSE_COMPANY_INFO_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_COMPANY_INFO_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"

_LOCK = threading.Lock()
_ISSUED_SHARES_CACHE: dict[str, int] = {}
_YFINANCE_MISS_CACHE: set[str] = set()
_LAST_REFRESH: Optional[datetime] = None


def get_issued_shares_count() -> int:
    """Return number of stocks cached in issued_shares."""
    with _LOCK:
        return len(_ISSUED_SHARES_CACHE)


def _compute_tradable_shares(
    issued: Optional[int], paid_in: Optional[int], private_shares: Optional[int]
) -> Optional[int]:
    """Resolve tradable common shares (excluding private placement shares if applicable)."""
    base = issued if (issued is not None and issued > 0) else None
    if base is None and paid_in is not None and paid_in > 0:
        base = paid_in // 10
    if base is None or base <= 0:
        return None
    priv = private_shares or 0
    if 0 < priv < base:
        return base - priv
    return base


def _fetch_twse_issued_shares() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        resp = requests.get(
            TWSE_COMPANY_INFO_URL,
            headers=DEFAULT_HEADERS,
            verify=False,
            timeout=15.0,
        )
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            return out
        for item in items:
            sid = str(item.get("公司代號", "")).strip()
            if not is_tradable_stock_or_tdr(sid):
                continue
            issued = parse_int(item.get("已發行普通股數或TDR原股發行股數"))
            paid_in = parse_int(item.get("實收資本額"))
            priv = parse_int(item.get("私募股數"), default=0)
            shares = _compute_tradable_shares(issued, paid_in, priv)
            if shares:
                out[sid] = shares
    except Exception as exc:
        logger.warning("TWSE issued shares fetch failed: %s", exc)
    return out


def _fetch_tpex_issued_shares() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        resp = requests.get(
            TPEX_COMPANY_INFO_URL,
            headers=DEFAULT_HEADERS,
            verify=False,
            timeout=15.0,
        )
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            return out
        for item in items:
            sid = str(item.get("SecuritiesCompanyCode", "")).strip()
            if not is_tradable_stock_or_tdr(sid):
                continue
            issued = parse_int(item.get("IssueShares"))
            paid_in = parse_int(item.get("Paidin.Capital.NTDollars"))
            priv = parse_int(item.get("PrivateStock.shares"), default=0)
            shares = _compute_tradable_shares(issued, paid_in, priv)
            if shares:
                out[sid] = shares
    except Exception as exc:
        logger.warning("TPEx issued shares fetch failed: %s", exc)
    return out


def refresh_issued_shares() -> dict[str, Any]:
    """Fetch TWSE & TPEx issued shares and refresh the in-memory cache."""
    global _LAST_REFRESH
    twse_map = _fetch_twse_issued_shares()
    tpex_map = _fetch_tpex_issued_shares()

    merged = {**twse_map, **tpex_map}
    if merged:
        with _LOCK:
            _ISSUED_SHARES_CACHE.update(merged)
            _LAST_REFRESH = datetime.now(TAIPEI_TZ)

    summary = {
        "twse_count": len(twse_map),
        "tpex_count": len(tpex_map),
        "total_cached": len(_ISSUED_SHARES_CACHE),
        "refreshed_at": _LAST_REFRESH.isoformat(timespec="seconds") if _LAST_REFRESH else None,
    }
    logger.info("Issued shares cache refreshed: %s", summary)
    return summary


def _fetch_yfinance_shares(stock_id: str, market: Optional[str] = None) -> Optional[int]:
    """Fallback to yfinance sharesOutstanding for rare stocks missing from OpenAPI."""
    try:
        import yfinance as yf  # type: ignore
    except Exception:
        return None

    suffixes = [".TW", ".TWO"]
    if (market or "").upper() == "TPEX":
        suffixes = [".TWO", ".TW"]

    for suffix in suffixes:
        try:
            ticker = yf.Ticker(f"{stock_id}{suffix}")
            shares = getattr(ticker.fast_info, "shares", None)
            if not shares:
                info = ticker.info or {}
                shares = info.get("sharesOutstanding")
            if shares and int(shares) > 0:
                return int(shares)
        except Exception:
            continue
    return None


def get_issued_shares(stock_id: str, market: Optional[str] = None) -> Optional[int]:
    """Return cached tradable issued shares for a stock (yfinance fallback if absent)."""
    sid = (stock_id or "").strip()
    if not sid:
        return None
    with _LOCK:
        cached = _ISSUED_SHARES_CACHE.get(sid)
        if cached:
            return cached
        if sid in _YFINANCE_MISS_CACHE:
            return None

    shares = _fetch_yfinance_shares(sid, market)
    with _LOCK:
        if shares and shares > 0:
            _ISSUED_SHARES_CACHE[sid] = shares
            return shares
        _YFINANCE_MISS_CACHE.add(sid)
    return None


def compute_turnover_rate(
    volume_lots: int, stock_id: str, market: Optional[str] = None
) -> float:
    """Compute turnover rate (%) = round((volume_lots * 1000 / issued_shares) * 100, 2)."""
    if volume_lots <= 0:
        return 0.0
    shares = get_issued_shares(stock_id, market)
    if not shares or shares <= 0:
        return 0.0
    return round((volume_lots * 1000.0 / shares) * 100.0, 2)
