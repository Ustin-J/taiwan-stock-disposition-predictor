"""Market data service: overview, intraday, 3-year K-line + chips sync, sectors, global."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timedelta, timezone
import logging
import threading
import time as pytime
from typing import Any, Optional

import requests
from sqlalchemy import func, select
from sqlalchemy.orm import Session
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, parse_number, parse_roc_or_iso_date
from backend.db.models import MarketDailyChips, MarketDailyKline
from backend.services.market_providers import get_market_provider, get_yuanta_provider
from backend.services.market_providers.public_free import YAHOO_CHART_URL, YAHOO_HEADERS

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

TWSE_FMTQIK_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
TWSE_BFI82U_URL = "https://www.twse.com.tw/rwd/zh/fund/BFI82U"
TWSE_MI_MARGN_URL = "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN"
TWSE_TWTB4U_URL = "https://www.twse.com.tw/exchangeReport/TWTB4U"

_SYNC_LOCK = threading.Lock()


def _get_yuanta_txf_if_active() -> dict[str, Any] | None:
    try:
        from backend.services.stock_providers import get_stock_provider

        prov = get_stock_provider()
        if getattr(prov, "provider_name", None) == "yuanta" and hasattr(prov, "get_taifex_txf_quote"):
            return prov.get_taifex_txf_quote()
    except Exception:
        return None
    return None


def get_market_overview() -> dict[str, Any]:
    raw = dict(get_market_provider().get_overview())
    ytxf = _get_yuanta_txf_if_active()
    if ytxf:
        raw["provider"] = "yuanta"
        raw["last_updated"] = ytxf["last_updated"]
        raw["txf"] = {
            "name": "台指近月",
            "price": ytxf["price"],
            "change": ytxf["change"],
            "change_pct": ytxf["change_pct"],
            "prev_close": ytxf["prev_close"],
            "sparkline": ytxf["sparkline"],
            "session_label": ytxf["session_label"],
            "contract_code": ytxf["contract_code"],
        }
    return raw


def get_market_txf_live() -> dict[str, Any]:
    ytxf = _get_yuanta_txf_if_active()
    if ytxf:
        return {
            "provider": "yuanta",
            "last_updated": ytxf["last_updated"],
            "txf": {
                "name": "台指近月",
                "price": ytxf["price"],
                "change": ytxf["change"],
                "change_pct": ytxf["change_pct"],
                "prev_close": ytxf["prev_close"],
                "sparkline": ytxf["sparkline"],
                "session_label": ytxf["session_label"],
                "contract_code": ytxf["contract_code"],
            },
        }
    ov = get_market_provider().get_overview()
    return {
        "provider": ov.get("provider", "public"),
        "last_updated": ov.get("last_updated"),
        "txf": ov.get("txf"),
    }


def get_market_intraday() -> dict[str, Any]:
    from backend.services.txf_cache import load_txf_slot, save_txf_slot

    raw = dict(get_market_provider().get_intraday())
    raw.pop("_mis_price", None)
    raw.pop("_txf_quote", None)
    ytxf = _get_yuanta_txf_if_active()
    if ytxf and ytxf.get("contract_code") != "TXFPM1" and ytxf.get("points"):
        tick_map = {
            p["time"]: p["price"]
            for p in ytxf["points"]
            if p.get("time") and p.get("price") and "08:45" <= str(p["time"]) <= "13:45"
        }
        if tick_map and isinstance(raw.get("points"), list):
            updated_pts = []
            last_p = None
            for pt in raw["points"]:
                pt_copy = dict(pt)
                t = pt_copy.get("time")
                if t in tick_map:
                    last_p = tick_map[t]
                    pt_copy["txf"] = last_p
                elif last_p is not None and pt_copy.get("txf") is None:
                    pt_copy["txf"] = last_p
                updated_pts.append(pt_copy)
            raw["points"] = updated_pts
            if ytxf.get("prev_close"):
                raw["txf_prev_close"] = ytxf["prev_close"]
            if len(tick_map) >= 2 and raw.get("data_date"):
                save_txf_slot(
                    "day",
                    str(raw["data_date"]),
                    str(ytxf.get("contract_code") or "TXF"),
                    tick_map,
                    prev_close=ytxf.get("prev_close"),
                )
    elif isinstance(raw.get("points"), list) and not any(p.get("txf") is not None for p in raw["points"]):
        cached_day = load_txf_slot("day")
        if cached_day and cached_day.get("points"):
            c_date = cached_day.get("session_date")
            r_date = raw.get("data_date")
            if (not raw.get("is_market_open")) or (not r_date) or (c_date == r_date):
                tick_map = {
                    hm: float(val)
                    for hm, val in cached_day["points"].items()
                    if "08:45" <= hm <= "13:45"
                }
                if tick_map:
                    updated_pts = []
                    last_p = None
                    for pt in raw["points"]:
                        pt_copy = dict(pt)
                        t = pt_copy.get("time")
                        if t in tick_map:
                            last_p = tick_map[t]
                            pt_copy["txf"] = last_p
                        elif last_p is not None:
                            pt_copy["txf"] = last_p
                        updated_pts.append(pt_copy)
                    raw["points"] = updated_pts
                    if not raw.get("txf_prev_close") and cached_day.get("prev_close"):
                        raw["txf_prev_close"] = cached_day["prev_close"]
        elif not raw.get("is_market_open"):
            from backend.services.taifex_backfill import trigger_taifex_backfill_async

            trigger_taifex_backfill_async()
    return raw


def get_market_sectors() -> dict[str, Any]:
    return get_market_provider().get_sectors()


def get_market_global() -> dict[str, Any]:
    return get_market_provider().get_global()


def push_market_quote(payload: dict[str, Any]) -> dict[str, Any]:
    return get_yuanta_provider().push_quote(payload)


# ----------------------------------------------------------------------
# Historical K-line & Chips Fetchers
# ----------------------------------------------------------------------
def _fetch_yahoo_twii_daily(range_str: str = "5y") -> list[dict[str, Any]]:
    """Fetch daily OHLCV for ^TWII from Yahoo Finance."""
    try:
        url = YAHOO_CHART_URL.format(symbol="%5ETWII")
        resp = requests.get(
            url,
            params={"interval": "1d", "range": range_str},
            headers=YAHOO_HEADERS,
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
        res = ((data.get("chart") or {}).get("result") or [None])[0]
        if not res:
            return []
        timestamps = res.get("timestamp") or []
        quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []
        today_tw = datetime.now(TAIPEI_TZ).date()

        by_date: dict[date, dict[str, Any]] = {}
        for idx, ts in enumerate(timestamps):
            o = opens[idx] if idx < len(opens) else None
            h = highs[idx] if idx < len(highs) else None
            l = lows[idx] if idx < len(lows) else None
            c = closes[idx] if idx < len(closes) else None
            v = volumes[idx] if idx < len(volumes) else None
            if None in (o, h, l, c):
                continue
            dt = datetime.fromtimestamp(ts, tz=TAIPEI_TZ).date()
            o_f, h_f, l_f, c_f = round(float(o), 2), round(float(h), 2), round(float(l), 2), round(float(c), 2)
            # Filter out Yahoo Taiwan-holiday zero-volume flat bars
            if dt < today_tw and (v is None or float(v) == 0.0) and (o_f == h_f == l_f == c_f):
                continue
            by_date[dt] = {
                "trade_date": dt,
                "open": o_f,
                "high": h_f,
                "low": l_f,
                "close": c_f,
            }
        return [by_date[d] for d in sorted(by_date.keys())]
    except Exception as exc:
        logger.warning("Yahoo ^TWII daily fetch failed: %s", exc)
        return []


def _fetch_fmtqik_month(ym_str: str) -> dict[date, float]:
    """Fetch TWSE FMTQIK monthly table -> {trade_date: volume_billion}."""
    out: dict[date, float] = {}
    try:
        resp = requests.get(
            TWSE_FMTQIK_URL,
            params={"response": "json", "date": f"{ym_str}01"},
            headers=DEFAULT_HEADERS,
            verify=False,
            timeout=8.0,
        )
        resp.raise_for_status()
        d = resp.json()
        for row in d.get("data") or []:
            if len(row) < 3:
                continue
            dt = parse_roc_or_iso_date(row[0])
            amt = parse_number(row[2])
            if dt and amt is not None:
                out[dt] = round(amt / 1e8, 2)
    except Exception as exc:
        logger.debug("FMTQIK month %s failed: %s", ym_str, exc)
    return out


def _month_keys_between(start_dt: date, end_dt: date) -> list[str]:
    keys: list[str] = []
    y, m = start_dt.year, start_dt.month
    while (y, m) <= (end_dt.year, end_dt.month):
        keys.append(f"{y:04d}{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return keys


def _get_json_with_retry(
    url: str,
    params: dict[str, str],
    timeout: float = 8.0,
    retries: int = 3,
) -> Optional[dict[str, Any]]:
    """GET TWSE JSON endpoint with retry/backoff for transient errors and rate limits."""
    for attempt in range(retries):
        try:
            resp = requests.get(
                url,
                params=params,
                headers=DEFAULT_HEADERS,
                verify=False,
                timeout=timeout,
            )
            if resp.status_code in (403, 404):
                return None
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < retries - 1:
                    pytime.sleep(0.4 * (attempt + 1))
                    continue
                return None
            resp.raise_for_status()
            d = resp.json()
            if d.get("stat") != "OK":
                return None
            return d
        except Exception as exc:
            if attempt < retries - 1:
                pytime.sleep(0.4 * (attempt + 1))
                continue
            logger.debug("GET %s %s failed after %d attempts: %s", url, params, retries, exc)
            return None
    return None


def _fetch_bfi82u_for_date(dt: date) -> dict[str, Optional[float]]:
    """Fetch TWSE BFI82U (三大法人買賣超) in 億元 for a single trading date."""
    ymd = dt.strftime("%Y%m%d")
    out: dict[str, Optional[float]] = {}
    d = _get_json_with_retry(TWSE_BFI82U_URL, {"response": "json", "dayDate": ymd})
    if not d:
        return out
    try:
        foreign_main = 0.0
        foreign_dealer = 0.0
        has_foreign = False
        for row in d.get("data") or []:
            if len(row) < 4:
                continue
            unit = str(row[0]).strip()
            net = parse_number(row[3])
            if net is None:
                continue
            val_b = net / 1e8
            if "自營商(自行買賣)" in unit:
                out["dealer_self"] = round(val_b, 2)
            elif "自營商(避險)" in unit:
                out["dealer_hedge"] = round(val_b, 2)
            elif "投信" in unit:
                out["trust"] = round(val_b, 2)
            elif "外資及陸資" in unit:
                foreign_main = val_b
                has_foreign = True
            elif "外資自營商" in unit:
                foreign_dealer = val_b
                has_foreign = True
            elif "合計" in unit:
                out["three_inst_total"] = round(val_b, 2)
        if has_foreign:
            out["foreign"] = round(foreign_main + foreign_dealer, 2)
        if "three_inst_total" not in out and any(
            k in out for k in ("foreign", "trust", "dealer_self", "dealer_hedge")
        ):
            out["three_inst_total"] = round(
                (out.get("foreign") or 0.0)
                + (out.get("trust") or 0.0)
                + (out.get("dealer_self") or 0.0)
                + (out.get("dealer_hedge") or 0.0),
                2,
            )
    except Exception as exc:
        logger.debug("BFI82U %s parse failed: %s", ymd, exc)
    return out


def _fetch_mi_margn_for_date(dt: date) -> dict[str, Optional[float]]:
    """Fetch TWSE MI_MARGN (融資/融券餘額與增減, 券資比) for a single trading date."""
    ymd = dt.strftime("%Y%m%d")
    out: dict[str, Optional[float]] = {}
    d = _get_json_with_retry(TWSE_MI_MARGN_URL, {"response": "json", "date": ymd})
    if not d:
        return out
    try:
        tables = d.get("tables") or []
        if not tables:
            return out
        margin_lots_today: Optional[float] = None
        short_lots_today: Optional[float] = None
        for row in tables[0].get("data") or []:
            if len(row) < 6:
                continue
            label = str(row[0]).strip()
            prev_bal = parse_number(row[4])
            today_bal = parse_number(row[5])
            if today_bal is None:
                continue
            if "融資(交易單位)" in label:
                margin_lots_today = today_bal
            elif "融券(交易單位)" in label:
                short_lots_today = today_bal
                out["short_balance"] = round(today_bal, 0)
                if prev_bal is not None:
                    out["short_change"] = round(today_bal - prev_bal, 0)
            elif "融資金額(仟元)" in label:
                out["margin_balance"] = round(today_bal / 1e5, 2)
                if prev_bal is not None:
                    out["margin_change"] = round((today_bal - prev_bal) / 1e5, 2)
        if short_lots_today is not None and margin_lots_today and margin_lots_today > 0:
            out["short_margin_ratio"] = round(short_lots_today / margin_lots_today * 100, 2)
    except Exception as exc:
        logger.debug("MI_MARGN %s parse failed: %s", ymd, exc)
    return out


def _fetch_twtb4u_for_date(dt: date) -> Optional[float]:
    """Fetch TWSE TWTB4U market-wide day-trade ratio (%) for a single trading date."""
    ymd = dt.strftime("%Y%m%d")
    d = _get_json_with_retry(TWSE_TWTB4U_URL, {"response": "json", "date": ymd})
    if not d:
        return None
    try:
        tables = d.get("tables") or []
        if not tables:
            return None
        rows = tables[0].get("data") or []
        if not rows or len(rows[0]) < 6:
            return None
        buy_pct = parse_number(rows[0][3])
        sell_pct = parse_number(rows[0][5])
        if buy_pct is not None and sell_pct is not None:
            return round((buy_pct + sell_pct) / 2, 2)
        vol_pct = parse_number(rows[0][1])
        return round(vol_pct, 2) if vol_pct is not None else None
    except Exception as exc:
        logger.debug("TWTB4U %s parse failed: %s", ymd, exc)
        return None


def _fetch_chips_for_date(
    dt: date,
    need_bfi: bool = True,
    need_margn: bool = True,
    need_dt: bool = True,
) -> Optional[dict[str, Any]]:
    bfi = _fetch_bfi82u_for_date(dt) if need_bfi else {}
    margn = _fetch_mi_margn_for_date(dt) if need_margn else {}
    dt_ratio = _fetch_twtb4u_for_date(dt) if need_dt else None
    if not bfi and not margn and dt_ratio is None:
        return None
    out: dict[str, Any] = {"trade_date": dt}
    if bfi:
        out["foreign"] = bfi.get("foreign")
        out["trust"] = bfi.get("trust")
        out["dealer_self"] = bfi.get("dealer_self")
        out["dealer_hedge"] = bfi.get("dealer_hedge")
        out["three_inst_total"] = bfi.get("three_inst_total")
    if margn:
        out["margin_balance"] = margn.get("margin_balance")
        out["margin_change"] = margn.get("margin_change")
        out["short_balance"] = margn.get("short_balance")
        out["short_change"] = margn.get("short_change")
        out["short_margin_ratio"] = margn.get("short_margin_ratio")
    if dt_ratio is not None:
        out["day_trade_ratio"] = dt_ratio
    return out


def sync_market_kline_and_chips(
    db: Session,
    lookback_days: int = 1200,
    chips_days: int = 140,
) -> dict[str, int]:
    """Incrementally sync >= 3 years of market K-lines and recent chips into SQLite."""
    with _SYNC_LOCK:
        t0 = pytime.monotonic()
        today_tw = datetime.now(TAIPEI_TZ).date()

        # 1. Sync K-lines from Yahoo ^TWII + TWSE FMTQIK volume
        existing_kline_count = db.scalar(select(func.count(MarketDailyKline.id))) or 0
        latest_kline_date = db.scalar(select(func.max(MarketDailyKline.trade_date)))

        range_str = "5y" if existing_kline_count < 700 else "3mo"
        yahoo_bars = _fetch_yahoo_twii_daily(range_str=range_str)
        if not yahoo_bars:
            return {"kline_upserted": 0, "chips_upserted": 0}

        cutoff_date = today_tw - timedelta(days=int(lookback_days * 1.5))
        yahoo_bars = [b for b in yahoo_bars if b["trade_date"] >= cutoff_date]

        # Determine which months of FMTQIK volume we need
        if existing_kline_count < 700 or latest_kline_date is None:
            fmt_start = yahoo_bars[0]["trade_date"]
        else:
            fmt_start = max(yahoo_bars[0]["trade_date"], latest_kline_date - timedelta(days=35))
        month_keys = _month_keys_between(fmt_start, today_tw)

        fmt_volumes: dict[date, float] = {}
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="mkt-fmtqik") as pool:
            futs = [pool.submit(_fetch_fmtqik_month, ym) for ym in month_keys]
            for fut in as_completed(futs):
                fmt_volumes.update(fut.result())

        existing_klines = {
            row.trade_date: row
            for row in db.scalars(
                select(MarketDailyKline).where(
                    MarketDailyKline.trade_date >= yahoo_bars[0]["trade_date"]
                )
            ).all()
        }

        kline_upserted = 0
        for bar in yahoo_bars:
            td = bar["trade_date"]
            vol_b = fmt_volumes.get(td)
            existing = existing_klines.get(td)
            if existing is None:
                db.add(
                    MarketDailyKline(
                        trade_date=td,
                        open=bar["open"],
                        high=bar["high"],
                        low=bar["low"],
                        close=bar["close"],
                        volume_billion=vol_b if vol_b is not None else 0.0,
                    )
                )
                kline_upserted += 1
            else:
                changed = False
                for fld in ("open", "high", "low", "close"):
                    if abs(getattr(existing, fld) - bar[fld]) > 1e-6:
                        setattr(existing, fld, bar[fld])
                        changed = True
                if vol_b is not None and abs((existing.volume_billion or 0.0) - vol_b) > 1e-6:
                    existing.volume_billion = vol_b
                    changed = True
                if changed:
                    kline_upserted += 1

        db.commit()

        # 2. Incrementally sync chips for recent trading days
        all_kline_dates = list(
            db.scalars(
                select(MarketDailyKline.trade_date)
                .order_by(MarketDailyKline.trade_date.desc())
                .limit(chips_days)
            ).all()
        )
        existing_chips = {
            row.trade_date: row
            for row in db.scalars(
                select(MarketDailyChips).where(
                    MarketDailyChips.trade_date.in_(all_kline_dates)
                )
            ).all()
        }

        # Sync any missing dates or partial NULL gaps, plus re-check latest 2 dates
        target_specs: list[tuple[date, bool, bool, bool]] = []
        for idx, d in enumerate(all_kline_dates):
            row = existing_chips.get(d)
            if row is None:
                target_specs.append((d, True, True, True))
            else:
                need_bfi = (row.foreign is None) or (idx < 2)
                need_margn = (
                    (row.margin_balance is None)
                    or (row.short_margin_ratio is None)
                    or (idx < 2)
                )
                need_dt = (row.day_trade_ratio is None) or (idx < 2)
                if need_bfi or need_margn or need_dt:
                    target_specs.append((d, need_bfi, need_margn, need_dt))

        chips_upserted = 0
        if target_specs:
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="mkt-chips") as pool:
                futs = {
                    pool.submit(_fetch_chips_for_date, d, nb, nm, nd): d
                    for d, nb, nm, nd in target_specs
                }
                for fut in as_completed(futs):
                    res = fut.result()
                    if not res:
                        continue
                    td = res["trade_date"]
                    row = existing_chips.get(td)
                    if row is None:
                        db.add(MarketDailyChips(**res))
                        chips_upserted += 1
                    else:
                        for k, v in res.items():
                            if k != "trade_date" and v is not None:
                                setattr(row, k, v)
                        chips_upserted += 1
            db.commit()

        logger.info(
            "Market K-line/chips sync completed in %.2fs (kline=%d, chips=%d)",
            pytime.monotonic() - t0,
            kline_upserted,
            chips_upserted,
        )
        return {"kline_upserted": kline_upserted, "chips_upserted": chips_upserted}


# ----------------------------------------------------------------------
# K-line Query & Period Aggregation
# ----------------------------------------------------------------------
def _aggregate_bars(
    items: list[dict[str, Any]], period: str
) -> list[dict[str, Any]]:
    if period == "day":
        return items
    grouped: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        dt = date.fromisoformat(it["date"])
        if period == "week":
            iso_y, iso_w, _ = dt.isocalendar()
            key = f"{iso_y}-W{iso_w:02d}"
        else:
            key = f"{dt.year:04d}-{dt.month:02d}"
        grouped.setdefault(key, []).append(it)

    out: list[dict[str, Any]] = []
    for key in sorted(grouped.keys()):
        grp = grouped[key]
        last = grp[-1]
        sum_fields = ("volume_billion", "foreign", "trust", "dealer_self", "dealer_hedge", "three_inst_total")
        agg: dict[str, Any] = {
            "timestamp": last["timestamp"],
            "date": last["date"],
            "open": grp[0]["open"],
            "high": max(x["high"] for x in grp),
            "low": min(x["low"] for x in grp),
            "close": last["close"],
            "volume_billion": round(sum(x["volume_billion"] for x in grp), 2),
        }
        for fld in sum_fields[1:]:
            vals = [x[fld] for x in grp if x.get(fld) is not None]
            agg[fld] = round(sum(vals), 2) if vals else None
        for fld in (
            "foreign_cum",
            "trust_cum",
            "dealer_self_cum",
            "dealer_hedge_cum",
            "three_inst_cum",
            "margin_balance",
            "margin_change",
            "short_balance",
            "short_change",
            "short_margin_ratio",
            "day_trade_ratio",
        ):
            agg[fld] = last.get(fld)
        out.append(agg)
    return out


def get_market_kline(
    db: Session,
    period: str = "day",
    limit: int = 800,
) -> dict[str, Any]:
    count = db.scalar(select(func.count(MarketDailyKline.id))) or 0
    chips_count = db.scalar(select(func.count(MarketDailyChips.id))) or 0
    if count < 250 or chips_count < 60:
        sync_market_kline_and_chips(db, lookback_days=1200, chips_days=120)

    fetch_limit = limit if period == "day" else min(limit * 22, 2000)
    kline_rows = list(
        db.scalars(
            select(MarketDailyKline)
            .order_by(MarketDailyKline.trade_date.desc())
            .limit(fetch_limit)
        ).all()
    )
    kline_rows.reverse()

    if not kline_rows:
        return {
            "data_date": datetime.now(TAIPEI_TZ).date().isoformat(),
            "total": 0,
            "items": [],
        }

    min_date = kline_rows[0].trade_date
    chips_map = {
        c.trade_date: c
        for c in db.scalars(
            select(MarketDailyChips).where(MarketDailyChips.trade_date >= min_date)
        ).all()
    }

    items: list[dict[str, Any]] = []
    for k in kline_rows:
        c = chips_map.get(k.trade_date)
        ts_ms = int(datetime.combine(k.trade_date, time(0, 0), tzinfo=TAIPEI_TZ).timestamp() * 1000)
        items.append(
            {
                "timestamp": ts_ms,
                "date": k.trade_date.isoformat(),
                "open": k.open,
                "high": k.high,
                "low": k.low,
                "close": k.close,
                "volume_billion": round(k.volume_billion or 0.0, 2),
                "foreign": c.foreign if c else None,
                "trust": c.trust if c else None,
                "dealer_self": c.dealer_self if c else None,
                "dealer_hedge": c.dealer_hedge if c else None,
                "three_inst_total": c.three_inst_total if c else None,
                "foreign_cum": None,
                "trust_cum": None,
                "dealer_self_cum": None,
                "dealer_hedge_cum": None,
                "three_inst_cum": None,
                "margin_balance": c.margin_balance if c else None,
                "margin_change": c.margin_change if c else None,
                "short_balance": c.short_balance if c else None,
                "short_change": c.short_change if c else None,
                "short_margin_ratio": c.short_margin_ratio if c else None,
                "day_trade_ratio": c.day_trade_ratio if c else None,
            }
        )

    # Merge today's live intraday bar as last candle when market is open or newer
    try:
        intraday = get_market_intraday()
        rt_date_str = intraday.get("data_date")
        pts = intraday.get("points") or []
        info = intraday.get("info") or {}
        taiex_vals = [p["taiex"] for p in pts if p.get("taiex") is not None]
        if rt_date_str and taiex_vals:
            rt_date = date.fromisoformat(rt_date_str)
            rt_open = info.get("open") or taiex_vals[0]
            rt_high = info.get("high") or max(taiex_vals)
            rt_low = info.get("low") or min(taiex_vals)
            rt_close = taiex_vals[-1]
            rt_vol = info.get("volume_billion")
            last_db_date = date.fromisoformat(items[-1]["date"])
            if rt_date > last_db_date:
                ts_ms = int(datetime.combine(rt_date, time(0, 0), tzinfo=TAIPEI_TZ).timestamp() * 1000)
                items.append(
                    {
                        "timestamp": ts_ms,
                        "date": rt_date_str,
                        "open": round(float(rt_open), 2),
                        "high": round(float(rt_high), 2),
                        "low": round(float(rt_low), 2),
                        "close": round(float(rt_close), 2),
                        "volume_billion": round(float(rt_vol), 2) if rt_vol is not None else 0.0,
                        "foreign": None,
                        "trust": None,
                        "dealer_self": None,
                        "dealer_hedge": None,
                        "three_inst_total": None,
                        "foreign_cum": None,
                        "trust_cum": None,
                        "dealer_self_cum": None,
                        "dealer_hedge_cum": None,
                        "three_inst_cum": None,
                        "margin_balance": None,
                        "margin_change": None,
                        "short_balance": None,
                        "short_change": None,
                        "short_margin_ratio": None,
                        "day_trade_ratio": None,
                    }
                )
            elif rt_date == last_db_date and intraday.get("is_market_open"):
                items[-1]["open"] = round(float(rt_open), 2)
                items[-1]["high"] = round(float(rt_high), 2)
                items[-1]["low"] = round(float(rt_low), 2)
                items[-1]["close"] = round(float(rt_close), 2)
                if rt_vol is not None:
                    items[-1]["volume_billion"] = round(float(rt_vol), 2)
    except Exception as exc:
        logger.debug("Live intraday merge into kline skipped: %s", exc)

    # Compute cumulative institutional sums
    cum = {
        "foreign": 0.0,
        "trust": 0.0,
        "dealer_self": 0.0,
        "dealer_hedge": 0.0,
        "three_inst_total": 0.0,
    }
    started = False
    for it in items:
        if any(it.get(k) is not None for k in cum):
            started = True
        if started:
            for k in cum:
                if it.get(k) is not None:
                    cum[k] += float(it[k])
            it["foreign_cum"] = round(cum["foreign"], 2)
            it["trust_cum"] = round(cum["trust"], 2)
            it["dealer_self_cum"] = round(cum["dealer_self"], 2)
            it["dealer_hedge_cum"] = round(cum["dealer_hedge"], 2)
            it["three_inst_cum"] = round(cum["three_inst_total"], 2)

    if period in ("week", "month"):
        items = _aggregate_bars(items, period)[-limit:]
    else:
        items = items[-limit:]

    return {
        "data_date": items[-1]["date"] if items else datetime.now(TAIPEI_TZ).date().isoformat(),
        "total": len(items),
        "items": items,
    }
