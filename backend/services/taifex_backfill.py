"""Background cold-start backfill for TAIFEX 1m day & night TXF curves (read-only)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import io
import logging
import re
import threading
import time as pytime
from typing import Any, Optional
import zipfile

import requests

from backend.services.txf_cache import get_txf_session_date, load_txf_slot, save_txf_slot

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))
TAIFEX_30D_PAGE_URL = "https://www.taifex.com.tw/cht/3/dlFutPrevious30DaysSalesData"
TAIFEX_ZIP_BASE_URL = "https://www.taifex.com.tw/file/taifex/Dailydownload/DailydownloadCSV/"
YAHOO_TW_CHART_URL = (
    "https://tw.stock.yahoo.com/_td-stock/api/resource/"
    "FinanceChartService.ApacLibraCharts;autoRefresh={ts};symbols=%5B%22WTX%26%22%5D;type=tick"
)
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/json,application/xhtml+xml,*/*",
}

_BACKFILL_LOCK = threading.Lock()
_BACKFILL_IN_PROGRESS = False
_LAST_BACKFILL_M = 0.0
_BACKFILL_COOLDOWN_SEC = 1800.0  # 30 minutes


def _is_taifex_day_live(now_tw: datetime) -> bool:
    return now_tw.weekday() < 5 and "08:45" <= now_tw.strftime("%H:%M") <= "13:45"


def _is_taifex_night_live(now_tw: datetime) -> bool:
    wd = now_tw.weekday()
    hhmm = now_tw.strftime("%H:%M")
    return (wd < 5 and hhmm >= "15:00") or (wd in (1, 2, 3, 4, 5) and hhmm <= "05:00")


def _decode_csv_text(raw_bytes: bytes) -> str:
    for enc in ("cp950", "big5", "utf-8"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("cp950", errors="replace")


def _parse_taifex_zip_1m(zip_bytes: bytes) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """Parse near-month single-leg TX ticks into 1-minute (day_slot, night_slot)."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")] or zf.namelist()
        if not names:
            return None, None
        raw_text = _decode_csv_text(zf.read(names[0]))

    tx_rows: list[tuple[str, str, str, float]] = []
    months: set[str] = set()
    for idx, line in enumerate(raw_text.splitlines()):
        if idx == 0 or not line.strip():
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5 or parts[1] != "TX":
            continue
        exp = parts[2]
        if "/" in exp or not exp:
            continue
        try:
            price = float(parts[4])
        except ValueError:
            continue
        if price <= 0:
            continue
        t_raw = parts[3].zfill(6)
        if len(t_raw) < 4 or not t_raw[:4].isdigit():
            continue
        months.add(exp)
        tx_rows.append((parts[0], exp, f"{t_raw[:2]}:{t_raw[2:4]}", price))

    if not months or not tx_rows:
        return None, None

    near_month = sorted(months)[0]
    day_pts: dict[str, float] = {}
    night_pts: dict[str, float] = {}
    day_dates: list[str] = []
    night_open_dates: list[str] = []
    night_after_mid_dates: list[str] = []

    for d_raw, exp, hm, price in tx_rows:
        if exp != near_month:
            continue
        d_iso = f"{d_raw[:4]}-{d_raw[4:6]}-{d_raw[6:8]}" if len(d_raw) == 8 else d_raw
        if "08:45" <= hm <= "13:45":
            day_pts[hm] = round(price, 2)
            day_dates.append(d_iso)
        elif hm >= "15:00":
            night_pts[hm] = round(price, 2)
            night_open_dates.append(d_iso)
        elif hm <= "05:00":
            night_pts[hm] = round(price, 2)
            night_after_mid_dates.append(d_iso)

    day_res: Optional[dict[str, Any]] = None
    if len(day_pts) >= 5 and day_dates:
        day_res = {
            "session_date": day_dates[-1],
            "contract_code": f"TX({near_month})",
            "points": day_pts,
        }

    night_res: Optional[dict[str, Any]] = None
    if len(night_pts) >= 5:
        if night_open_dates:
            n_date = night_open_dates[0]
        elif night_after_mid_dates:
            try:
                n_date = (date.fromisoformat(night_after_mid_dates[0]) - timedelta(days=1)).isoformat()
            except Exception:
                n_date = night_after_mid_dates[0]
        else:
            n_date = ""
        if n_date:
            night_res = {
                "session_date": n_date,
                "contract_code": "TXFPM1",
                "points": night_pts,
            }

    return day_res, night_res


