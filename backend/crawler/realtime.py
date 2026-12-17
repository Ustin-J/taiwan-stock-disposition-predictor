"""Unified Realtime Quote Fetcher (TWSE MIS + Intraday Last-Valid Cache + Yahoo Backup)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import os
import threading
import time as pytime
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

import requests
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, parse_int, parse_number, parse_roc_or_iso_date

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))
TWSE_MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
FUGLE_API_BASE = "https://api.fugle.tw/marketdata/v1.0/stock/intraday/quote"

_CACHE_TTL_INTRADAY_SEC = 15.0
_CACHE_TTL_POSTMARKET_SEC = 60.0
_CACHE_LOCK = threading.Lock()
_FETCH_INFLIGHT_LOCK = threading.Lock()
_RT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

# Per-trading-day last valid executed trade price (prevents z == "-" from reverting to prev_close)
_LAST_VALID_DATE: Optional[date] = None
_LAST_VALID_INTRADAY: dict[str, dict[str, Any]] = {}


def invalidate_realtime_cache() -> None:
    """Clear the realtime quote cache (e.g. at 13:35 / 14:00 post-market close)."""
    with _CACHE_LOCK:
        _RT_CACHE.clear()


def get_cached_realtime_quote(stock_id: str) -> Optional[dict[str, Any]]:
    """Return latest in-memory quote from 15s background monitor without triggering HTTP."""
    sid = stock_id.strip()
    today_iso = datetime.now(TAIPEI_TZ).date().isoformat()
    with _CACHE_LOCK:
        cached = _RT_CACHE.get(sid)
        if cached and cached[1].get("quote_date") == today_iso:
            return dict(cached[1])
        if _LAST_VALID_DATE and _LAST_VALID_DATE.isoformat() == today_iso:
            saved = _LAST_VALID_INTRADAY.get(sid)
            if saved:
                return {"stock_id": sid, "quote_date": today_iso, **saved}
    return None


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


def _reset_daily_valid_cache_if_needed(today: date) -> None:
    global _LAST_VALID_DATE
    if _LAST_VALID_DATE != today:
        _LAST_VALID_INTRADAY.clear()
        _LAST_VALID_DATE = today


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
            "prev_close": prev_close,
            "change_pct": change_pct,
            "volume_lots": vol_lots,
            "est_volume_lots": estimate_eod_volume(vol_lots),
            "quote_date": datetime.now(TAIPEI_TZ).date().isoformat(),
            "source": "fugle",
        }
    except Exception as exc:
        logger.debug("Fugle API fallback to MIS for %s: %s", stock_id, exc)
        return None


def _fetch_yahoo_quote(
    stock_id: str, market: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """Fallback to Yahoo Finance chart API when TWSE MIS returns z == '-'."""
    suffixes = [".TW", ".TWO"]
    if (market or "").upper() == "TPEX":
        suffixes = [".TWO", ".TW"]

    for suffix in suffixes:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{stock_id}{suffix}"
        try:
            resp = requests.get(
                url,
                params={"interval": "1m", "range": "1d"},
                headers={"User-Agent": DEFAULT_HEADERS["User-Agent"]},
                verify=False,
                timeout=3.5,
            )
            if resp.status_code != 200:
                continue
            data = resp.json()
            res_list = (data.get("chart") or {}).get("result") or []
            if not res_list:
                continue
            meta = res_list[0].get("meta") or {}
            price = parse_number(meta.get("regularMarketPrice"))
            prev_close = parse_number(meta.get("chartPreviousClose") or meta.get("previousClose"))
            if price is None or price <= 0:
                continue
            vol_shares = parse_int(meta.get("regularMarketVolume"), default=0) or 0
            vol_lots = vol_shares // 1000
            change_pct = (
                round((price - prev_close) / prev_close * 100, 2)
                if prev_close and prev_close > 0
                else 0.0
            )
            market_ts = meta.get("regularMarketTime")
            today_tw = datetime.now(TAIPEI_TZ).date()
            q_date = (
                datetime.fromtimestamp(int(market_ts), tz=TAIPEI_TZ).date()
                if market_ts
                else today_tw
            )
            if is_tw_market_open() and q_date != today_tw:
                continue
            return {
                "stock_id": stock_id,
                "price": round(price, 2),
                "prev_close": prev_close,
                "change_pct": change_pct,
                "volume_lots": vol_lots,
                "est_volume_lots": estimate_eod_volume(vol_lots),
                "quote_date": q_date.isoformat(),
                "source": "yahoo",
            }
        except Exception:
            continue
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
    today_tw = datetime.now(TAIPEI_TZ).date()

    try:
        resp = None
        for attempt in range(2):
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
                break
            except Exception as req_exc:
                if attempt == 1:
                    raise req_exc
                pytime.sleep(0.3)

        for item in payload.get("msgArray", []):
            sid = str(item.get("c", "")).strip()
            if not sid:
                continue
            raw_d = parse_roc_or_iso_date(item.get("d"))
            if is_tw_market_open() and raw_d is not None and raw_d != today_tw:
                logger.debug("Skipping stale MIS quote for %s: d=%s != %s", sid, raw_d, today_tw)
                continue
            prev_close = parse_number(item.get("y"))
            vol_lots = parse_int(item.get("v"), default=0) or 0
            exec_price = parse_number(item.get("z"))

            if exec_price is not None and exec_price > 0:
                price = float(exec_price)
                quote_source = "mis"
                with _CACHE_LOCK:
                    _reset_daily_valid_cache_if_needed(today_tw)
                    _LAST_VALID_INTRADAY[sid] = {
                        "price": price,
                        "volume_lots": vol_lots,
                        "source": quote_source,
                    }
            else:
                # z == "-": NEVER use pz (trial match), b (bid), a (ask), or h (high).
                with _CACHE_LOCK:
                    _reset_daily_valid_cache_if_needed(today_tw)
                    cached_valid = _LAST_VALID_INTRADAY.get(sid)

                cached_price = (
                    float(cached_valid["price"])
                    if cached_valid and cached_valid.get("price")
                    else None
                )
                cached_vol = int(cached_valid.get("volume_lots") or 0) if cached_valid else 0

                if cached_price is not None and vol_lots <= cached_vol:
                    # Volume unchanged since last real trade -> keep last_real_price
                    price = cached_price
                    vol_lots = max(vol_lots, cached_vol)
                    quote_source = str(cached_valid.get("source") or "mis_cache")
                else:
                    # No last_real_price yet OR volume increased while z == "-"
                    # -> Fetch latest real executed price from Yahoo Finance (regularMarketPrice)
                    mkt_hint = (market_map or {}).get(sid)
                    yh = _fetch_yahoo_quote(sid, mkt_hint)
                    if yh and yh.get("price"):
                        price = float(yh["price"])
                        if vol_lots == 0 and yh.get("volume_lots"):
                            vol_lots = int(yh["volume_lots"])
                        quote_source = "yahoo"
                        with _CACHE_LOCK:
                            _reset_daily_valid_cache_if_needed(today_tw)
                            _LAST_VALID_INTRADAY[sid] = {
                                "price": price,
                                "volume_lots": vol_lots,
                                "source": quote_source,
                            }
                    elif cached_price is not None:
                        price = cached_price
                        vol_lots = max(vol_lots, cached_vol)
                        quote_source = str(cached_valid.get("source") or "mis_cache")
                    else:
                        # Zero-trade fallback only to prev_close (never b/a/pz/h)
                        price = prev_close
                        quote_source = "prev_close"

            if price is None:
                continue

            q_date = raw_d or today_tw
            change_pct = (
                round((price - prev_close) / prev_close * 100, 2)
                if prev_close and prev_close > 0
                else 0.0
            )
            out.append(
                {
                    "stock_id": sid,
                    "price": round(float(price), 2),
                    "prev_close": prev_close,
                    "change_pct": change_pct,
                    "volume_lots": vol_lots,
                    "est_volume_lots": estimate_eod_volume(vol_lots),
                    "quote_date": q_date.isoformat(),
                    "source": quote_source,
                }
            )
    except Exception as exc:
        logger.warning("TWSE MIS realtime chunk failed: %s", exc)
    return out


def _fetch_quotes_into_cache(
    to_fetch: list[str],
    market_map: Optional[dict[str, str]],
    timeout: float,
) -> dict[str, dict[str, Any]]:
    """Fetch quotes from Fugle/MIS/Yahoo and update _RT_CACHE under _FETCH_INFLIGHT_LOCK."""
    fetched: dict[str, dict[str, Any]] = {}
    if not _FETCH_INFLIGHT_LOCK.acquire(blocking=False):
        return fetched

    try:
        # 0. Yuanta SPARK API push/memory quotes (Windows local with .env credentials; skips on Linux/Render)
        remaining_ids: list[str] = list(to_fetch)
        try:
            from backend.services.stock_providers import get_stock_provider

            prov = get_stock_provider()
            if prov.provider_name == "yuanta":
                if hasattr(prov, "ensure_list_subscribed"):
                    prov.ensure_list_subscribed(remaining_ids, market_map)
                yk_quotes = (
                    prov.get_memory_quotes(remaining_ids)
                    if hasattr(prov, "get_memory_quotes")
                    else prov.get_batch_quotes(remaining_ids, market_map, timeout=timeout)
                )
                for q in yk_quotes:
                    if q.get("stock_id") and q.get("price"):
                        fetched[q["stock_id"]] = q
                remaining_ids = [sid for sid in remaining_ids if sid not in fetched]
        except Exception as exc:
            logger.debug("Yuanta memory/batch quotes skipped: %s", exc)

        fugle_key = os.getenv("FUGLE_API_KEY", "").strip()
        if fugle_key and remaining_ids:
            next_remaining: list[str] = []
            for sid in remaining_ids:
                quote = _fetch_fugle_quote(sid, fugle_key)
                if quote is not None:
                    fetched[sid] = quote
                else:
                    next_remaining.append(sid)
            remaining_ids = next_remaining

        if remaining_ids:
            chunk_size = 30
            chunks = [
                remaining_ids[i : i + chunk_size]
                for i in range(0, len(remaining_ids), chunk_size)
            ]
            if len(chunks) == 1:
                for q in _fetch_mis_chunk(chunks[0], market_map, timeout):
                    fetched.setdefault(q["stock_id"], q)
            else:
                with ThreadPoolExecutor(max_workers=min(2, len(chunks))) as pool:
                    futures = [
                        pool.submit(_fetch_mis_chunk, c, market_map, timeout)
                        for c in chunks
                    ]
                    for fut in as_completed(futures):
                        try:
                            for q in fut.result():
                                fetched.setdefault(q["stock_id"], q)
                        except Exception:
                            pass

            # Fallback to Yahoo Finance for any stock missing due to MIS chunk failure/timeout
            missing_ids = [sid for sid in remaining_ids if sid not in fetched]
            if missing_ids:
                logger.warning(
                    "MIS missing %d/%d quotes; falling back to Yahoo Finance",
                    len(missing_ids),
                    len(remaining_ids),
                )
                today_tw = datetime.now(TAIPEI_TZ).date()
                with ThreadPoolExecutor(max_workers=min(12, len(missing_ids))) as pool:
                    yh_futures = {
                        pool.submit(_fetch_yahoo_quote, sid, (market_map or {}).get(sid)): sid
                        for sid in missing_ids
                    }
                    for fut in as_completed(yh_futures):
                        sid = yh_futures[fut]
                        try:
                            yh = fut.result()
                        except Exception:
                            yh = None
                        if yh and yh.get("price"):
                            fetched[sid] = yh
                            with _CACHE_LOCK:
                                _reset_daily_valid_cache_if_needed(today_tw)
                                _LAST_VALID_INTRADAY[sid] = {
                                    "price": float(yh["price"]),
                                    "volume_lots": int(yh.get("volume_lots") or 0),
                                    "source": "yahoo",
                                }

        store_ts = pytime.monotonic()
        with _CACHE_LOCK:
            for sid, q in fetched.items():
                _RT_CACHE[sid] = (store_ts, q)
    finally:
        _FETCH_INFLIGHT_LOCK.release()
    return fetched


def fetch_realtime_quotes(
    stock_ids: list[str],
    market_map: Optional[dict[str, str]] = None,
    timeout: float = 4.0,
    non_blocking_stale: bool = False,
) -> list[dict[str, Any]]:
    """Fetch realtime quotes with deduplication, 15s cache, and stale-while-revalidate."""
    clean_ids = list(dict.fromkeys(sid.strip() for sid in stock_ids if sid and sid.strip()))
    if not clean_ids:
        return []

    now_ts = pytime.monotonic()
    results_by_id: dict[str, dict[str, Any]] = {}
    stale_by_id: dict[str, dict[str, Any]] = {}
    to_fetch: list[str] = []

    ttl_sec = _CACHE_TTL_INTRADAY_SEC if is_tw_market_open() else _CACHE_TTL_POSTMARKET_SEC
    with _CACHE_LOCK:
        for sid in clean_ids:
            cached = _RT_CACHE.get(sid)
            if cached and (now_ts - cached[0]) < ttl_sec:
                results_by_id[sid] = cached[1]
            else:
                if cached:
                    stale_by_id[sid] = cached[1]
                to_fetch.append(sid)

    if to_fetch:
        # If caller allows stale-while-revalidate and we have stale cache for all/most items,
        # return stale immediately (<1ms) and refresh in a background daemon thread.
        if non_blocking_stale and stale_by_id:
            for sid in to_fetch:
                if sid in stale_by_id:
                    results_by_id[sid] = stale_by_id[sid]
            if not _FETCH_INFLIGHT_LOCK.locked():
                threading.Thread(
                    target=_fetch_quotes_into_cache,
                    args=(list(to_fetch), dict(market_map or {}), timeout),
                    name="rt-quote-refresh",
                    daemon=True,
                ).start()
            return [results_by_id[sid] for sid in clean_ids if sid in results_by_id]

        fetched = _fetch_quotes_into_cache(to_fetch, market_map, timeout)
        for sid in to_fetch:
            if sid in fetched:
                results_by_id[sid] = fetched[sid]
            elif sid in stale_by_id:
                results_by_id[sid] = stale_by_id[sid]

    return [results_by_id[sid] for sid in clean_ids if sid in results_by_id]
