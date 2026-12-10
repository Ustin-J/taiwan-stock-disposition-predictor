"""Realtime quote fetcher using free TWSE MIS API with 15s cache & concurrent batching."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import os
import threading
import time as pytime
from datetime import datetime, time, timedelta, timezone
from typing import Any, Optional

import requests
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, parse_int, parse_number

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))
TWSE_MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
FUGLE_API_BASE = "https://api.fugle.tw/marketdata/v1.0/stock/intraday/quote"

_CACHE_TTL_SEC = 15.0
_CACHE_LOCK = threading.Lock()
_RT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def is_tw_market_open(now: Optional[datetime] = None) -> bool:
    """Return True if current Taipei time is within TWSE/TPEx regular trading hours."""
    current = (now or datetime.now(TAIPEI_TZ)).astimezone(TAIPEI_TZ)
    if current.weekday() >= 5:
        return False
    return time(9, 0) <= current.time() <= time(13, 30)


def estimate_eod_volume(volume_lots: int, now: Optional[datetime] = None) -> int:
    """Estimate end-of-day volume (張) based on elapsed minutes since 09:00."""
    current = (now or datetime.now(TAIPEI_TZ)).astimezone(TAIPEI_TZ)
    if not is_tw_market_open(current):
        return volume_lots
    market_open = current.replace(hour=9, minute=0, second=0, microsecond=0)
    elapsed_min = max((current - market_open).total_seconds() / 60.0, 5.0)
    total_min = 270.0  # 09:00 to 13:30
    ratio = min(total_min / elapsed_min, 20.0)
    return int(round(volume_lots * ratio))


def _fetch_fugle_quote(stock_id: str, api_key: str) -> Optional[dict[str, Any]]:
    """Fugle MarketData v1.0 intraday quote stub (requires FUGLE_API_KEY env var)."""
    url = f"{FUGLE_API_BASE}/{stock_id}"
    try:
        resp = requests.get(
            url,
            headers={"X-API-KEY": api_key, "Accept": "application/json"},
            timeout=4.0,
        )
        resp.raise_for_status()
        data = resp.json()
        price = parse_number(data.get("lastPrice") or data.get("closePrice"))
        prev_close = parse_number(data.get("previousClose"))
        if price is None:
            return None
        change_pct = (
            round((price - prev_close) / prev_close * 100, 2)
            if prev_close and prev_close > 0
            else 0.0
        )
        vol_lots = parse_int(data.get("total", {}).get("tradeVolume"), default=0) or 0
        return {
            "stock_id": stock_id,
            "price": price,
            "change_pct": change_pct,
            "volume_lots": vol_lots,
            "est_volume_lots": estimate_eod_volume(vol_lots),
            "source": "fugle",
        }
    except Exception as exc:
        logger.debug("Fugle API fallback to MIS for %s: %s", stock_id, exc)
        return None


def _build_mis_channels(
    stock_ids: list[str], market_map: Optional[dict[str, str]] = None
) -> str:
    channels: list[str] = []
    for sid in stock_ids:
        mkt = (market_map or {}).get(sid, "").upper()
        if mkt == "TWSE":
            channels.append(f"tse_{sid}.tw")
        elif mkt == "TPEX":
            channels.append(f"otc_{sid}.tw")
        else:
            channels.append(f"tse_{sid}.tw")
            channels.append(f"otc_{sid}.tw")
    return "|".join(channels)


def _fetch_mis_chunk(
    chunk: list[str],
    market_map: Optional[dict[str, str]],
    timeout: float,
) -> list[dict[str, Any]]:
    ex_ch = _build_mis_channels(chunk, market_map)
    if not ex_ch:
        return []
    out: list[dict[str, Any]] = []
    try:
        resp = requests.get(
            TWSE_MIS_URL,
            params={"ex_ch": ex_ch, "json": "1", "delay": "0"},
            headers={**DEFAULT_HEADERS, "Referer": "https://mis.twse.com.tw/stock/index.jsp"},
            verify=False,
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        for item in payload.get("msgArray", []):
            sid = str(item.get("c", "")).strip()
            if not sid:
                continue
            price = parse_number(item.get("z"))
            if price is None:
                bid_str = str(item.get("b", "")).split("_")[0]
                price = parse_number(bid_str) or parse_number(item.get("y"))
            prev_close = parse_number(item.get("y"))
            if price is None:
                continue
            change_pct = (
                round((price - prev_close) / prev_close * 100, 2)
                if prev_close and prev_close > 0
                else 0.0
            )
            vol_lots = parse_int(item.get("v"), default=0) or 0
            out.append(
                {
                    "stock_id": sid,
                    "price": price,
                    "change_pct": change_pct,
                    "volume_lots": vol_lots,
                    "est_volume_lots": estimate_eod_volume(vol_lots),
                    "source": "mis",
                }
            )
    except Exception as exc:
        logger.warning("TWSE MIS realtime chunk failed: %s", exc)
    return out


def fetch_realtime_quotes(
    stock_ids: list[str],
    market_map: Optional[dict[str, str]] = None,
    timeout: float = 4.0,
) -> list[dict[str, Any]]:
    """Fetch realtime quotes with deduplication, 15s cache, and concurrent MIS batching."""
    clean_ids = list(dict.fromkeys(sid.strip() for sid in stock_ids if sid and sid.strip()))
    if not clean_ids:
        return []

    now_ts = pytime.monotonic()
    results_by_id: dict[str, dict[str, Any]] = {}
    to_fetch: list[str] = []

    with _CACHE_LOCK:
        for sid in clean_ids:
            cached = _RT_CACHE.get(sid)
            if cached and (now_ts - cached[0]) < _CACHE_TTL_SEC:
                results_by_id[sid] = cached[1]
            else:
                to_fetch.append(sid)

    if to_fetch:
        fugle_key = os.getenv("FUGLE_API_KEY", "").strip()
        remaining_ids: list[str] = []
        if fugle_key:
            for sid in to_fetch:
                quote = _fetch_fugle_quote(sid, fugle_key)
                if quote is not None:
                    results_by_id[sid] = quote
                else:
                    remaining_ids.append(sid)
        else:
            remaining_ids = to_fetch

        if remaining_ids:
            chunk_size = 25
            chunks = [
                remaining_ids[i : i + chunk_size]
                for i in range(0, len(remaining_ids), chunk_size)
            ]
            if len(chunks) == 1:
                for q in _fetch_mis_chunk(chunks[0], market_map, timeout):
                    results_by_id.setdefault(q["stock_id"], q)
            else:
                with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
                    futures = [
                        pool.submit(_fetch_mis_chunk, c, market_map, timeout)
                        for c in chunks
                    ]
                    for fut in as_completed(futures):
                        for q in fut.result():
                            results_by_id.setdefault(q["stock_id"], q)

        store_ts = pytime.monotonic()
        with _CACHE_LOCK:
            for sid in to_fetch:
                if sid in results_by_id:
                    _RT_CACHE[sid] = (store_ts, results_by_id[sid])

    return [results_by_id[sid] for sid in clean_ids if sid in results_by_id]