def _fetch_yahoo_tw_night_fallback(now_tw: datetime) -> Optional[dict[str, Any]]:
    """Fallback to Yahoo TW WTX& 1-minute night chart when TAIFEX ZIP is unavailable."""
    try:
        url = YAHOO_TW_CHART_URL.format(ts=int(pytime.time()))
        resp = requests.get(url, headers=_HEADERS, timeout=8.0)
        resp.raise_for_status()
        data = resp.json()
        chart = (data[0] or {}).get("chart") or {}
        meta = chart.get("meta") or {}
        timestamps = chart.get("timestamp") or []
        closes = ((chart.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        pts: dict[str, float] = {}
        for ts, c in zip(timestamps, closes):
            if c is None or float(c) <= 0:
                continue
            hm = datetime.fromtimestamp(ts, tz=TAIPEI_TZ).strftime("%H:%M")
            if hm >= "15:00" or hm <= "05:00":
                pts[hm] = round(float(c), 2)
        if len(pts) < 5:
            return None
        prev_close = meta.get("previousClose") or meta.get("chartPreviousClose")
        return {
            "session_date": get_txf_session_date(True, now_tw),
            "contract_code": "TXFPM1",
            "prev_close": float(prev_close) if prev_close else None,
            "points": pts,
        }
    except Exception as exc:
        logger.debug("Yahoo TW WTX& night fallback failed: %s", exc)
        return None


def _run_taifex_backfill() -> None:
    global _BACKFILL_IN_PROGRESS
    try:
        now_tw = datetime.now(TAIPEI_TZ)
        day_live = _is_taifex_day_live(now_tw)
        night_live = _is_taifex_night_live(now_tw)

        cur_day = load_txf_slot("day")
        cur_night = load_txf_slot("night")

        need_day = cur_day is None
        need_night = cur_night is None
        if day_live and cur_day and cur_day.get("session_date") == now_tw.date().isoformat():
            need_day = False
        if night_live and cur_night and cur_night.get("session_date") == get_txf_session_date(True, now_tw):
            need_night = False

        # On closed sessions/weekends, also refresh if cache is empty or older than latest ZIP
        zip_names: list[str] = []
        try:
            r_page = requests.get(TAIFEX_30D_PAGE_URL, headers=_HEADERS, timeout=8.0)
            if r_page.ok:
                zip_names = sorted(set(re.findall(r"Daily_\d{4}_\d{2}_\d{2}\.zip", r_page.text)), reverse=True)
        except Exception as exc:
            logger.debug("TAIFEX 30d page fetch failed: %s", exc)

        if not need_day and not need_night:
            # Check if latest ZIP date is newer than cached slots when closed
            if zip_names and not day_live and not night_live:
                newest_zip_date = zip_names[0].replace("Daily_", "").replace(".zip", "").replace("_", "-")
                if cur_night and str(cur_night.get("session_date") or "") < newest_zip_date:
                    need_night = True
                if cur_day and str(cur_day.get("session_date") or "") < newest_zip_date:
                    need_day = True

        if not need_day and not need_night:
            return

        for zname in zip_names[:3]:
            if not need_day and not need_night:
                break
            try:
                rz = requests.get(TAIFEX_ZIP_BASE_URL + zname, headers=_HEADERS, timeout=15.0)
                if not rz.ok or len(rz.content) < 500:
                    continue
                day_res, night_res = _parse_taifex_zip_1m(rz.content)
                if need_night and night_res:
                    if not night_live or night_res["session_date"] == get_txf_session_date(True, now_tw):
                        save_txf_slot(
                            "night",
                            night_res["session_date"],
                            night_res["contract_code"],
                            night_res["points"],
                            force=True,
                        )
                        need_night = False
                        logger.info(
                            "TAIFEX backfill saved night slot (%s, %d mins) from %s.",
                            night_res["session_date"],
                            len(night_res["points"]),
                            zname,
                        )
                if need_day and day_res:
                    if not day_live or day_res["session_date"] == now_tw.date().isoformat():
                        save_txf_slot(
                            "day",
                            day_res["session_date"],
                            day_res["contract_code"],
                            day_res["points"],
                            force=True,
                        )
                        need_day = False
                        logger.info(
                            "TAIFEX backfill saved day slot (%s, %d mins) from %s.",
                            day_res["session_date"],
                            len(day_res["points"]),
                            zname,
                        )
            except Exception as exc:
                logger.debug("TAIFEX ZIP %s backfill error: %s", zname, exc)

        if need_night and not night_live:
            fb = _fetch_yahoo_tw_night_fallback(now_tw)
            if fb:
                save_txf_slot(
                    "night",
                    fb["session_date"],
                    fb["contract_code"],
                    fb["points"],
                    prev_close=fb.get("prev_close"),
                    force=True,
                )
                logger.info(
                    "TAIFEX night backfill fallback saved via Yahoo TW WTX& (%d mins).",
                    len(fb["points"]),
                )
    except Exception as exc:
        logger.debug("TAIFEX background backfill failed: %s", exc)
    finally:
        with _BACKFILL_LOCK:
            _BACKFILL_IN_PROGRESS = False


def trigger_taifex_backfill_async(*, force: bool = False) -> bool:
    """Non-blocking trigger for background TAIFEX 1m day/night backfill (30m cooldown)."""
    global _BACKFILL_IN_PROGRESS, _LAST_BACKFILL_M
    now_m = pytime.monotonic()
    with _BACKFILL_LOCK:
        if _BACKFILL_IN_PROGRESS:
            return False
        if not force and _LAST_BACKFILL_M > 0 and (now_m - _LAST_BACKFILL_M) < _BACKFILL_COOLDOWN_SEC:
            return False
        _BACKFILL_IN_PROGRESS = True
        _LAST_BACKFILL_M = now_m

    t = threading.Thread(
        target=_run_taifex_backfill,
        daemon=True,
        name="taifex-cold-backfill",
    )
    t.start()
    return True
