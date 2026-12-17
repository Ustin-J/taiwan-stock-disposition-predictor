"""Read-only Yuanta SPARK API Stock Quote & 5-Level Orderbook Provider (Windows x64)."""

from __future__ import annotations

from datetime import date, datetime, time
import logging
import os
from pathlib import Path
import sys
import threading
import time as pytime
from typing import Any, Optional

from backend.services.stock_providers.public_free import (
    TAIPEI_TZ,
    PublicFreeStockProvider,
    _normalize_market,
    _now_iso,
    calc_tw_limit_prices,
    is_tw_market_open,
)

logger = logging.getLogger(__name__)

DEFAULT_YUANTA_SDK_DIR = Path(r"C:\YuantaSparkAPI\YuantaSparkAPI_win-x64_Python")


def is_yuanta_spark_available() -> bool:
    """Return True if running on Windows with Yuanta SDK and .env credentials."""
    if sys.platform != "win32":
        return False
    sdk_dir = Path(os.getenv("YUANTA_SDK_DIR", str(DEFAULT_YUANTA_SDK_DIR)))
    if not sdk_dir.exists():
        return False
    account = os.getenv("YUANTA_ACCOUNT", "").strip()
    password = os.getenv("YUANTA_PASSWORD", "").strip()
    return bool(account and password)


