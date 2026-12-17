"""Public free individual stock quote & orderbook provider (TWSE/TPEx MIS + Yahoo Finance)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import logging
import threading
import time as pytime
from typing import Any, Optional

import requests
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, parse_int, parse_number
from backend.services.stock_providers.base import BaseStockQuoteProvider

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

TWSE_MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

YAHOO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}


def is_tw_market_open(now: Optional[datetime] = None) -> bool:
    """Return True during Taiwan cash equity regular trading hours (09:00-13:30 Mon-Fri)."""
    current = (now or datetime.now(TAIPEI_TZ)).astimezone(TAIPEI_TZ)
    if current.weekday() >= 5:
        return False
    return time(9, 0) <= current.time() <= time(13, 30)


def _tw_tick_size(price: float) -> Decimal:
    if price < 10:
        return Decimal("0.01")
    if price < 50:
        return Decimal("0.05")
    if price < 100:
        return Decimal("0.1")
    if price < 500:
        return Decimal("0.5")
    if price < 1000:
        return Decimal("1")
    return Decimal("5")


def calc_tw_limit_prices(prev_close: float) -> tuple[float, float]:
    """Compute official TWSE/TPEx +/-10% limit_up (floor to tick) & limit_down (ceil to tick)."""
    p = Decimal(str(prev_close))
    raw_up = p * Decimal("1.10")
    raw_down = p * Decimal("0.90")

    tick_up = _tw_tick_size(float(raw_up))
    up_steps = (raw_up / tick_up).to_integral_value(rounding=ROUND_FLOOR)
    limit_up = float(up_steps * tick_up)

    tick_dn = _tw_tick_size(float(raw_down))
    dn_steps = (raw_down / tick_dn).to_integral_value(rounding=ROUND_CEILING)
    limit_down = float(dn_steps * tick_dn)
    return round(limit_up, 2), round(limit_down, 2)


def _now_iso() -> str:
    return datetime.now(TAIPEI_TZ).isoformat(timespec="seconds")


def _normalize_market(market_hint: Optional[str]) -> Optional[str]:
    if not market_hint:
        return None
    m = market_hint.strip().upper()
    if m in {"TWSE", "TSE", "TW"}:
        return "TWSE"
    if m in {"TPEX", "OTC", "TWO"}:
        return "TPEX"
    return None


def _parse_mis_date(raw_d: Any) -> Optional[str]:
    s = str(raw_d or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return None


def _parse_orderbook_side(
    prices_raw: Any, vols_raw: Any
) -> list[dict[str, Any]]:
    """Parse underscore-separated MIS orderbook prices/volumes safely."""
    p_tokens = [t.strip() for t in str(prices_raw or "").split("_") if t.strip() != ""]
    v_tokens = [t.strip() for t in str(vols_raw or "").split("_") if t.strip() != ""]
    levels: list[dict[str, Any]] = []
    for idx in range(min(5, len(p_tokens))):
        p_tok = p_tokens[idx]
        if p_tok in {"-", "--", "N/A"}:
            continue
        price = parse_number(p_tok)
        if price is None or price <= 0:
            continue
        vol = 0
        if idx < len(v_tokens):
            v_tok = v_tokens[idx]
            if v_tok not in {"-", "--", "N/A"}:
                vol = parse_int(v_tok, default=0) or 0
        levels.append({"price": round(float(price), 2), "volume_lots": max(0, int(vol))})
    return levels


class PublicFreeStockProvider(BaseStockQuoteProvider):
    """Stock quote & 5-level orderbook provider backed by TWSE/TPEx MIS + Yahoo Finance."""

    _MIS_TTL_SEC = 3.0
    _YAHOO_1M_TTL_SEC = 15.0
    _MIS_INDEX_URL = "https://mis.twse.com.tw/stock/index.jsp"
    _MIS_REFERER = "https://mis.twse.com.tw/stock/fibest.jsp?lang=zh_tw"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._session.headers.update(
            {
                **DEFAULT_HEADERS,
                "Referer": self._MIS_REFERER,
            }
        )
        self._mis_warmed = False
        self._mis_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._yahoo_1m_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._last_valid_snapshot: dict[str, dict[str, Any]] = {}
        self._live_ticks_date: Optional[str] = None
        self._intraday_live_ticks: dict[str, list[dict[str, Any]]] = {}
        self._live_last_cum_vol: dict[str, int] = {}

    def _ensure_mis_cookie(self, force: bool = False) -> None:
        if self._mis_warmed and not force:
            return
        try:
            self._session.get(self._MIS_INDEX_URL, timeout=4.0, verify=False)
            self._mis_warmed = True
        except Exception as exc:
            logger.debug("MIS cookie warmup failed: %s", exc)

    def record_live_tick(
        self,
        stock_id: str,
        price: Optional[float],
        cum_volume: Optional[int],
        data_date: Optional[str] = None,
        now_tw: Optional[datetime] = None,
    ) -> None:
        """Record a real MIS intraday minute tick into the in-memory trajectory buffer."""
        if price is None or float(price) <= 0:
            return
        dt_now = (now_tw or datetime.now(TAIPEI_TZ)).astimezone(TAIPEI_TZ)
        if dt_now.weekday() >= 5 or not (time(9, 0) <= dt_now.time() <= time(13, 35)):
            return
        date_str = data_date or dt_now.date().isoformat()
        if date_str != dt_now.date().isoformat():
            return
        hm = min(dt_now.strftime("%H:%M"), "13:30")
        if hm < "09:00":
            return
        sid = stock_id.strip()
        p_val = round(float(price), 2)
        c_vol = max(0, int(cum_volume)) if cum_volume is not None else 0

        with self._lock:
            if self._live_ticks_date != date_str:
                self._intraday_live_ticks.clear()
                self._live_last_cum_vol.clear()
                self._live_ticks_date = date_str
            prev_cum = self._live_last_cum_vol.get(sid)
            delta_vol = max(0, c_vol - prev_cum) if (prev_cum is not None and c_vol > 0) else 0
            if c_vol > 0:
                self._live_last_cum_vol[sid] = max(prev_cum or 0, c_vol)
            ticks = self._intraday_live_ticks.setdefault(sid, [])
            if ticks and ticks[-1]["time"] == hm:
                ticks[-1]["price"] = p_val
                ticks[-1]["volume_lots"] = int(ticks[-1]["volume_lots"]) + delta_vol
                ticks[-1]["cum_volume"] = c_vol
            else:
                ticks.append(
                    {
                        "time": hm,
                        "price": p_val,
                        "volume_lots": delta_vol,
                        "cum_volume": c_vol,
                    }
                )

    @property
    def provider_name(self) -> str:
        return "public"

    def _fetch_mis_raw(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        sid = stock_id.strip()
        norm_mkt = _normalize_market(market_hint)
        cache_key = f"{sid}:{norm_mkt or 'AUTO'}"
        now_m = pytime.monotonic()
        with self._lock:
            cached = self._mis_cache.get(cache_key)
            if cached and (now_m - cached[0]) < self._MIS_TTL_SEC:
                return dict(cached[1])

        if norm_mkt == "TWSE":
            channels = [f"tse_{sid}.tw", f"otc_{sid}.tw"]
        elif norm_mkt == "TPEX":
            channels = [f"otc_{sid}.tw", f"tse_{sid}.tw"]
        else:
            channels = [f"tse_{sid}.tw", f"otc_{sid}.tw"]

        # Query both in one MIS call so we resolve TWSE vs TPEx (including 91xxxx TDRs) in 1 RTT
        ex_ch = "|".join(channels)
        chosen: Optional[dict[str, Any]] = None
        for attempt in range(2):
            self._ensure_mis_cookie(force=(attempt > 0))
            try:
                resp = self._session.get(
                    TWSE_MIS_URL,
                    params={"ex_ch": ex_ch, "json": "1", "delay": "0"},
                    timeout=4.5,
                    verify=False,
                )
                payload = resp.json()
                msg_arr = payload.get("msgArray") if isinstance(payload, dict) else None
                if isinstance(msg_arr, list) and msg_arr:
                    by_ex: dict[str, dict[str, Any]] = {}
                    for row in msg_arr:
                        if not isinstance(row, dict):
                            continue
                        ex = str(row.get("ex") or "").lower()
                        if row.get("c") == sid or str(row.get("ch") or "").startswith(f"{sid}."):
                            by_ex[ex] = row
                    pref_order = ["otc", "tse"] if norm_mkt == "TPEX" else ["tse", "otc"]
                    for ex_key in pref_order:
                        cand = by_ex.get(ex_key)
                        if cand and (
                            parse_number(cand.get("y")) is not None
                            or parse_number(cand.get("z")) is not None
                            or parse_number(cand.get("o")) is not None
                            or cand.get("b")
                            or cand.get("a")
                            or cand.get("n")
                        ):
                            chosen = cand
                            break
                    if chosen is not None:
                        break
            except Exception as exc:
                logger.debug("TWSE MIS fetch failed for %s (attempt %d): %s", sid, attempt + 1, exc)
                self._mis_warmed = False

        if chosen is not None:
            with self._lock:
                self._mis_cache[cache_key] = (pytime.monotonic(), dict(chosen))
        return chosen

    def _parse_mis_snapshot(
        self, raw: Optional[dict[str, Any]], stock_id: str, market_hint: Optional[str]
    ) -> dict[str, Any]:
        if not raw:
            return {
                "stock_id": stock_id,
                "name": stock_id,
                "market": _normalize_market(market_hint) or "TWSE",
                "price": None,
                "open": None,
                "high": None,
                "low": None,
                "prev_close": None,
                "volume_lots": None,
                "trade_volume_lots": None,
                "limit_up": None,
                "limit_down": None,
                "data_date": None,
                "trade_time": None,
                "bids": [],
                "asks": [],
            }

        ex = str(raw.get("ex") or "").lower()
        market = "TPEX" if ex == "otc" else "TWSE"
        name = str(raw.get("n") or stock_id).strip() or stock_id

        z_price = parse_number(raw.get("z"))
        o_price = parse_number(raw.get("o"))
        h_price = parse_number(raw.get("h"))
        l_price = parse_number(raw.get("l"))
        y_price = parse_number(raw.get("y"))
        u_price = parse_number(raw.get("u"))
        w_price = parse_number(raw.get("w"))

        # Total cumulative volume in lots (v) and last tick volume in lots (tv)
        total_vol = parse_int(raw.get("v"))
        tick_vol = parse_int(raw.get("tv"))

        bids = _parse_orderbook_side(raw.get("b"), raw.get("g"))
        asks = _parse_orderbook_side(raw.get("a"), raw.get("f"))

        # When z == '-' during disposition matching gaps, preserve orderbook & v and fallback cleanly:
        # last valid MIS trade price -> mid(bid1, ask1) -> bid1 -> ask1 -> prev_close
        effective_price = z_price
        if effective_price is None or effective_price <= 0:
            with self._lock:
                prev_snap = self._last_valid_snapshot.get(stock_id)
            prev_last_trade = (
                prev_snap.get("last_trade_price")
                if prev_snap and prev_snap.get("data_date") == _parse_mis_date(raw.get("d"))
                else None
            )
            if prev_last_trade is not None and prev_last_trade > 0:
                effective_price = prev_last_trade
            elif bids and asks:
                effective_price = round((bids[0]["price"] + asks[0]["price"]) / 2.0, 2)
            elif bids:
                effective_price = bids[0]["price"]
            elif asks:
                effective_price = asks[0]["price"]
            elif y_price is not None and y_price > 0:
                effective_price = y_price

        return {
            "stock_id": stock_id,
            "name": name,
            "market": market,
            "price": round(float(effective_price), 2) if effective_price is not None else None,
            "last_trade_price": round(float(z_price), 2) if z_price is not None and z_price > 0 else None,
            "open": round(float(o_price), 2) if o_price is not None and o_price > 0 else None,
            "high": round(float(h_price), 2) if h_price is not None and h_price > 0 else None,
            "low": round(float(l_price), 2) if l_price is not None and l_price > 0 else None,
            "prev_close": round(float(y_price), 2) if y_price is not None and y_price > 0 else None,
            "volume_lots": total_vol if total_vol is not None and total_vol >= 0 else None,
            "trade_volume_lots": tick_vol if tick_vol is not None and tick_vol >= 0 else None,
            "limit_up": round(float(u_price), 2) if u_price is not None and u_price > 0 else None,
            "limit_down": round(float(w_price), 2) if w_price is not None and w_price > 0 else None,
            "data_date": _parse_mis_date(raw.get("d")),
            "trade_time": str(raw.get("t") or "").strip() or None,
            "bids": bids,
            "asks": asks,
        }

    def _fetch_yahoo_1m(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        sid = stock_id.strip()
        norm_mkt = _normalize_market(market_hint)
        cache_key = f"{sid}:{norm_mkt or 'AUTO'}"
        now_m = pytime.monotonic()
        with self._lock:
            cached = self._yahoo_1m_cache.get(cache_key)
            if cached and (now_m - cached[0]) < self._YAHOO_1M_TTL_SEC:
                return dict(cached[1])

        symbols = (
            [f"{sid}.TWO", f"{sid}.TW"]
            if norm_mkt == "TPEX"
            else [f"{sid}.TW", f"{sid}.TWO"]
        )

        best: dict[str, Any] = {
            "points": [],
            "prev_close": None,
            "data_date": None,
            "market": norm_mkt,
            "open": None,
            "high": None,
            "low": None,
            "close": None,
            "volume_lots": None,
        }

        for sym in symbols:
            try:
                resp = requests.get(
                    YAHOO_CHART_URL.format(symbol=sym),
                    params={"interval": "1m", "range": "1d"},
                    headers=YAHOO_HEADERS,
                    timeout=8.0,
                )
                if resp.status_code != 200:
                    continue
                data = resp.json()
                result = ((data.get("chart") or {}).get("result") or [None])[0]
                if not result:
                    continue

                meta = result.get("meta") or {}
                timestamps = result.get("timestamp") or []
                quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
                closes = quote.get("close") or []
                opens = quote.get("open") or []
                highs = quote.get("high") or []
                lows = quote.get("low") or []
                volumes = quote.get("volume") or []

                points: list[dict[str, Any]] = []
                cum_pv = 0.0
                cum_vol = 0
                day_open: Optional[float] = None
                day_high: Optional[float] = None
                day_low: Optional[float] = None
                day_close: Optional[float] = None
                latest_dt: Optional[date] = None

                for idx, ts in enumerate(timestamps):
                    c_val = closes[idx] if idx < len(closes) else None
                    if c_val is None:
                        continue
                    price = round(float(c_val), 2)
                    dt_tw = datetime.fromtimestamp(int(ts), tz=TAIPEI_TZ)
                    latest_dt = dt_tw.date()
                    v_raw = volumes[idx] if idx < len(volumes) else None
                    vol_lots = int(round(float(v_raw) / 1000.0)) if v_raw is not None and v_raw > 0 else 0

                    cum_pv += price * vol_lots
                    cum_vol += vol_lots
                    avg_price = round(cum_pv / cum_vol, 2) if cum_vol > 0 else price

                    o_val = opens[idx] if idx < len(opens) else None
                    h_val = highs[idx] if idx < len(highs) else None
                    l_val = lows[idx] if idx < len(lows) else None
                    if day_open is None and o_val is not None:
                        day_open = round(float(o_val), 2)
                    if h_val is not None:
                        day_high = round(max(day_high, float(h_val)) if day_high is not None else float(h_val), 2)
                    if l_val is not None:
                        day_low = round(min(day_low, float(l_val)) if day_low is not None else float(l_val), 2)
                    day_close = price

                    points.append(
                        {
                            "time": dt_tw.strftime("%H:%M"),
                            "price": price,
                            "avg_price": avg_price,
                            "volume_lots": vol_lots,
                        }
                    )

                # Forward-fill missing internal minutes only:
                # - Post-market (>= 13:30 or past day): fill up to 13:30
                # - Intraday (09:00 ~ 13:29): fill ONLY up to Yahoo's last real bar (never draw 20m fake flat tail to now)
                if points and latest_dt is not None:
                    now_tw = datetime.now(TAIPEI_TZ)
                    if latest_dt < now_tw.date() or now_tw.time() >= time(13, 30):
                        end_hm = "13:30"
                    else:
                        end_hm = points[-1]["time"]

                    by_hm: dict[str, dict[str, Any]] = {pt["time"]: pt for pt in points}
                    filled_points: list[dict[str, Any]] = []
                    cur_dt = datetime(latest_dt.year, latest_dt.month, latest_dt.day, 9, 0, tzinfo=TAIPEI_TZ)
                    end_h, end_m = map(int, end_hm.split(":"))
                    end_dt = datetime(latest_dt.year, latest_dt.month, latest_dt.day, end_h, end_m, tzinfo=TAIPEI_TZ)
                    last_pt: Optional[dict[str, Any]] = None
                    while cur_dt <= end_dt:
                        hm = cur_dt.strftime("%H:%M")
                        if hm in by_hm:
                            last_pt = by_hm[hm]
                            filled_points.append(last_pt)
                        elif last_pt is not None:
                            filled_points.append(
                                {
                                    "time": hm,
                                    "price": last_pt["price"],
                                    "avg_price": last_pt["avg_price"],
                                    "volume_lots": 0,
                                }
                            )
                        cur_dt += timedelta(minutes=1)
                    if filled_points:
                        points = filled_points

                prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
                resolved_mkt = "TPEX" if sym.endswith(".TWO") else "TWSE"
                best = {
                    "points": points,
                    "prev_close": round(float(prev_close), 2) if prev_close is not None else None,
                    "data_date": latest_dt.isoformat() if latest_dt else None,
                    "market": resolved_mkt,
                    "open": day_open,
                    "high": day_high,
                    "low": day_low,
                    "close": day_close,
                    "volume_lots": cum_vol if cum_vol > 0 else None,
                }
                if points or prev_close is not None:
                    break
            except Exception as exc:
                logger.debug("Yahoo 1m fetch failed for %s: %s", sym, exc)

        with self._lock:
            self._yahoo_1m_cache[cache_key] = (pytime.monotonic(), dict(best))
        return best

    def get_stock_intraday(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        sid = stock_id.strip()
        mis_raw = self._fetch_mis_raw(sid, market_hint=market_hint)
        snap = self._parse_mis_snapshot(mis_raw, sid, market_hint)

        # Preserve last valid MIS snapshot (orderbook, trade_volume_lots, limit prices) if MIS cleared at night
        has_valid_mis = bool(snap["bids"] or snap["asks"] or (snap["volume_lots"] and snap["volume_lots"] > 0))
        if has_valid_mis:
            with self._lock:
                self._last_valid_snapshot[sid] = {
                    **snap,
                    "bids": list(snap["bids"]),
                    "asks": list(snap["asks"]),
                }
        else:
            with self._lock:
                saved = self._last_valid_snapshot.get(sid)
            if saved:
                for k in ("price", "open", "high", "low", "prev_close", "volume_lots", "trade_volume_lots", "limit_up", "limit_down", "data_date", "trade_time"):
                    if snap.get(k) is None and saved.get(k) is not None:
                        snap[k] = saved[k]
                if not snap["bids"] and saved.get("bids"):
                    snap["bids"] = list(saved["bids"])
                if not snap["asks"] and saved.get("asks"):
                    snap["asks"] = list(saved["asks"])

        # Fallback to background 15s monitor cache if MIS missed this single stock
        got_live_non_yahoo = bool(mis_raw and snap["price"] is not None)
        if snap["price"] is None or not (snap["volume_lots"] and snap["volume_lots"] > 0):
            try:
                from backend.crawler.realtime import get_cached_realtime_quote

                rt_cached = get_cached_realtime_quote(sid)
                if rt_cached:
                    if rt_cached.get("source") != "yahoo" and rt_cached.get("price"):
                        got_live_non_yahoo = True
                    if snap["price"] is None and rt_cached.get("price"):
                        snap["price"] = float(rt_cached["price"])
                    if (snap["volume_lots"] is None or snap["volume_lots"] == 0) and rt_cached.get("volume_lots"):
                        snap["volume_lots"] = int(rt_cached["volume_lots"])
                    if snap["prev_close"] is None and rt_cached.get("prev_close"):
                        snap["prev_close"] = float(rt_cached["prev_close"])
                    if snap["open"] is None and rt_cached.get("open"):
                        snap["open"] = float(rt_cached["open"])
                    if snap["high"] is None and rt_cached.get("high"):
                        snap["high"] = float(rt_cached["high"])
                    if snap["low"] is None and rt_cached.get("low"):
                        snap["low"] = float(rt_cached["low"])
                    if snap["data_date"] is None and rt_cached.get("quote_date"):
                        snap["data_date"] = rt_cached["quote_date"]
            except Exception:
                pass

        resolved_hint = snap.get("market") or market_hint
        y1m = self._fetch_yahoo_1m(sid, market_hint=resolved_hint)

        price = snap["price"] if snap["price"] is not None else y1m.get("close")
        prev_close = snap["prev_close"] if snap["prev_close"] is not None else y1m.get("prev_close")
        open_p = snap["open"] if snap["open"] is not None else y1m.get("open")
        high_p = snap["high"] if snap["high"] is not None else y1m.get("high")
        low_p = snap["low"] if snap["low"] is not None else y1m.get("low")
        vol_lots = snap["volume_lots"] if snap["volume_lots"] is not None else y1m.get("volume_lots")
        data_date = snap["data_date"] or y1m.get("data_date") or datetime.now(TAIPEI_TZ).date().isoformat()

        # Record real MIS/non-Yahoo tick into live trajectory buffer (never Yahoo 20m delayed ticks)
        now_tw = datetime.now(TAIPEI_TZ)
        if got_live_non_yahoo and snap["price"] is not None and snap["data_date"] == now_tw.date().isoformat():
            self.record_live_tick(sid, snap["price"], snap["volume_lots"], data_date=data_date, now_tw=now_tw)

        # Merge Yahoo 1m history with live MIS ticks newer than Yahoo's last point
        yahoo_points: list[dict[str, Any]] = list(y1m.get("points") or [])
        with self._lock:
            live_ticks = (
                list(self._intraday_live_ticks.get(sid, []))
                if self._live_ticks_date == data_date
                else []
            )
        if live_ticks and data_date == now_tw.date().isoformat():
            last_y_hm = yahoo_points[-1]["time"] if yahoo_points else ""
            merged_by_hm: dict[str, dict[str, Any]] = {pt["time"]: dict(pt) for pt in yahoo_points}
            for tk in live_ticks:
                if tk["time"] > last_y_hm:
                    merged_by_hm[tk["time"]] = {
                        "time": tk["time"],
                        "price": tk["price"],
                        "avg_price": tk["price"],
                        "volume_lots": tk["volume_lots"],
                    }
            merged_points = [merged_by_hm[hm] for hm in sorted(merged_by_hm.keys())]
            cum_pv = 0.0
            cum_v = 0
            for pt in merged_points:
                p_v = float(pt["price"] or 0.0)
                v_l = int(pt["volume_lots"] or 0)
                cum_pv += p_v * v_l
                cum_v += v_l
                pt["avg_price"] = round(cum_pv / cum_v, 2) if cum_v > 0 else round(p_v, 2)
            points = merged_points
        else:
            points = yahoo_points

        last_point_time = points[-1]["time"] if points else None
        is_delayed = False
        if is_tw_market_open(now_tw):
            if not last_point_time:
                is_delayed = True
            else:
                try:
                    lp_h, lp_m = map(int, last_point_time.split(":"))
                    lp_dt = now_tw.replace(hour=lp_h, minute=lp_m, second=0, microsecond=0)
                    if (now_tw - lp_dt).total_seconds() > 300:
                        is_delayed = True
                except Exception:
                    pass

        limit_up = snap["limit_up"]
        limit_down = snap["limit_down"]
        if (limit_up is None or limit_down is None) and prev_close is not None and prev_close > 0:
            calc_up, calc_dn = calc_tw_limit_prices(float(prev_close))
            if limit_up is None:
                limit_up = calc_up
            if limit_down is None:
                limit_down = calc_dn

        return {
            "stock_id": sid,
            "name": snap["name"],
            "market": snap["market"] or y1m.get("market") or "TWSE",
            "data_date": data_date,
            "is_market_open": is_tw_market_open(),
            "provider": self.provider_name,
            "last_updated": _now_iso(),
            "last_point_time": last_point_time,
            "is_delayed": is_delayed,
            "price": price,
            "open": open_p,
            "high": high_p,
            "low": low_p,
            "prev_close": prev_close,
            "volume_lots": vol_lots,
            "trade_volume_lots": snap["trade_volume_lots"],
            "limit_up": limit_up,
            "limit_down": limit_down,
            "trade_time": snap["trade_time"],
            "points": points,
            "bids": snap["bids"],
            "asks": snap["asks"],
        }

    def get_stock_orderbook(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        mis_raw = self._fetch_mis_raw(stock_id, market_hint=market_hint)
        snap = self._parse_mis_snapshot(mis_raw, stock_id, market_hint)
        bids = snap["bids"]
        asks = snap["asks"]
        return {
            "stock_id": stock_id.strip(),
            "bids": bids,
            "asks": asks,
            "total_bid_lots": sum(b["volume_lots"] for b in bids),
            "total_ask_lots": sum(a["volume_lots"] for a in asks),
            "provider": self.provider_name,
            "last_updated": _now_iso(),
        }
