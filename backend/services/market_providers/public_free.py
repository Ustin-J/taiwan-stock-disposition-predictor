"""Public free market quote provider (TWSE MIS, TWSE Open/RWD, TAIFEX MIS, Yahoo Finance)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timedelta, timezone
import logging
import re
import threading
import time as pytime
from typing import Any, Optional

import requests
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, parse_int, parse_number, parse_roc_or_iso_date
from backend.services.market_providers.base import BaseMarketQuoteProvider

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

TWSE_MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
TWSE_MI_INDEX_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
TWSE_BFIAMU_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/BFIAMU"
TWSE_FMTQIK_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
TWSE_MI_5MINS_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_5MINS"
TAIFEX_QUOTE_URL = "https://mis.taifex.com.tw/futures/api/getQuoteList"
TAIFEX_CHART_1M_URL = "https://mis.taifex.com.tw/futures/api/getChartData1M"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

YAHOO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}

# Exact 32 TWSE sectors: (code, display_name, mis_code, twse_bfiamu_name)
SECTORS_32: list[tuple[str, str, Optional[str], str]] = [
    ("TWB28", "金融保險", "t17", "金融保險類指數"),
    ("TWB11", "水泥工業", "t01", "水泥類指數"),
    ("TWB12", "食品工業", "t02", "食品類指數"),
    ("TWB13", "塑膠工業", "t03", "塑膠類指數"),
    ("TWB14", "紡織纖維", "t04", "紡織纖維類指數"),
    ("TWB15", "電機機械", "t05", "電機機械類指數"),
    ("TWB16", "電器電纜", "t06", "電器電纜類指數"),
    ("TWB18", "玻璃陶瓷", "t08", "玻璃陶瓷類指數"),
    ("TWB19", "造紙工業", "t09", "造紙類指數"),
    ("TWB20", "鋼鐵工業", "t10", "鋼鐵類指數"),
    ("TWB21", "橡膠工業", "t11", "橡膠類指數"),
    ("TWB22", "汽車工業", "t12", "汽車類指數"),
    ("TWB25", "建材營建", "t14", "建材營造類指數"),
    ("TWB26", "航運業", "t15", "航運業類指數"),
    ("TWB27", "觀光餐旅", "t16", "觀光餐旅類指數"),
    ("TWB29", "貿易百貨", "t18", "貿易百貨類指數"),
    ("TWB30", "化學工業", "t21", "化學類指數"),
    ("TWB31", "生技醫療", "t22", "生技醫療類指數"),
    ("TWB32", "油電燃氣", "t23", "油電燃氣類指數"),
    ("TWB33", "電子–半導體", "t24", "半導體類指數"),
    ("TWB34", "電子–電腦及週邊設備", "t25", "電腦及週邊設備類指數"),
    ("TWB35", "電子–光電", "t26", "光電類指數"),
    ("TWB36", "電子–通信網路", "t27", "通信網路類指數"),
    ("TWB37", "電子–電子零組件", "t28", "電子零組件類指數"),
    ("TWB38", "電子–電子通路", "t29", "電子通路類指數"),
    ("TWB39", "電子–資訊服務", "t30", "資訊服務類指數"),
    ("TWB40", "電子–其他電子", "t31", "其他電子類指數"),
    ("TWB41", "綠能環保", None, "綠能環保類指數"),
    ("TWB42", "數位雲端", None, "數位雲端類指數"),
    ("TWB43", "運動休閒", None, "運動休閒類指數"),
    ("TWB44", "居家生活", None, "居家生活類指數"),
    ("TWB99", "其他", "t20", "其他類指數"),
]

# Exact 14 global symbols: (country, code, yahoo_symbol, name, is_future)
GLOBAL_SYMBOLS_14: list[tuple[str, str, str, str, bool]] = [
    ("US", "#DJI.USA", "^DJI", "道瓊工業指數", False),
    ("US", "#IXIC.USA", "^IXIC", "那斯達克指數", False),
    ("US", "#GSPC.USA", "^GSPC", "S&P 500", False),
    ("US", "#SOXX.USA", "^SOX", "費城半導體", False),
    ("US", "MYMF1.USA", "YM=F", "小道瓊期貨", True),
    ("US", "MNQF1.USA", "NQ=F", "小那斯達克期貨", True),
    ("JP", "#N225.JPN", "^N225", "日經 225", False),
    ("KR", "#KS11.KOR", "^KS11", "韓國 KOSPI", False),
    ("HK", "#HSI.HKG", "^HSI", "恆生指數", False),
    ("CN", "#SSEC.CHN", "000001.SS", "上海綜合", False),
    ("CN", "#SZSC1.CHN", "399106.SZ", "深圳綜合", False),
    ("CN", "399001.SZ.CHN", "399001.SZ", "深圳成份", False),
    ("DE", "#GDAXI.DEU", "^GDAXI", "德國 DAX", False),
    ("FR", "#FCHI.FRA", "^FCHI", "法國 CAC 40", False),
]


def is_tw_market_open(now: Optional[datetime] = None) -> bool:
    """Return True during Taiwan cash equity regular trading hours (09:00-13:30 Mon-Fri)."""
    current = (now or datetime.now(TAIPEI_TZ)).astimezone(TAIPEI_TZ)
    if current.weekday() >= 5:
        return False
    return time(9, 0) <= current.time() <= time(13, 30)


def _now_iso() -> str:
    return datetime.now(TAIPEI_TZ).isoformat(timespec="seconds")


def _downsample(values: list[float], max_points: int = 40) -> list[float]:
    if len(values) <= max_points:
        return values
    step = (len(values) - 1) / (max_points - 1)
    return [values[int(round(i * step))] for i in range(max_points)]


def _parse_count_and_limit(cell: str) -> tuple[Optional[int], Optional[int]]:
    """Parse '199(12)' -> (199, 12)."""
    if not cell:
        return None, None
    m = re.match(r"^\s*([\d,]+)\s*(?:\(\s*([\d,]+)\s*\))?", str(cell))
    if not m:
        return None, None
    cnt = parse_int(m.group(1))
    lim = parse_int(m.group(2)) if m.group(2) is not None else 0
    return cnt, lim


class PublicFreeMarketProvider(BaseMarketQuoteProvider):
    """Default free public market data provider with in-memory TTL caches."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._overview_cache: Optional[tuple[float, dict[str, Any]]] = None
        self._intraday_cache: Optional[tuple[float, dict[str, Any]]] = None
        self._sectors_cache: Optional[tuple[float, dict[str, Any]]] = None
        self._global_cache: Optional[tuple[float, dict[str, Any]]] = None
        self._global_symbol_fallback: dict[str, dict[str, Any]] = {}
        self._mi_ms_cache: Optional[tuple[float, dict[str, Any]]] = None
        self._fmtqik_cache: Optional[tuple[float, list[dict[str, Any]]]] = None
        # Intraday tick buffer keyed by YYYY-MM-DD -> {"taiex": {HH:MM: val}, "txf": {HH:MM: val}}
        self._tick_buffer: dict[str, dict[str, dict[str, float]]] = {}

    @property
    def provider_name(self) -> str:
        return "public"

    # ------------------------------------------------------------------
    # Low-level fetchers
    # ------------------------------------------------------------------
    def _fetch_twse_mis(self, channels: list[str]) -> list[dict[str, Any]]:
        try:
            resp = requests.get(
                TWSE_MIS_URL,
                params={"ex_ch": "|".join(channels), "json": "1", "delay": "0"},
                headers=DEFAULT_HEADERS,
                verify=False,
                timeout=6.0,
            )
            resp.raise_for_status()
            payload = resp.json()
            return payload.get("msgArray") or []
        except Exception as exc:
            logger.debug("TWSE MIS fetch failed: %s", exc)
            return []

    def _fetch_taifex_txf(self) -> Optional[dict[str, Any]]:
        try:
            resp = requests.post(
                TAIFEX_QUOTE_URL,
                json={
                    "MarketType": "0",
                    "SymbolType": "F",
                    "KindID": "1",
                    "CID": "TXF",
                    "ExpireMonth": "",
                    "RowSize": "全部",
                    "PageNo": "",
                    "SortColumn": "",
                    "AscDesc": "A",
                },
                headers={
                    "User-Agent": DEFAULT_HEADERS["User-Agent"],
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "application/json",
                },
                timeout=6.0,
            )
            resp.raise_for_status()
            data = resp.json()
            quotes = (data.get("RtData") or {}).get("QuoteList") or []
            for q in quotes:
                sid = str(q.get("SymbolID") or "")
                if sid and sid != "TXF-S" and not sid.endswith("-S"):
                    price = parse_number(q.get("CLastPrice"))
                    ref_price = parse_number(q.get("CRefPrice"))
                    if price is not None and ref_price is not None:
                        return {
                            "symbol_id": sid,
                            "name": "台指近月",
                            "price": price,
                            "prev_close": ref_price,
                            "change": round(price - ref_price, 2),
                            "change_pct": round((price - ref_price) / ref_price * 100, 2) if ref_price else 0.0,
                            "open": parse_number(q.get("COpenPrice")),
                            "high": parse_number(q.get("CHighPrice")),
                            "low": parse_number(q.get("CLowPrice")),
                            "date": str(q.get("CDate") or ""),
                            "time": str(q.get("CTime") or ""),
                        }
        except Exception as exc:
            logger.debug("TAIFEX TXF fetch failed: %s", exc)
        return None

    def _fetch_taifex_txf_1m(self, symbol_id: str) -> dict[str, float]:
        """Fetch 1-minute TXF intraday closes (08:45~13:45) from TAIFEX getChartData1M."""
        out: dict[str, float] = {}
        if not symbol_id:
            return out
        try:
            resp = requests.post(
                TAIFEX_CHART_1M_URL,
                json={"SymbolID": symbol_id},
                headers={
                    "User-Agent": DEFAULT_HEADERS["User-Agent"],
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "application/json",
                },
                timeout=6.0,
            )
            resp.raise_for_status()
            data = resp.json()
            ticks = (data.get("RtData") or {}).get("Ticks") or []
            for row in ticks:
                if not isinstance(row, list) or len(row) < 5:
                    continue
                t_str = str(row[0] or "").strip()
                close_p = parse_number(row[4])
                if len(t_str) >= 4 and close_p is not None and close_p > 0:
                    hm = f"{t_str[:2]}:{t_str[2:4]}"
                    if "08:45" <= hm <= "13:45":
                        out[hm] = round(float(close_p), 2)
        except Exception as exc:
            logger.debug("TAIFEX getChartData1M (%s) failed: %s", symbol_id, exc)
        return out

    def _fetch_twse_mi_5mins(
        self, target_date: str
    ) -> tuple[dict[str, float], Optional[float], Optional[float]]:
        """Fetch TWSE MI_5MINS -> (per_minute_vol_billion, bid_lots_10k, ask_lots_10k)."""
        vol_by_min: dict[str, float] = {}
        bid_10k: Optional[float] = None
        ask_10k: Optional[float] = None
        try:
            ymd = target_date.replace("-", "")
            resp = requests.get(
                TWSE_MI_5MINS_URL,
                params={"response": "json", "date": ymd},
                headers={**DEFAULT_HEADERS, "Referer": "https://www.twse.com.tw/"},
                verify=False,
                timeout=8.0,
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("stat") != "OK":
                return vol_by_min, bid_10k, ask_10k
            rows = data.get("data") or []
            cum_by_min: dict[str, float] = {}
            last_bid: Optional[float] = None
            last_ask: Optional[float] = None
            for row in rows:
                if not isinstance(row, list) or len(row) < 8:
                    continue
                t_raw = str(row[0] or "").strip()
                if len(t_raw) < 5:
                    continue
                hm = t_raw[:5]
                cum_amt_m = parse_number(row[7])  # 百萬元
                if cum_amt_m is not None:
                    cum_by_min[hm] = float(cum_amt_m) / 100.0  # 億元
                b_lots = parse_number(row[2])
                a_lots = parse_number(row[4])
                if b_lots is not None:
                    last_bid = round(float(b_lots) / 10000.0, 2)
                if a_lots is not None:
                    last_ask = round(float(a_lots) / 10000.0, 2)

            prev_cum = 0.0
            for hm in sorted(cum_by_min.keys()):
                cur = cum_by_min[hm]
                delta = max(0.0, cur - prev_cum)
                vol_by_min[hm] = round(delta, 2)
                prev_cum = max(prev_cum, cur)
            bid_10k = last_bid
            ask_10k = last_ask
        except Exception as exc:
            logger.debug("TWSE MI_5MINS (%s) failed: %s", target_date, exc)
        return vol_by_min, bid_10k, ask_10k

    def _fetch_twse_chart_ohlc(self) -> tuple[dict[str, float], dict[str, float], Optional[float]]:
        """Fetch live TWSE MIS 1-minute TAIEX & turnover (億元) from getChartOhlc.jsp."""
        taiex_map: dict[str, float] = {}
        vol_map: dict[str, float] = {}
        try:
            resp = requests.get(
                "https://mis.twse.com.tw/stock/api/getChartOhlc.jsp",
                params={"ex": "tse", "ch": "t00.tw"},
                headers=DEFAULT_HEADERS,
                timeout=6.0,
            )
            resp.raise_for_status()
            arr = resp.json().get("ohlcArray") or []
            for item in arr:
                c_val = parse_number(item.get("c"))
                s_val = parse_number(item.get("s"))
                t_raw = item.get("t")
                if t_raw is None:
                    continue
                try:
                    ts_sec = int(float(t_raw)) * 100
                    dt = datetime.fromtimestamp(ts_sec, tz=TAIPEI_TZ)
                    hm = dt.strftime("%H:%M")
                except Exception:
                    continue
                if hm < "09:00" or hm > "13:30":
                    continue
                if c_val is not None and c_val > 0:
                    taiex_map[hm] = round(float(c_val), 2)
                if s_val is not None and s_val >= 0:
                    vol_map[hm] = round(vol_map.get(hm, 0.0) + float(s_val) / 100.0, 2)
            total_b = round(sum(vol_map.values()), 2) if vol_map else None
            return taiex_map, vol_map, total_b
        except Exception as exc:
            logger.debug("TWSE getChartOhlc failed: %s", exc)
            return {}, {}, None

    def _fetch_yahoo_twii_1m(self) -> Optional[dict[str, Any]]:
        try:
            url = YAHOO_CHART_URL.format(symbol="%5ETWII")
            resp = requests.get(
                url,
                params={"interval": "1m", "range": "5d"},
                headers=YAHOO_HEADERS,
                timeout=8.0,
            )
            resp.raise_for_status()
            data = resp.json()
            results = (data.get("chart") or {}).get("result") or []
            if not results:
                return None
            res = results[0]
            meta = res.get("meta") or {}
            timestamps = res.get("timestamp") or []
            quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
            closes = quote.get("close") or []
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            volumes = quote.get("volume") or []

            # Group by Taipei date and pick the latest trading date
            by_day: dict[str, list[dict[str, Any]]] = {}
            for idx, ts in enumerate(timestamps):
                c = closes[idx] if idx < len(closes) else None
                if c is None:
                    continue
                dt = datetime.fromtimestamp(ts, tz=TAIPEI_TZ)
                day_str = dt.date().isoformat()
                hm = dt.strftime("%H:%M")
                by_day.setdefault(day_str, []).append(
                    {
                        "time": hm,
                        "open": float(opens[idx]) if idx < len(opens) and opens[idx] is not None else float(c),
                        "high": float(highs[idx]) if idx < len(highs) and highs[idx] is not None else float(c),
                        "low": float(lows[idx]) if idx < len(lows) and lows[idx] is not None else float(c),
                        "close": float(c),
                        "volume": float(volumes[idx]) if idx < len(volumes) and volumes[idx] is not None else 0.0,
                    }
                )

            if not by_day:
                return None
            latest_day = max(by_day.keys())
            bars = by_day[latest_day]

            # Previous close from previous day's last bar or meta
            sorted_days = sorted(by_day.keys())
            prev_close = None
            if len(sorted_days) >= 2:
                prev_bars = by_day[sorted_days[-2]]
                if prev_bars:
                    prev_close = prev_bars[-1]["close"]
            if prev_close is None:
                prev_close = parse_number(meta.get("previousClose")) or parse_number(meta.get("chartPreviousClose"))

            return {
                "date": latest_day,
                "bars": bars,
                "prev_close": prev_close,
                "regular_price": parse_number(meta.get("regularMarketPrice")),
            }
        except Exception as exc:
            logger.debug("Yahoo ^TWII 1m fetch failed: %s", exc)
            return None

    def _fetch_mi_index_ms(self) -> dict[str, Any]:
        now_m = pytime.monotonic()
        if self._mi_ms_cache and (now_m - self._mi_ms_cache[0]) < 60.0:
            return self._mi_ms_cache[1]
        out: dict[str, Any] = {}
        try:
            resp = requests.get(
                TWSE_MI_INDEX_URL,
                params={"response": "json", "type": "MS"},
                headers=DEFAULT_HEADERS,
                verify=False,
                timeout=8.0,
            )
            resp.raise_for_status()
            data = resp.json()
            raw_date = parse_roc_or_iso_date(data.get("date"))
            if raw_date:
                out["date"] = raw_date.isoformat()
            for tb in data.get("tables") or []:
                title = str(tb.get("title") or "")
                rows = tb.get("data") or []
                if "大盤統計資訊" in title:
                    for row in rows:
                        if row and "總計" in str(row[0]):
                            amt = parse_number(row[1])
                            if amt is not None:
                                out["volume_billion"] = round(amt / 1e8, 2)
                    if "volume_billion" not in out:
                        # Sum 一般股票 + ETF + 存託憑證 etc.
                        total_amt = 0.0
                        for row in rows:
                            if len(row) >= 2:
                                v = parse_number(row[1])
                                if v is not None:
                                    total_amt += v
                        if total_amt > 0:
                            out["volume_billion"] = round(total_amt / 1e8, 2)
                elif "漲跌證券數合計" in title:
                    for row in rows:
                        if len(row) >= 3:
                            label = str(row[0])
                            stock_cell = str(row[2])
                            if "上漲" in label:
                                up, lim_up = _parse_count_and_limit(stock_cell)
                                out["up_count"] = up
                                out["limit_up_count"] = lim_up
                            elif "下跌" in label:
                                dn, lim_dn = _parse_count_and_limit(stock_cell)
                                out["down_count"] = dn
                                out["limit_down_count"] = lim_dn
            if out:
                self._mi_ms_cache = (now_m, out)
        except Exception as exc:
            logger.debug("TWSE MI_INDEX MS fetch failed: %s", exc)
        return out

    def _fetch_fmtqik_recent(self) -> list[dict[str, Any]]:
        now_m = pytime.monotonic()
        if self._fmtqik_cache and (now_m - self._fmtqik_cache[0]) < 300.0:
            return self._fmtqik_cache[1]
        rows_out: list[dict[str, Any]] = []
        try:
            resp = requests.get(
                TWSE_FMTQIK_URL,
                params={"response": "json"},
                headers=DEFAULT_HEADERS,
                verify=False,
                timeout=8.0,
            )
            resp.raise_for_status()
            data = resp.json()
            for row in data.get("data") or []:
                if len(row) < 5:
                    continue
                dt = parse_roc_or_iso_date(row[0])
                amt = parse_number(row[2])
                close = parse_number(row[4])
                if dt and amt is not None:
                    rows_out.append(
                        {
                            "date": dt.isoformat(),
                            "volume_billion": round(amt / 1e8, 2),
                            "close": close,
                        }
                    )
            if rows_out:
                self._fmtqik_cache = (now_m, rows_out)
        except Exception as exc:
            logger.debug("TWSE FMTQIK fetch failed: %s", exc)
        return rows_out

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------
    def get_intraday(self) -> dict[str, Any]:
        market_open = is_tw_market_open()
        ttl = 12.0 if market_open else 45.0
        now_m = pytime.monotonic()
        with self._lock:
            if self._intraday_cache and (now_m - self._intraday_cache[0]) < ttl:
                return self._intraday_cache[1]

        with ThreadPoolExecutor(max_workers=5, thread_name_prefix="mkt-intraday") as pool:
            f_mis = pool.submit(self._fetch_twse_mis, ["tse_t00.tw"])
            f_yahoo = pool.submit(self._fetch_yahoo_twii_1m)
            f_txf = pool.submit(self._fetch_taifex_txf)
            f_ms = pool.submit(self._fetch_mi_index_ms)
            f_fmt = pool.submit(self._fetch_fmtqik_recent)

            mis_arr = f_mis.result()
            yahoo_1m = f_yahoo.result()
            txf_quote = f_txf.result()
            mi_ms = f_ms.result()
            fmt_rows = f_fmt.result()

        mis_t00 = mis_arr[0] if mis_arr else {}
        mis_date_obj = parse_roc_or_iso_date(mis_t00.get("d"))
        mis_date = mis_date_obj.isoformat() if mis_date_obj else None

        # Determine canonical data_date
        data_date = (
            mis_date
            or (yahoo_1m["date"] if yahoo_1m else None)
            or mi_ms.get("date")
            or (fmt_rows[-1]["date"] if fmt_rows else datetime.now(TAIPEI_TZ).date().isoformat())
        )

        # Extract TAIEX summary from MIS + Yahoo fallback
        mis_price = parse_number(mis_t00.get("z"))
        mis_prev = parse_number(mis_t00.get("y"))
        mis_open = parse_number(mis_t00.get("o"))
        mis_high = parse_number(mis_t00.get("h"))
        mis_low = parse_number(mis_t00.get("l"))

        yahoo_bars = yahoo_1m["bars"] if (yahoo_1m and yahoo_1m["date"] == data_date) else (
            yahoo_1m["bars"] if yahoo_1m and not mis_date else []
        )
        if not yahoo_bars and yahoo_1m:
            yahoo_bars = yahoo_1m["bars"]

        prev_close = mis_prev or (yahoo_1m["prev_close"] if yahoo_1m else None) or 0.0
        if not prev_close and fmt_rows:
            prev_close = fmt_rows[-1].get("close") or 0.0

        txf_prev_close = (txf_quote["prev_close"] if txf_quote else None) or prev_close or 0.0

        # Volume billion: FMTQIK / MI_INDEX MS (only if same date)
        today_vol_billion: Optional[float] = None
        if mi_ms.get("date") == data_date and mi_ms.get("volume_billion") is not None:
            today_vol_billion = mi_ms["volume_billion"]
        elif fmt_rows and fmt_rows[-1]["date"] == data_date:
            today_vol_billion = fmt_rows[-1]["volume_billion"]

        prev_vol_billion: Optional[float] = None
        if fmt_rows:
            for r in reversed(fmt_rows):
                if r["date"] < data_date:
                    prev_vol_billion = r["volume_billion"]
                    break

        # Fetch TXF 1m chart, TWSE MI_5MINS, and live TWSE getChartOhlc in parallel
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="mkt-intraday-extra") as extra_pool:
            f_txf_1m = (
                extra_pool.submit(self._fetch_taifex_txf_1m, str(txf_quote["symbol_id"]))
                if txf_quote and txf_quote.get("symbol_id")
                else None
            )
            f_mi5 = extra_pool.submit(self._fetch_twse_mi_5mins, data_date)
            f_ohlc = extra_pool.submit(self._fetch_twse_chart_ohlc)
            txf_1m_map = f_txf_1m.result() if f_txf_1m else {}
            mi5_vol_map, mi5_bid_10k, mi5_ask_10k = f_mi5.result()
            ohlc_taiex_map, ohlc_vol_map, ohlc_total_vol_b = f_ohlc.result()

        if today_vol_billion is None and ohlc_total_vol_b is not None:
            today_vol_billion = ohlc_total_vol_b
        eff_vol_map = mi5_vol_map if mi5_vol_map else ohlc_vol_map

        # Record live ticks into per-day buffer
        now_hm = datetime.now(TAIPEI_TZ).strftime("%H:%M")
        with self._lock:
            day_buf = self._tick_buffer.setdefault(data_date, {"taiex": {}, "txf": {}})
            if ohlc_taiex_map:
                day_buf["taiex"].update(ohlc_taiex_map)
            if market_open and mis_price is not None:
                day_buf["taiex"][now_hm] = mis_price
            if txf_1m_map:
                day_buf["txf"].update(txf_1m_map)
            if txf_quote and txf_quote.get("price") is not None:
                hm_txf = now_hm
                t_raw = str(txf_quote.get("time") or "")
                if len(t_raw) >= 4:
                    hm_txf = f"{t_raw[:2]}:{t_raw[2:4]}"
                day_buf["txf"][hm_txf] = float(txf_quote["price"])
            taiex_ticks = dict(day_buf["taiex"])
            txf_ticks = dict(day_buf["txf"])

        from backend.services.txf_cache import load_txf_slot, save_txf_slot

        day_txf_pts = {k: v for k, v in txf_ticks.items() if "08:45" <= k <= "13:45"}
        if len(day_txf_pts) >= 2:
            save_txf_slot(
                "day",
                data_date,
                str((txf_quote or {}).get("symbol_id") or "TXF"),
                day_txf_pts,
                prev_close=txf_prev_close,
            )
        else:
            cached_day = load_txf_slot("day")
            if cached_day and cached_day.get("points") and (not market_open or cached_day.get("session_date") == data_date):
                for hm, val in cached_day["points"].items():
                    if "08:45" <= hm <= "13:45":
                        txf_ticks.setdefault(hm, float(val))
                if not txf_prev_close and cached_day.get("prev_close"):
                    txf_prev_close = float(cached_day["prev_close"])

        # Build merged points map keyed by HH:MM
        pts_map: dict[str, dict[str, Any]] = {}
        total_yahoo_vol = sum(b["volume"] for b in yahoo_bars) if yahoo_bars else 0.0

        for b in yahoo_bars:
            hm = b["time"]
            vol_b: Optional[float] = eff_vol_map.get(hm)
            if vol_b is None and not eff_vol_map and today_vol_billion is not None and total_yahoo_vol > 0:
                vol_b = round(today_vol_billion * (b["volume"] / total_yahoo_vol), 2)
            pts_map[hm] = {
                "time": hm,
                "taiex": round(b["close"], 2),
                "txf": txf_ticks.get(hm),
                "volume_billion": vol_b,
            }

        for hm, val in taiex_ticks.items():
            if hm not in pts_map:
                pts_map[hm] = {
                    "time": hm,
                    "taiex": round(val, 2),
                    "txf": txf_ticks.get(hm),
                    "volume_billion": eff_vol_map.get(hm),
                }
            else:
                pts_map[hm]["taiex"] = round(val, 2)

        for hm, val in txf_ticks.items():
            if hm not in pts_map:
                pts_map[hm] = {
                    "time": hm,
                    "taiex": None,
                    "txf": round(val, 2),
                    "volume_billion": eff_vol_map.get(hm),
                }
            else:
                pts_map[hm]["txf"] = round(val, 2)

        for hm, v_val in eff_vol_map.items():
            if hm in pts_map and pts_map[hm].get("volume_billion") is None:
                pts_map[hm]["volume_billion"] = v_val

        # Ensure latest point reflects MIS & TXF latest price and compute VWAP avg_price
        sorted_times = sorted(pts_map.keys())
        points: list[dict[str, Any]] = []
        running_pv = 0.0
        running_vol = 0.0
        running_sum = 0.0
        running_cnt = 0
        for hm in sorted_times:
            row = pts_map[hm]
            tx = row["taiex"]
            vb = row["volume_billion"]
            if tx is not None:
                running_sum += tx
                running_cnt += 1
                if vb is not None and vb > 0:
                    running_pv += tx * vb
                    running_vol += vb
            if running_vol > 0:
                avg_p = round(running_pv / running_vol, 2)
            elif running_cnt > 0:
                avg_p = round(running_sum / running_cnt, 2)
            else:
                avg_p = None
            points.append(
                {
                    "time": hm,
                    "taiex": tx,
                    "avg_price": avg_p,
                    "txf": row["txf"],
                    "volume_billion": vb,
                }
            )

        # Derive open / high / low from MIS or Yahoo bars
        open_p = mis_open or (yahoo_bars[0]["open"] if yahoo_bars else None)
        high_p = mis_high or (max(b["high"] for b in yahoo_bars) if yahoo_bars else None)
        low_p = mis_low or (min(b["low"] for b in yahoo_bars) if yahoo_bars else None)

        info = {
            "open": round(open_p, 2) if open_p is not None else None,
            "prev_close": round(prev_close, 2) if prev_close else None,
            "high": round(high_p, 2) if high_p is not None else None,
            "low": round(low_p, 2) if low_p is not None else None,
            "up_count": mi_ms.get("up_count") if mi_ms.get("date") == data_date else None,
            "limit_up_count": mi_ms.get("limit_up_count") if mi_ms.get("date") == data_date else None,
            "down_count": mi_ms.get("down_count") if mi_ms.get("date") == data_date else None,
            "limit_down_count": mi_ms.get("limit_down_count") if mi_ms.get("date") == data_date else None,
            "volume_billion": today_vol_billion,
            "prev_volume_billion": prev_vol_billion,
            "bid_lots_10k": mi5_bid_10k,
            "ask_lots_10k": mi5_ask_10k,
        }

        result = {
            "data_date": data_date,
            "is_market_open": market_open,
            "last_updated": _now_iso(),
            "prev_close": round(prev_close, 2),
            "txf_prev_close": round(txf_prev_close, 2),
            "points": points,
            "info": info,
            # Internal helper metadata for overview
            "_mis_price": mis_price,
            "_txf_quote": txf_quote,
        }

        with self._lock:
            self._intraday_cache = (now_m, result)
        return result

    def get_overview(self) -> dict[str, Any]:
        market_open = is_tw_market_open()
        ttl = 12.0 if market_open else 45.0
        now_m = pytime.monotonic()
        with self._lock:
            if self._overview_cache and (now_m - self._overview_cache[0]) < ttl:
                return self._overview_cache[1]

        intraday = self.get_intraday()
        pts = intraday.get("points") or []
        taiex_series = [p["taiex"] for p in pts if p.get("taiex") is not None]
        txf_series = [p["txf"] for p in pts if p.get("txf") is not None]

        taiex_prev = float(intraday.get("prev_close") or 0.0)
        taiex_price = (
            float(intraday["_mis_price"])
            if intraday.get("_mis_price") is not None
            else (float(taiex_series[-1]) if taiex_series else taiex_prev)
        )
        taiex_chg = round(taiex_price - taiex_prev, 2) if taiex_prev else 0.0
        taiex_pct = round(taiex_chg / taiex_prev * 100, 2) if taiex_prev else 0.0

        txf_q = intraday.get("_txf_quote")
        txf_prev = float(intraday.get("txf_prev_close") or taiex_prev or 0.0)
        if txf_q and txf_q.get("price") is not None:
            txf_price = float(txf_q["price"])
            txf_prev = float(txf_q.get("prev_close") or txf_prev)
            txf_chg = round(txf_price - txf_prev, 2) if txf_prev else 0.0
            txf_pct = round(txf_chg / txf_prev * 100, 2) if txf_prev else 0.0
        else:
            txf_price = float(txf_series[-1]) if txf_series else taiex_price
            txf_chg = round(txf_price - txf_prev, 2) if txf_prev else 0.0
            txf_pct = round(txf_chg / txf_prev * 100, 2) if txf_prev else 0.0

        if not txf_series and not market_open:
            from backend.services.txf_cache import load_txf_slot
            from backend.services.taifex_backfill import trigger_taifex_backfill_async

            cached_night = load_txf_slot("night")
            if cached_night and cached_night.get("points"):
                ordered_hms = sorted(
                    cached_night["points"].keys(),
                    key=lambda hm: (0 if hm >= "15:00" else 1, hm),
                )
                txf_series = [float(cached_night["points"][hm]) for hm in ordered_hms]
                if txf_series:
                    txf_price = txf_series[-1]
                    if cached_night.get("prev_close"):
                        txf_prev = float(cached_night["prev_close"])
                    txf_chg = round(txf_price - txf_prev, 2) if txf_prev else 0.0
                    txf_pct = round(txf_chg / txf_prev * 100, 2) if txf_prev else 0.0
            else:
                trigger_taifex_backfill_async()

        result = {
            "data_date": intraday["data_date"],
            "is_market_open": intraday["is_market_open"],
            "provider": self.provider_name,
            "last_updated": _now_iso(),
            "taiex": {
                "name": "加權指數",
                "price": round(taiex_price, 2),
                "change": taiex_chg,
                "change_pct": taiex_pct,
                "prev_close": round(taiex_prev, 2),
                "sparkline": _downsample(taiex_series, 40),
            },
            "txf": {
                "name": "台指近月",
                "price": round(txf_price, 2),
                "change": txf_chg,
                "change_pct": txf_pct,
                "prev_close": round(txf_prev, 2),
                "sparkline": _downsample(txf_series, 100),
            },
        }
        with self._lock:
            self._overview_cache = (now_m, result)
        return result

    def get_sectors(self) -> dict[str, Any]:
        market_open = is_tw_market_open()
        ttl = 15.0 if market_open else 60.0
        now_m = pytime.monotonic()
        with self._lock:
            if self._sectors_cache and (now_m - self._sectors_cache[0]) < ttl:
                return self._sectors_cache[1]

        mis_channels = [f"tse_{mis}.tw" for _, _, mis, _ in SECTORS_32 if mis]

        def _fetch_bfiamu() -> tuple[Optional[str], dict[str, float]]:
            out: dict[str, float] = {}
            dt_str: Optional[str] = None
            try:
                resp = requests.get(
                    TWSE_BFIAMU_URL,
                    params={"response": "json"},
                    headers=DEFAULT_HEADERS,
                    verify=False,
                    timeout=8.0,
                )
                resp.raise_for_status()
                d = resp.json()
                dt = parse_roc_or_iso_date(d.get("date"))
                if dt:
                    dt_str = dt.isoformat()
                for row in d.get("data") or []:
                    if len(row) >= 3:
                        nm = str(row[0]).strip()
                        amt = parse_number(row[2])
                        if amt is not None:
                            out[nm] = round(amt / 1e8, 2)
            except Exception as exc:
                logger.debug("BFIAMU fetch failed: %s", exc)
            return dt_str, out

        def _fetch_mi_ind() -> tuple[Optional[str], dict[str, float]]:
            out: dict[str, float] = {}
            dt_str: Optional[str] = None
            try:
                resp = requests.get(
                    TWSE_MI_INDEX_URL,
                    params={"response": "json", "type": "IND"},
                    headers=DEFAULT_HEADERS,
                    verify=False,
                    timeout=8.0,
                )
                resp.raise_for_status()
                d = resp.json()
                dt = parse_roc_or_iso_date(d.get("date"))
                if dt:
                    dt_str = dt.isoformat()
                for tb in d.get("tables") or []:
                    for row in tb.get("data") or []:
                        if len(row) >= 5:
                            nm = str(row[0]).strip()
                            pct = parse_number(row[4])
                            if pct is not None:
                                out[nm] = round(pct, 2)
            except Exception as exc:
                logger.debug("MI_INDEX IND fetch failed: %s", exc)
            return dt_str, out

        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="mkt-sectors") as pool:
            f_mis = pool.submit(self._fetch_twse_mis, mis_channels)
            f_bfi = pool.submit(_fetch_bfiamu)
            f_ind = pool.submit(_fetch_mi_ind)

            mis_rows = f_mis.result()
            bfi_date, bfi_amounts = f_bfi.result()
            ind_date, ind_pcts = f_ind.result()

        mis_pcts: dict[str, float] = {}
        mis_date: Optional[str] = None
        for m in mis_rows:
            code = str(m.get("c") or "")
            z = parse_number(m.get("z"))
            y = parse_number(m.get("y"))
            if not mis_date:
                d_obj = parse_roc_or_iso_date(m.get("d"))
                if d_obj:
                    mis_date = d_obj.isoformat()
            if code and z is not None and y and y > 0:
                mis_pcts[code] = round((z - y) / y * 100, 2)

        total_amount = sum(bfi_amounts.get(twse_nm, 0.0) for _, _, _, twse_nm in SECTORS_32)
        items: list[dict[str, Any]] = []
        for code, name, mis_code, twse_nm in SECTORS_32:
            chg_pct = 0.0
            if mis_code and mis_code in mis_pcts:
                chg_pct = mis_pcts[mis_code]
            elif twse_nm in ind_pcts:
                chg_pct = ind_pcts[twse_nm]

            amt_b = bfi_amounts.get(twse_nm, 0.0)
            weight_pct = round(amt_b / total_amount * 100, 2) if total_amount > 0 else 0.0
            items.append(
                {
                    "code": code,
                    "name": name,
                    "change_pct": chg_pct,
                    "amount_billion": amt_b,
                    "weight_pct": weight_pct,
                }
            )

        data_date = mis_date or ind_date or bfi_date or datetime.now(TAIPEI_TZ).date().isoformat()
        result = {
            "data_date": data_date,
            "is_market_open": market_open,
            "last_updated": _now_iso(),
            "items": items,
        }
        with self._lock:
            self._sectors_cache = (now_m, result)
        return result

    def get_global(self) -> dict[str, Any]:
        now_m = pytime.monotonic()
        with self._lock:
            if self._global_cache and (now_m - self._global_cache[0]) < 30.0:
                return self._global_cache[1]

        def _fetch_one(spec: tuple[str, str, str, str, bool]) -> dict[str, Any]:
            country, code, yahoo_sym, name, is_future = spec
            try:
                url = YAHOO_CHART_URL.format(symbol=yahoo_sym)
                resp = requests.get(
                    url,
                    params={"interval": "1d", "range": "5d"},
                    headers=YAHOO_HEADERS,
                    timeout=6.0,
                )
                resp.raise_for_status()
                data = resp.json()
                res = ((data.get("chart") or {}).get("result") or [None])[0]
                if not res:
                    raise ValueError("empty chart result")
                meta = res.get("meta") or {}
                price = parse_number(meta.get("regularMarketPrice"))
                prev_close = parse_number(meta.get("chartPreviousClose")) or parse_number(
                    meta.get("previousClose")
                )
                closes = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
                valid_closes = [float(c) for c in closes if c is not None]
                if price is None and valid_closes:
                    price = valid_closes[-1]
                if len(valid_closes) >= 2:
                    # Prefer previous trading bar's close when range=5d
                    prev_close = valid_closes[-2]
                if price is None or prev_close is None or prev_close == 0:
                    raise ValueError("missing price/prev_close")
                chg = round(price - prev_close, 2)
                chg_pct = round(chg / prev_close * 100, 2)
                item = {
                    "country": country,
                    "code": code,
                    "yahoo_symbol": yahoo_sym,
                    "name": name,
                    "is_future": is_future,
                    "price": round(price, 2),
                    "change": chg,
                    "change_pct": chg_pct,
                    "market_state": str(meta.get("marketState") or "CLOSED"),
                }
                self._global_symbol_fallback[code] = item
                return item
            except Exception as exc:
                logger.debug("Global symbol %s (%s) fetch failed: %s", code, yahoo_sym, exc)
                if code in self._global_symbol_fallback:
                    return self._global_symbol_fallback[code]
                return {
                    "country": country,
                    "code": code,
                    "yahoo_symbol": yahoo_sym,
                    "name": name,
                    "is_future": is_future,
                    "price": 0.0,
                    "change": 0.0,
                    "change_pct": 0.0,
                    "market_state": "UNAVAILABLE",
                }

        items_by_code: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=8, thread_name_prefix="mkt-global") as pool:
            futs = {pool.submit(_fetch_one, spec): spec[1] for spec in GLOBAL_SYMBOLS_14}
            for fut in as_completed(futs):
                code = futs[fut]
                items_by_code[code] = fut.result()

        ordered_items = [items_by_code[spec[1]] for spec in GLOBAL_SYMBOLS_14]
        result = {
            "last_updated": _now_iso(),
            "items": ordered_items,
        }
        with self._lock:
            self._global_cache = (now_m, result)
        return result