class YuantaSparkStockProvider(PublicFreeStockProvider):
    """Read-only Yuanta SPARK API provider with automatic PublicFreeStockProvider fallback.

    Strictly read-only: never imports or calls any order placement, cancel, or modify APIs.
    """

    MAX_SUBSCRIPTIONS = 150
    IDLE_UNSUBSCRIBE_SEC = 600.0

    def __init__(self) -> None:
        super().__init__()
        self._sdk_dir = Path(os.getenv("YUANTA_SDK_DIR", str(DEFAULT_YUANTA_SDK_DIR)))
        self._account = os.getenv("YUANTA_ACCOUNT", "").strip()
        self._password = os.getenv("YUANTA_PASSWORD", "").strip()
        self._pfx_path = os.getenv("YUANTA_PFX_PATH", "").strip()
        self._pfx_password = os.getenv("YUANTA_PFX_PASSWORD", "").strip()
        self._env_mode = os.getenv("YUANTA_ENV", "PROD").strip().upper()

        self._yk_lock = threading.Lock()
        self._connect_lock = threading.Lock()
        self._connected = False
        self._connecting = False
        self._api: Any = None
        self._dotnet_types: dict[str, Any] = {}

        # Subscription tracking: sid -> {"market": "TWSE"|"TPEX", "last_access": float}
        self._subs: dict[str, dict[str, Any]] = {}
        self._sub_events: dict[str, threading.Event] = {}
        self._batch_event: Optional[threading.Event] = None

        # Live quote state per stock_id for today
        self._yk_date: Optional[str] = None
        self._yk_quotes: dict[str, dict[str, Any]] = {}
        self._yk_orderbooks: dict[str, dict[str, Any]] = {}
        self._yk_ticks: dict[str, dict[str, dict[str, Any]]] = {}  # sid -> {hm: {time, price, volume_lots, pv}}
        self._base_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._list_subs: set[str] = set()

    @property
    def provider_name(self) -> str:
        return "yuanta"

    def _reset_daily_state_if_needed(self, today_iso: str) -> None:
        if self._yk_date != today_iso:
            self._yk_quotes.clear()
            self._yk_orderbooks.clear()
            self._yk_ticks.clear()
            self._yk_date = today_iso

    def _to_yuanta_market(self, market_hint: Optional[str]) -> Any:
        enum_mkt = self._dotnet_types["enumMarketType"]
        if market_hint and market_hint.strip().upper() == "TAIFEX":
            return enum_mkt.TAIFEX
        norm = _normalize_market(market_hint)
        if norm == "TPEX":
            return enum_mkt.TWOTC
        return enum_mkt.TWSE

    @staticmethod
    def _parse_hhmm_from_yuanta_time(t_obj: Any) -> Optional[str]:
        if t_obj is None:
            return None
        try:
            hh = int(getattr(t_obj, "bytHour", getattr(t_obj, "Hour", 0)))
            mm = int(getattr(t_obj, "bytMin", getattr(t_obj, "Minute", 0)))
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return f"{hh:02d}:{mm:02d}"
        except Exception:
            pass
        return None

    @staticmethod
    def _parse_hhmm_from_timestamp(ts_val: Any) -> Optional[str]:
        s = str(ts_val or "").strip()
        if not s:
            return None
        # Handles "09:12:34.123", "09:12:34", "091234123", "2026/12/17 09:12:34"
        if ":" in s:
            parts = s.split()
            t_part = parts[-1]
            hms = t_part.split(":")
            if len(hms) >= 2 and hms[0].isdigit() and hms[1].isdigit():
                return f"{int(hms[0]):02d}:{int(hms[1]):02d}"
        digits = "".join(ch for ch in s if ch.isdigit())
        if len(digits) >= 4:
            hh = int(digits[:2])
            mm = int(digits[2:4])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return f"{hh:02d}:{mm:02d}"
        return None

    @staticmethod
    def _to_float(val: Any) -> Optional[float]:
        if val is None:
            return None
        try:
            f = float(val)
            return round(f, 2) if f > 0 else None
        except Exception:
            return None

    @staticmethod
    def _to_int(val: Any) -> Optional[int]:
        if val is None:
            return None
        try:
            i = int(round(float(val)))
            return i if i >= 0 else None
        except Exception:
            return None

    def _on_response(self, intMark: int, dwIndex: int, strIndex: str, objHandle: Any, objValue: Any) -> None:  # noqa: N803
        try:
            today_iso = datetime.now(TAIPEI_TZ).date().isoformat()
            if intMark == 0:
                return

            if intMark == 1 and strIndex == "Login":
                status = objValue.LoginStatus
                msg_code = str(status.MsgCode)
                cnt = int(status.Count)
                if msg_code in {"0001", "00001"} or cnt > 0:
                    self._login_ok = True
                self._login_event.set()
                return

            if intMark == 1 and strIndex == "GetWatchListAll":
                q_list = getattr(objValue, "QueryWatchList", None)
                if q_list is None:
                    return
                for i in range(int(q_list.Count)):
                    row = q_list[i]
                    sid = str(getattr(row, "StkCode", "")).strip()
                    if not sid:
                        continue
                    with self._yk_lock:
                        self._reset_daily_state_if_needed(today_iso)
                        q = self._yk_quotes.setdefault(sid, {"stock_id": sid, "data_date": today_iso})
                        for src_attr, dst_key in (
                            ("StkName", "name"),
                            ("YstPrice", "prev_close"),
                            ("UpStopPrice", "limit_up"),
                            ("DownStopPrice", "limit_down"),
                            ("OpenPrice", "open"),
                            ("HighPrice", "high"),
                            ("LowPrice", "low"),
                            ("DealPrice", "price"),
                        ):
                            raw_v = getattr(row, src_attr, None)
                            if dst_key == "name":
                                if raw_v:
                                    q["name"] = str(raw_v).strip()
                            else:
                                fv = self._to_float(raw_v)
                                if fv is not None:
                                    q[dst_key] = fv
                        for src_attr, dst_key in (
                            ("TotalVol", "volume_lots"),
                            ("Vol", "trade_volume_lots"),
                            ("TotalOutVol", "total_out_vol"),
                            ("TotalInVol", "total_in_vol"),
                            ("YstVol", "prev_volume"),
                        ):
                            iv = self._to_int(getattr(row, src_attr, None))
                            if iv is not None:
                                q[dst_key] = iv
                        q["last_updated"] = _now_iso()
                        ev = self._sub_events.get(sid)
                        if ev:
                            ev.set()
                if self._batch_event is not None:
                    self._batch_event.set()
                return

            if intMark == 1 and strIndex == "GetStkTickDetail":
                sid = str(getattr(objValue, "StockCode", "")).strip()
                t_list = getattr(objValue, "StickDetailList", None)
                if not sid or t_list is None:
                    return
                buckets: dict[str, dict[str, Any]] = {}
                for i in range(int(t_list.Count)):
                    row = t_list[i]
                    hm = self._parse_hhmm_from_timestamp(getattr(row, "TimeStamp", None))
                    p = self._to_float(getattr(row, "DealPrice", None))
                    v = self._to_int(getattr(row, "DealVol", None)) or 0
                    if not hm or p is None:
                        continue
                    if not sid.upper().startswith("TXF") and (hm < "09:00" or hm > "13:30"):
                        continue
                    b = buckets.setdefault(hm, {"time": hm, "price": p, "volume_lots": 0, "pv": 0.0})
                    b["price"] = p
                    b["volume_lots"] += v
                    b["pv"] += p * v
                if buckets:
                    with self._yk_lock:
                        self._reset_daily_state_if_needed(today_iso)
                        existing = self._yk_ticks.setdefault(sid, {})
                        for hm, b in buckets.items():
                            existing.setdefault(hm, b)
                        ev = self._sub_events.get(sid)
                        if ev:
                            ev.set()
                return

            if intMark == 2 and strIndex == "SubscribeStockTick":
                sid = str(getattr(objValue, "StkCode", "")).strip()
                p = self._to_float(getattr(objValue, "DealPrice", None))
                v = self._to_int(getattr(objValue, "DealVol", None)) or 0
                hm = self._parse_hhmm_from_yuanta_time(getattr(objValue, "Time", None))
                if not sid or p is None:
                    return
                with self._yk_lock:
                    self._reset_daily_state_if_needed(today_iso)
                    q = self._yk_quotes.setdefault(sid, {"stock_id": sid, "data_date": today_iso})
                    q["price"] = p
                    if v > 0:
                        q["trade_volume_lots"] = v
                    q["last_updated"] = _now_iso()
                    is_txf = sid.upper().startswith("TXF")
                    if hm and (is_txf or ("09:00" <= hm <= "13:30")):
                        tb = self._yk_ticks.setdefault(sid, {})
                        b = tb.setdefault(hm, {"time": hm, "price": p, "volume_lots": 0, "pv": 0.0})
                        b["price"] = p
                        b["volume_lots"] += v
                        b["pv"] += p * v
                    ev = self._sub_events.get(sid)
                    if ev:
                        ev.set()
                return

            if intMark == 2 and strIndex == "SubscribeWatchlistAll":
                sid = str(getattr(objValue, "StkCode", "")).strip()
                if not sid:
                    return
                enum_idx = self._dotnet_types["enumQuoteIndexType"]
                if objValue.IndexFlag == enum_idx.IndexFlag29:
                    f29 = objValue.IndexFlag_29
                    p = self._to_float(getattr(f29, "Deal", None))
                    vol = self._to_int(getattr(f29, "Vol", None))
                    tvol = self._to_int(getattr(f29, "TotalVol", None))
                    out_v = self._to_int(getattr(f29, "TotalOutVol", None))
                    in_v = self._to_int(getattr(f29, "TotalInVol", None))
                    with self._yk_lock:
                        self._reset_daily_state_if_needed(today_iso)
                        q = self._yk_quotes.setdefault(sid, {"stock_id": sid, "data_date": today_iso})
                        if p is not None:
                            q["price"] = p
                            if sid.upper().startswith("TXF"):
                                hm_now = datetime.now(TAIPEI_TZ).strftime("%H:%M")
                                tb = self._yk_ticks.setdefault(sid, {})
                                b = tb.setdefault(hm_now, {"time": hm_now, "price": p, "volume_lots": 0, "pv": 0.0})
                                b["price"] = p
                        if vol is not None:
                            q["trade_volume_lots"] = vol
                        if tvol is not None:
                            q["volume_lots"] = tvol
                        if out_v is not None:
                            q["total_out_vol"] = out_v
                        if in_v is not None:
                            q["total_in_vol"] = in_v
                        q["last_updated"] = _now_iso()
                        ev = self._sub_events.get(sid)
                        if ev:
                            ev.set()
                if self._batch_event is not None:
                    self._batch_event.set()
                return

            if intMark == 2 and strIndex == "SubscribeFiveTickA":
                sid = str(getattr(objValue, "StkCode", "")).strip()
                if not sid:
                    return
                enum_ft = self._dotnet_types["enumQuoteFiveTickIndexType"]
                flag = objValue.IndexFlag
                if flag in (enum_ft.IndexFlag50, enum_ft.IndexFlag51):
                    sub = (
                        objValue.IndexFlag_50
                        if flag == enum_ft.IndexFlag50
                        else objValue.IndexFlag_51
                    )
                    bids = []
                    asks = []
                    for i in range(1, 6):
                        bp = self._to_float(getattr(sub, f"BuyPrice{i}", None))
                        bv = self._to_int(getattr(sub, f"BuyVol{i}", None)) or 0
                        if bp is not None:
                            bids.append({"price": bp, "volume_lots": bv})
                        sp = self._to_float(getattr(sub, f"SellPrice{i}", None))
                        sv = self._to_int(getattr(sub, f"SellVol{i}", None)) or 0
                        if sp is not None:
                            asks.append({"price": sp, "volume_lots": sv})
                    with self._yk_lock:
                        self._reset_daily_state_if_needed(today_iso)
                        self._yk_orderbooks[sid] = {
                            "bids": bids,
                            "asks": asks,
                            "last_updated": _now_iso(),
                        }
                        ev = self._sub_events.get(sid)
                        if ev:
                            ev.set()
        except Exception as exc:
            logger.debug("Yuanta _on_response(%s, %s) error: %s", intMark, strIndex, exc)

    def _ensure_connected(self) -> bool:
        if self._connected:
            return True
        if not self._connect_lock.acquire(blocking=False):
            return self._connected
        try:
            if self._connected:
                return True
            if self._connecting:
                return False
            self._connecting = True

            from pythonnet import load

            load("coreclr")
            import clr

            clr.AddReference("System.Collections")
            from System.Collections.Generic import List

            sdk_str = str(self._sdk_dir)
            if sdk_str not in sys.path:
                sys.path.append(sdk_str)
            if sys.platform == "win32":
                os.add_dll_directory(sdk_str)
            clr.AddReference("YuantaSparkAPI")

            # Strictly read-only imports (NO order / cancel / modify classes)
            from YuantaOneAPI import (
                FiveTickA,
                OnResponseEventHandler,
                Quote,
                StockTick,
                WatchlistAll,
                YuantaSparkAPITrader,
                enumEnvironmentMode,
                enumLogType,
                enumMarketType,
                enumQuoteFiveTickIndexType,
                enumQuoteIndexType,
                enumStkTickSelectType,
            )

            self._dotnet_types = {
                "List": List,
                "FiveTickA": FiveTickA,
                "Quote": Quote,
                "StockTick": StockTick,
                "WatchlistAll": WatchlistAll,
                "enumMarketType": enumMarketType,
                "enumQuoteFiveTickIndexType": enumQuoteFiveTickIndexType,
                "enumQuoteIndexType": enumQuoteIndexType,
                "enumStkTickSelectType": enumStkTickSelectType,
            }

            self._login_event = threading.Event()
            self._login_ok = False
            api = YuantaSparkAPITrader()
            self._response_handler = OnResponseEventHandler(self._on_response)
            api.OnResponse += self._response_handler
            api.SetLogType(enumLogType.COMMON)

            mode = (
                enumEnvironmentMode.UAT
                if self._env_mode == "UAT"
                else enumEnvironmentMode.PROD
            )
            api.Open(mode)
            pytime.sleep(3.5)

            if self._pfx_path:
                api.Login(self._pfx_path, self._pfx_password, self._account, self._password)
            else:
                api.Login(self._account, self._password)

            if self._login_event.wait(timeout=15.0) and self._login_ok:
                self._api = api
                self._connected = True
                logger.info("YuantaSparkStockProvider connected & logged in (%s).", self._env_mode)
            else:
                logger.warning("YuantaSparkStockProvider login failed or timed out; falling back to PublicFree.")
                try:
                    api.Close()
                    api.Dispose()
                except Exception:
                    pass
        except Exception as exc:
            logger.warning("YuantaSparkStockProvider init failed (%s); falling back to PublicFree.", exc)
        finally:
            self._connecting = False
            self._connect_lock.release()
        return self._connected

    def _unsubscribe_stock(self, sid: str, market_hint: Optional[str]) -> None:
        if not self._connected or self._api is None:
            return
        try:
            List = self._dotnet_types["List"]
            mkt = self._to_yuanta_market(market_hint)

            t_list = List[self._dotnet_types["StockTick"]]()
            t_item = self._dotnet_types["StockTick"]()
            t_item.MarketType = mkt
            t_item.StockCode = sid
            t_list.Add(t_item)
            self._api.UnSubscribeStockTick(self._account, t_list)

            w_list = List[self._dotnet_types["WatchlistAll"]]()
            w_item = self._dotnet_types["WatchlistAll"]()
            w_item.MarketType = mkt
            w_item.StockCode = sid
            w_list.Add(w_item)
            self._api.UnSubscribeWatchlistAll(self._account, w_list)

            f_list = List[self._dotnet_types["FiveTickA"]]()
            f_item = self._dotnet_types["FiveTickA"]()
            f_item.MarketType = mkt
            f_item.StockCode = sid
            f_list.Add(f_item)
            self._api.UnSubscribeFiveTickA(self._account, f_list)
        except Exception as exc:
            logger.debug("Yuanta unsubscribe %s failed: %s", sid, exc)

    def _ensure_subscribed(self, stock_id: str, market_hint: Optional[str]) -> bool:
        if not self._ensure_connected():
            return False

        sid = stock_id.strip()
        now_m = pytime.monotonic()
        need_subscribe = False
        ev: Optional[threading.Event] = None
        to_evict: list[tuple[str, Optional[str]]] = []

        with self._yk_lock:
            if sid in self._subs:
                self._subs[sid]["last_access"] = now_m
            else:
                # Evict idle subscriptions (>10 min) or oldest if near limit
                for k, meta in list(self._subs.items()):
                    if (now_m - meta["last_access"]) > self.IDLE_UNSUBSCRIBE_SEC:
                        to_evict.append((k, meta["market"]))
                        self._subs.pop(k, None)
                while len(self._subs) >= self.MAX_SUBSCRIPTIONS and self._subs:
                    oldest_sid = min(self._subs.keys(), key=lambda k: self._subs[k]["last_access"])
                    oldest_meta = self._subs.pop(oldest_sid)
                    to_evict.append((oldest_sid, oldest_meta["market"]))

                mkt_norm = (
                    "TAIFEX"
                    if (market_hint and market_hint.strip().upper() == "TAIFEX")
                    else (_normalize_market(market_hint) or "TWSE")
                )
                self._subs[sid] = {"market": mkt_norm, "last_access": now_m}
                ev = threading.Event()
                self._sub_events[sid] = ev
                need_subscribe = True

        for ev_sid, ev_mkt in to_evict:
            self._unsubscribe_stock(ev_sid, ev_mkt)

        if need_subscribe and self._api is not None:
            try:
                List = self._dotnet_types["List"]
                mkt = self._to_yuanta_market(market_hint)

                # 1. Snapshot WatchListAll + Today's Tick Detail backfill
                q_list = List[self._dotnet_types["Quote"]]()
                q_item = self._dotnet_types["Quote"]()
                q_item.MarketType = mkt
                q_item.StockCode = sid
                q_list.Add(q_item)
                self._api.GetWatchListAll(self._account, q_list)

                self._api.GetStkTickDetail(
                    self._account,
                    mkt,
                    sid,
                    self._dotnet_types["enumStkTickSelectType"](1),
                )

                # 2. Subscribe live FiveTickA, WatchlistAll, StockTick
                f_list = List[self._dotnet_types["FiveTickA"]]()
                f_item = self._dotnet_types["FiveTickA"]()
                f_item.MarketType = mkt
                f_item.StockCode = sid
                f_list.Add(f_item)
                self._api.SubscribeFiveTickA(self._account, f_list)

                w_list = List[self._dotnet_types["WatchlistAll"]]()
                w_item = self._dotnet_types["WatchlistAll"]()
                w_item.MarketType = mkt
                w_item.StockCode = sid
                w_list.Add(w_item)
                self._api.SubscribeWatchlistAll(self._account, w_list)

                t_list = List[self._dotnet_types["StockTick"]]()
                t_item = self._dotnet_types["StockTick"]()
                t_item.MarketType = mkt
                t_item.StockCode = sid
                t_list.Add(t_item)
                self._api.SubscribeStockTick(self._account, t_list)

                if ev is not None:
                    ev.wait(timeout=1.2)
                    pytime.sleep(0.35)
            except Exception as exc:
                logger.warning("Yuanta subscribe %s failed: %s", sid, exc)
                return False

        return True

    def ensure_list_subscribed(
        self,
        stock_ids: list[str],
        market_map: Optional[dict[str, str]] = None,
    ) -> None:
        """Subscribe list stocks to SubscribeWatchlistAll (+ initial GetWatchListAll) once."""
        clean_ids = list(dict.fromkeys(sid.strip() for sid in stock_ids if sid and sid.strip()))
        if not clean_ids or not self._ensure_connected() or self._api is None:
            return

        need_sub: list[str] = []
        with self._yk_lock:
            for sid in clean_ids:
                if sid not in self._list_subs and len(self._list_subs) + len(self._subs) < self.MAX_SUBSCRIPTIONS:
                    self._list_subs.add(sid)
                    need_sub.append(sid)

        if not need_sub:
            return

        try:
            List = self._dotnet_types["List"]
            QuoteCls = self._dotnet_types["Quote"]
            WatchCls = self._dotnet_types["WatchlistAll"]

            # 1. Initial snapshot via GetWatchListAll in chunks of 40
            for idx in range(0, len(need_sub), 40):
                chunk = need_sub[idx : idx + 40]
                ev = threading.Event()
                self._batch_event = ev
                q_list = List[QuoteCls]()
                for sid in chunk:
                    item = QuoteCls()
                    item.MarketType = self._to_yuanta_market((market_map or {}).get(sid))
                    item.StockCode = sid
                    q_list.Add(item)
                self._api.GetWatchListAll(self._account, q_list)
                ev.wait(timeout=1.2)
                self._batch_event = None
                if idx + 40 < len(need_sub):
                    pytime.sleep(0.2)

            # 2. Continuous push via SubscribeWatchlistAll (batched in one List)
            w_list = List[WatchCls]()
            for sid in need_sub:
                w_item = WatchCls()
                w_item.MarketType = self._to_yuanta_market((market_map or {}).get(sid))
                w_item.StockCode = sid
                w_list.Add(w_item)
            self._api.SubscribeWatchlistAll(self._account, w_list)
        except Exception as exc:
            logger.warning("Yuanta ensure_list_subscribed failed: %s", exc)

    def get_memory_quotes(self, stock_ids: list[str]) -> list[dict[str, Any]]:
        """Read latest pushed quotes purely from memory (<0.1ms, zero DB/API calls)."""
        from backend.crawler.realtime import estimate_eod_volume

        today_iso = datetime.now(TAIPEI_TZ).date().isoformat()
        out: list[dict[str, Any]] = []
        with self._yk_lock:
            for sid in stock_ids:
                q_snap = self._yk_quotes.get(sid.strip())
                if not q_snap or q_snap.get("price") is None:
                    continue
                price = float(q_snap["price"])
                prev_close = q_snap.get("prev_close")
                change_pct = (
                    round(((price - prev_close) / prev_close) * 100.0, 2)
                    if prev_close and prev_close > 0
                    else 0.0
                )
                vol_lots = int(q_snap.get("volume_lots") or 0)
                out.append(
                    {
                        "stock_id": sid.strip(),
                        "price": price,
                        "open": q_snap.get("open"),
                        "high": q_snap.get("high"),
                        "low": q_snap.get("low"),
                        "prev_close": prev_close,
                        "change_pct": change_pct,
                        "volume_lots": vol_lots,
                        "est_volume_lots": estimate_eod_volume(vol_lots),
                        "limit_up_price": q_snap.get("limit_up"),
                        "limit_down_price": q_snap.get("limit_down"),
                        "quote_date": q_snap.get("data_date") or today_iso,
                        "source": "yuanta",
                    }
                )
        return out

    def get_batch_quotes(
        self,
        stock_ids: list[str],
        market_map: Optional[dict[str, str]] = None,
        timeout: float = 4.0,
    ) -> list[dict[str, Any]]:
        """Fetch realtime quotes in batch via GetWatchListAll (0 subscriptions, <50 calls/10s)."""
        clean_ids = list(dict.fromkeys(sid.strip() for sid in stock_ids if sid and sid.strip()))
        if not clean_ids:
            return []
        if not self._ensure_connected() or self._api is None:
            return []

        from backend.crawler.realtime import estimate_eod_volume

        today_iso = datetime.now(TAIPEI_TZ).date().isoformat()
        now_m = pytime.monotonic()
        need_query: list[str] = []
        with self._yk_lock:
            self._reset_daily_state_if_needed(today_iso)
            for sid in clean_ids:
                q_snap = self._yk_quotes.get(sid)
                # Refresh via GetWatchListAll if missing or not updated in last 10s
                ts_m = q_snap.get("_ts_m", 0.0) if q_snap else 0.0
                if not q_snap or q_snap.get("price") is None or (now_m - ts_m) > 10.0:
                    need_query.append(sid)

        if need_query:
            try:
                List = self._dotnet_types["List"]
                QuoteCls = self._dotnet_types["Quote"]
                chunk_size = 40
                chunks = [
                    need_query[i : i + chunk_size]
                    for i in range(0, len(need_query), chunk_size)
                ]
                for idx, chunk in enumerate(chunks):
                    ev = threading.Event()
                    self._batch_event = ev
                    q_list = List[QuoteCls]()
                    for sid in chunk:
                        item = QuoteCls()
                        item.MarketType = self._to_yuanta_market((market_map or {}).get(sid))
                        item.StockCode = sid
                        q_list.Add(item)
                    self._api.GetWatchListAll(self._account, q_list)
                    ev.wait(timeout=min(1.5, timeout / max(1, len(chunks))))
                    if idx + 1 < len(chunks):
                        pytime.sleep(0.25)
            except Exception as exc:
                logger.warning("Yuanta batch GetWatchListAll failed: %s", exc)
            finally:
                self._batch_event = None

        now_done = pytime.monotonic()
        out: list[dict[str, Any]] = []
        with self._yk_lock:
            for sid in clean_ids:
                q_snap = self._yk_quotes.get(sid)
                if not q_snap or q_snap.get("price") is None:
                    continue
                q_snap["_ts_m"] = now_done
                price = float(q_snap["price"])
                prev_close = q_snap.get("prev_close")
                change_pct = (
                    round(((price - prev_close) / prev_close) * 100.0, 2)
                    if prev_close and prev_close > 0
                    else 0.0
                )
                vol_lots = int(q_snap.get("volume_lots") or 0)
                out.append(
                    {
                        "stock_id": sid,
                        "price": price,
                        "open": q_snap.get("open"),
                        "high": q_snap.get("high"),
                        "low": q_snap.get("low"),
                        "prev_close": prev_close,
                        "change_pct": change_pct,
                        "volume_lots": vol_lots,
                        "est_volume_lots": estimate_eod_volume(vol_lots),
                        "limit_up_price": q_snap.get("limit_up"),
                        "limit_down_price": q_snap.get("limit_down"),
                        "quote_date": q_snap.get("data_date") or today_iso,
                        "source": "yuanta",
                    }
                )
        return out

    def get_stock_intraday(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        sid = stock_id.strip()
        if not self._ensure_subscribed(sid, market_hint):
            return super().get_stock_intraday(sid, market_hint=market_hint)

        today_iso = datetime.now(TAIPEI_TZ).date().isoformat()
        with self._yk_lock:
            q_snap = dict(self._yk_quotes.get(sid) or {})
            ob_snap = dict(self._yk_orderbooks.get(sid) or {})
            tick_map = dict(self._yk_ticks.get(sid) or {})

        # Cache PublicFree base (Yahoo morning curve) for 60s so 1s polling never hits MIS/Yahoo
        now_m = pytime.monotonic()
        with self._yk_lock:
            cached_base = self._base_cache.get(sid)
        if cached_base and (now_m - cached_base[0]) < 60.0:
            base = dict(cached_base[1])
        else:
            base = super().get_stock_intraday(sid, market_hint=market_hint)
            with self._yk_lock:
                self._base_cache[sid] = (now_m, dict(base))

        price = q_snap.get("price") if q_snap.get("price") is not None else base.get("price")
        prev_close = q_snap.get("prev_close") if q_snap.get("prev_close") is not None else base.get("prev_close")
        open_p = q_snap.get("open") if q_snap.get("open") is not None else base.get("open")
        high_p = q_snap.get("high") if q_snap.get("high") is not None else base.get("high")
        low_p = q_snap.get("low") if q_snap.get("low") is not None else base.get("low")
        vol_lots = q_snap.get("volume_lots") if q_snap.get("volume_lots") is not None else base.get("volume_lots")
        trade_vol = q_snap.get("trade_volume_lots") if q_snap.get("trade_volume_lots") is not None else base.get("trade_volume_lots")
        limit_up = q_snap.get("limit_up") if q_snap.get("limit_up") is not None else base.get("limit_up")
        limit_down = q_snap.get("limit_down") if q_snap.get("limit_down") is not None else base.get("limit_down")

        if (limit_up is None or limit_down is None) and prev_close is not None and prev_close > 0:
            calc_up, calc_dn = calc_tw_limit_prices(float(prev_close))
            if limit_up is None:
                limit_up = calc_up
            if limit_down is None:
                limit_down = calc_dn

        bids = ob_snap.get("bids") if ob_snap.get("bids") else base.get("bids") or []
        asks = ob_snap.get("asks") if ob_snap.get("asks") else base.get("asks") or []

        # Merge Yahoo 1m morning history with Yuanta real-time ticks (eliminates Yahoo 20m delay while keeping 09:00+ curve)
        base_points: list[dict[str, Any]] = list(base.get("points") or [])
        points = base_points
        if tick_map:
            first_yk_hm = min(tick_map.keys())
            merged_by_hm: dict[str, dict[str, Any]] = {
                pt["time"]: dict(pt)
                for pt in base_points
                if pt.get("time") and pt["time"] < first_yk_hm
            }
            for hm, b in tick_map.items():
                merged_by_hm[hm] = {
                    "time": hm,
                    "price": round(float(b["price"]), 2),
                    "avg_price": round(float(b["price"]), 2),
                    "volume_lots": int(b["volume_lots"]),
                }
            cum_pv = 0.0
            cum_v = 0
            yk_points: list[dict[str, Any]] = []
            for hm in sorted(merged_by_hm.keys()):
                pt = merged_by_hm[hm]
                p_v = float(pt["price"] or 0.0)
                v_l = int(pt["volume_lots"] or 0)
                cum_pv += p_v * v_l
                cum_v += v_l
                pt["avg_price"] = round(cum_pv / cum_v, 2) if cum_v > 0 else round(p_v, 2)
                yk_points.append(pt)
            if yk_points:
                points = yk_points

        in_vol = q_snap.get("total_in_vol")
        out_vol = q_snap.get("total_out_vol")
        inner_pct: Optional[float] = None
        outer_pct: Optional[float] = None
        if in_vol is not None and out_vol is not None and (in_vol + out_vol) > 0:
            tot_io = in_vol + out_vol
            inner_pct = round((in_vol / tot_io) * 100.0, 1)
            outer_pct = round(100.0 - inner_pct, 1)

        last_point_time = points[-1]["time"] if points else base.get("last_point_time")
        is_delayed = False if tick_map else bool(base.get("is_delayed"))

        return {
            **base,
            "stock_id": sid,
            "name": q_snap.get("name") or base.get("name") or sid,
            "data_date": q_snap.get("data_date") or base.get("data_date") or today_iso,
            "is_market_open": is_tw_market_open(),
            "provider": self.provider_name if (q_snap or ob_snap or tick_map) else base.get("provider", "public"),
            "last_updated": q_snap.get("last_updated") or ob_snap.get("last_updated") or _now_iso(),
            "last_point_time": last_point_time,
            "is_delayed": is_delayed,
            "price": price,
            "open": open_p,
            "high": high_p,
            "low": low_p,
            "prev_close": prev_close,
            "volume_lots": vol_lots,
            "trade_volume_lots": trade_vol,
            "limit_up": limit_up,
            "limit_down": limit_down,
            "inner_pct": inner_pct,
            "outer_pct": outer_pct,
            "points": points,
            "bids": bids,
            "asks": asks,
        }

    def get_stock_orderbook(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        sid = stock_id.strip()
        if self._ensure_subscribed(sid, market_hint):
            with self._yk_lock:
                ob = dict(self._yk_orderbooks.get(sid) or {})
            if ob and (ob.get("bids") or ob.get("asks")):
                bids = ob.get("bids") or []
                asks = ob.get("asks") or []
                return {
                    "stock_id": sid,
                    "bids": bids,
                    "asks": asks,
                    "total_bid_lots": sum(b["volume_lots"] for b in bids),
                    "total_ask_lots": sum(a["volume_lots"] for a in asks),
                    "provider": self.provider_name,
                    "last_updated": ob.get("last_updated") or _now_iso(),
                }
        return super().get_stock_orderbook(sid, market_hint=market_hint)

    @staticmethod
    def get_active_txf_contract(now_tw: Optional[datetime] = None) -> tuple[str, str, bool]:
        """Compute active TAIFEX TXF contract code, session label, and live status.

        Day session (08:45-13:45 Mon-Fri): near-month contract TXF<M><Y> with 3rd-Wednesday rollover.
        Night session (15:00-05:00): continuous night contract TXFPM1.
        """
        dt = now_tw or datetime.now(TAIPEI_TZ)
        y, m = dt.year, dt.month
        first_wed = 1 + (2 - date(y, m, 1).weekday()) % 7
        third_wed = first_wed + 14
        settlement_dt = datetime(y, m, third_wed, 13, 30, tzinfo=TAIPEI_TZ)
        if dt > settlement_dt:
            m += 1
            if m > 12:
                m = 1
                y += 1
        month_code = chr(ord("A") + m - 1)
        day_code = f"TXF{month_code}{str(y)[-1]}"

        hhmm = dt.strftime("%H:%M")
        wd = dt.weekday()
        if wd < 5 and "08:45" <= hhmm <= "13:45":
            return day_code, "日盤即時", True
        if (wd < 5 and hhmm >= "15:00") or (wd in (1, 2, 3, 4, 5) and hhmm <= "05:00"):
            return "TXFPM1", "夜盤即時", True
        if wd < 5 and "13:45" < hhmm < "15:00":
            return day_code, "日盤收盤", False
        return "TXFPM1", "夜盤收盤", False

    def get_taifex_txf_quote(self) -> Optional[dict[str, Any]]:
        """Read-only in-memory TXF quote + sparkline from Yuanta TAIFEX stream."""
        contract_code, session_label, is_live_session = self.get_active_txf_contract()
        if not self._ensure_subscribed(contract_code, "TAIFEX"):
            return None

        with self._yk_lock:
            q = dict(self._yk_quotes.get(contract_code) or {})
            ticks = dict(self._yk_ticks.get(contract_code) or {})

        price = q.get("price") or q.get("prev_close")
        if price is None:
            return None
        price_f = float(price)
        prev_close = float(q.get("prev_close") or price_f or 0.0)
        change = round(price_f - prev_close, 2) if prev_close else 0.0
        change_pct = round(change / prev_close * 100, 2) if prev_close else 0.0

        if contract_code == "TXFPM1":
            ordered_keys = sorted(ticks.keys(), key=lambda hm: (0 if hm >= "15:00" else 1, hm))
        else:
            ordered_keys = sorted(ticks.keys())
        ordered_ticks = [dict(ticks[k]) for k in ordered_keys]
        series_raw = [float(b["price"]) for b in ordered_ticks if b.get("price")]
        # Normalize TAIFEX tick DealPrice if SDK tick stream reports 1/10th scale (e.g. 3878.1 vs 38781.0)
        series: list[float] = []
        for val in series_raw:
            if price_f > 10000 and 0 < val < price_f * 0.25:
                series.append(round(val * 10.0, 2))
            else:
                series.append(round(val, 2))
        if not series and price_f > 0:
            series = [round(prev_close, 2), round(price_f, 2)] if prev_close > 0 else [round(price_f, 2)]
        elif len(series) == 1 and price_f > 0:
            series = [round(prev_close, 2), round(series[0], 2)] if prev_close > 0 else series

        if len(series) > 40:
            step = (len(series) - 1) / 39.0
            sparkline = [round(series[int(round(i * step))], 2) for i in range(40)]
        else:
            sparkline = [round(v, 2) for v in series]

        return {
            "contract_code": contract_code,
            "session_label": session_label,
            "is_live_session": is_live_session,
            "price": round(price_f, 2),
            "prev_close": round(prev_close, 2),
            "change": change,
            "change_pct": change_pct,
            "volume_lots": q.get("volume_lots"),
            "sparkline": sparkline,
            "points": ordered_ticks,
            "last_updated": q.get("last_updated") or _now_iso(),
            "provider": self.provider_name,
        }

    def close(self) -> None:
        """Gracefully unsubscribe and close Yuanta SPARK API connection."""
        with self._yk_lock:
            subs_copy = [(k, v.get("market")) for k, v in self._subs.items()]
            self._subs.clear()
        for sid, mkt in subs_copy:
            self._unsubscribe_stock(sid, mkt)
        if self._api is not None:
            try:
                self._api.LogOut()
                self._api.Close()
                self._api.Dispose()
            except Exception:
                pass
            self._api = None
            self._connected = False
