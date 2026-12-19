"""Read-only Yuanta SPARK API Stock Quote & 5-Level Orderbook Provider (Windows x64)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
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
        self._disp_subs: set[str] = set()
        self._txf_backfill_started: set[str] = set()
        self._txf_backfill_events: dict[str, threading.Event] = {}
        self._txf_backfill_lock = threading.Lock()

        # Silence watchdog & auto-recovery state (non-blocking)
        self._connected_since_m: float = 0.0
        self._last_global_push_m: float = 0.0
        self._last_push_m: dict[str, float] = {}
        self._last_soft_heal_m: float = 0.0
        self._last_reconnect_m: float = 0.0
        self._reconnect_failures: int = 0
        self._auth_circuit_broken: bool = False
        self._recovery_in_progress: bool = False
        self._recovery_lock = threading.Lock()

    @staticmethod
    def is_taifex_night_session(dt: Optional[datetime] = None) -> bool:
        """Return True during TAIFEX night session (Mon-Fri 15:00-23:59, Tue-Sat 00:00-05:00)."""
        cur = dt or datetime.now(TAIPEI_TZ)
        wd = cur.weekday()
        hhmm = cur.strftime("%H:%M")
        return (wd < 5 and hhmm >= "15:00") or (wd in (1, 2, 3, 4, 5) and hhmm <= "05:00")

    @staticmethod
    def is_taifex_day_session(dt: Optional[datetime] = None) -> bool:
        """Return True during TAIFEX day session (Mon-Fri 08:45-13:45)."""
        cur = dt or datetime.now(TAIPEI_TZ)
        wd = cur.weekday()
        hhmm = cur.strftime("%H:%M")
        return wd < 5 and "08:45" <= hhmm <= "13:45"

    @staticmethod
    def is_twse_spot_session(dt: Optional[datetime] = None) -> bool:
        """Return True during TWSE/TPEx spot session (Mon-Fri 09:00-13:30)."""
        cur = dt or datetime.now(TAIPEI_TZ)
        wd = cur.weekday()
        hhmm = cur.strftime("%H:%M")
        return wd < 5 and "09:00" <= hhmm <= "13:30"

    @classmethod
    def is_active_trading_session(
        cls,
        contract_or_sid: Optional[str] = None,
        dt: Optional[datetime] = None,
    ) -> bool:
        """Check whether the given symbol (or any market) is currently in a live trading session."""
        if contract_or_sid:
            code = contract_or_sid.strip().upper()
            if code == "TXFPM1":
                return cls.is_taifex_night_session(dt)
            if code.startswith("TXF"):
                return cls.is_taifex_day_session(dt)
            return cls.is_twse_spot_session(dt)
        return (
            cls.is_taifex_night_session(dt)
            or cls.is_taifex_day_session(dt)
            or cls.is_twse_spot_session(dt)
        )

    def _sanitize_sys_msg(self, raw_text: Any) -> str:
        """Mask account/password/cert strings before logging system messages."""
        txt = str(raw_text or "").strip().replace("\r", " ").replace("\n", " ")
        for secret in (self._account, self._password, self._pfx_password, self._pfx_path):
            if secret and secret in txt:
                txt = txt.replace(secret, "***")
        return txt[:200]

    def _mark_push_received(self, sid: str, now_m: Optional[float] = None) -> None:
        ts = now_m if now_m is not None else pytime.monotonic()
        self._last_push_m[sid] = ts
        self._last_global_push_m = ts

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
    def _parse_hms_from_yuanta_time(t_obj: Any, today_iso: str) -> Optional[str]:
        if t_obj is None:
            return None
        try:
            hh = int(getattr(t_obj, "bytHour", getattr(t_obj, "Hour", 0)))
            mm = int(getattr(t_obj, "bytMin", getattr(t_obj, "Minute", 0)))
            ss = int(getattr(t_obj, "bytSec", getattr(t_obj, "Second", 0)))
            if 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59:
                return f"{today_iso}T{hh:02d}:{mm:02d}:{ss:02d}+08:00"
        except Exception:
            pass
        return None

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
                hh = int(hms[0])
                mm = int(hms[1])
                if "下午" in s and hh < 12:
                    hh += 12
                elif "上午" in s and hh == 12:
                    hh = 0
                if 0 <= hh <= 23 and 0 <= mm <= 59:
                    return f"{hh:02d}:{mm:02d}"
        digits = "".join(ch for ch in s if ch.isdigit())
        if len(digits) >= 4:
            hh = int(digits[:2])
            mm = int(digits[2:4])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return f"{hh:02d}:{mm:02d}"
        return None

    @staticmethod
    def _is_valid_session_hm(sid: str, hm: str) -> bool:
        up = sid.upper()
        if up == "TXFPM1":
            return hm >= "15:00" or hm <= "05:00"
        if up.startswith("TXF"):
            return "08:45" <= hm <= "13:45"
        return "09:00" <= hm <= "13:30"

    @staticmethod
    def _normalize_txf_price(sid: str, p: float) -> float:
        if sid.upper().startswith("TXF") and 0 < p < 10000:
            return round(p * 10.0, 2)
        return round(p, 2)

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
                msg_parts = []
                if objValue is not None:
                    for attr in ("MsgCode", "MsgContent", "Msg", "Message"):
                        val = getattr(objValue, attr, None)
                        if val:
                            msg_parts.append(f"{attr}={val}")
                raw_summary = " ".join(msg_parts) if msg_parts else (str(objValue) if objValue is not None else "")
                summary = self._sanitize_sys_msg(raw_summary)
                logger.warning("Yuanta system notice (intMark=0, idx=%s): %s", strIndex, summary or "empty")
                low = f"{strIndex} {summary}".lower()
                if any(k in low for k in ("disconnect", "timeout", "closed", "socket", "eof", "斷線", "逾時", "登出", "中斷")):
                    self._connected = False
                    if self.is_active_trading_session():
                        self._trigger_recovery(force_reconnect=True, sid=None, reason="intMark0_disconnect")
                return

            if intMark == 1 and strIndex == "Login":
                status = objValue.LoginStatus
                msg_code = str(getattr(status, "MsgCode", ""))
                cnt = int(getattr(status, "Count", 0))
                msg_text = self._sanitize_sys_msg(getattr(status, "MsgContent", getattr(status, "Msg", "")))
                if msg_code in {"0001", "00001"} or cnt > 0:
                    self._login_ok = True
                    self._auth_circuit_broken = False
                else:
                    auth_err = any(
                        k in f"{msg_code} {msg_text}".lower()
                        for k in ("密碼", "憑證", "帳號", "鎖定", "password", "cert", "pfx", "auth")
                    )
                    if auth_err:
                        self._auth_circuit_broken = True
                        logger.error(
                            "Yuanta login auth failure (code=%s, msg=%s); circuit-breaker tripped to prevent lockout.",
                            msg_code,
                            msg_text,
                        )
                    else:
                        logger.warning("Yuanta login rejected (code=%s, msg=%s).", msg_code, msg_text)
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
                        # Only record last_trade_ts from WatchlistAll after today's OpenPrice > 0
                        # so pre-open/stale yesterday Time cannot masquerade as today's live trade.
                        if q.get("open") is not None and float(q["open"]) > 0:
                            t_obj = getattr(row, "Time", None)
                            hms_iso = self._parse_hms_from_yuanta_time(t_obj, today_iso)
                            if hms_iso and not hms_iso.endswith("T00:00:00+08:00"):
                                q["last_trade_ts"] = hms_iso
                        q["last_updated"] = _now_iso()
                        self._mark_push_received(sid)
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
                    if not self._is_valid_session_hm(sid, hm):
                        continue
                    p = self._normalize_txf_price(sid, p)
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
                        q = self._yk_quotes.setdefault(sid, {"stock_id": sid, "data_date": today_iso})
                        if not q.get("last_trade_ts"):
                            last_hm = max(buckets.keys())
                            q["last_trade_ts"] = f"{today_iso}T{last_hm}:00+08:00"
                        ev = self._sub_events.get(sid)
                        if ev:
                            ev.set()
                return

            if intMark == 2 and strIndex == "SubscribeStockTick":
                sid = str(getattr(objValue, "StkCode", "")).strip()
                p = self._to_float(getattr(objValue, "DealPrice", None))
                v = self._to_int(getattr(objValue, "DealVol", None)) or 0
                t_obj = getattr(objValue, "Time", None)
                hm = self._parse_hhmm_from_yuanta_time(t_obj)
                hms_iso = self._parse_hms_from_yuanta_time(t_obj, today_iso)
                if not sid or p is None:
                    return
                p = self._normalize_txf_price(sid, p)
                with self._yk_lock:
                    self._reset_daily_state_if_needed(today_iso)
                    q = self._yk_quotes.setdefault(sid, {"stock_id": sid, "data_date": today_iso})
                    q["price"] = p
                    if v > 0:
                        q["trade_volume_lots"] = v
                    if hms_iso:
                        q["last_trade_ts"] = hms_iso
                    q["last_updated"] = _now_iso()
                    self._mark_push_received(sid)
                    if hm and self._is_valid_session_hm(sid, hm):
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
                open_enum = getattr(enum_idx, "開盤", None)
                if open_enum is not None and objValue.IndexFlag == open_enum:
                    op = self._to_float(getattr(objValue, "Value", None))
                    if op is not None and op > 0:
                        with self._yk_lock:
                            self._reset_daily_state_if_needed(today_iso)
                            q = self._yk_quotes.setdefault(sid, {"stock_id": sid, "data_date": today_iso})
                            q["open"] = self._normalize_txf_price(sid, op)
                            q["last_updated"] = _now_iso()
                elif objValue.IndexFlag == enum_idx.IndexFlag29:
                    f29 = objValue.IndexFlag_29
                    p = self._to_float(getattr(f29, "Deal", None))
                    vol = self._to_int(getattr(f29, "Vol", None))
                    tvol = self._to_int(getattr(f29, "TotalVol", None))
                    out_v = self._to_int(getattr(f29, "TotalOutVol", None))
                    in_v = self._to_int(getattr(f29, "TotalInVol", None))
                    t_obj = getattr(f29, "Time", None)
                    hms_iso = self._parse_hms_from_yuanta_time(t_obj, today_iso)
                    if hms_iso and hms_iso.endswith("T00:00:00+08:00"):
                        hms_iso = None

                    if hms_iso:
                        try:
                            lt_dt = datetime.fromisoformat(hms_iso)
                            is_after_open_ts = (lt_dt.hour * 100 + lt_dt.minute) >= 900
                        except Exception:
                            is_after_open_ts = False
                    else:
                        now_dt = datetime.now(TAIPEI_TZ)
                        is_after_open_ts = (now_dt.hour * 100 + now_dt.minute) >= 900
                        if is_after_open_ts and p is not None and p > 0 and (tvol or 0) > 0:
                            hms_iso = now_dt.isoformat(timespec="seconds")

                    with self._yk_lock:
                        self._reset_daily_state_if_needed(today_iso)
                        q = self._yk_quotes.setdefault(sid, {"stock_id": sid, "data_date": today_iso})
                        if p is not None:
                            q["price"] = self._normalize_txf_price(sid, p)
                        if vol is not None:
                            q["trade_volume_lots"] = vol
                        if tvol is not None:
                            q["volume_lots"] = tvol
                        if out_v is not None:
                            q["total_out_vol"] = out_v
                        if in_v is not None:
                            q["total_in_vol"] = in_v
                        if is_after_open_ts and p is not None and p > 0 and (tvol or 0) > 0:
                            if q.get("open") is None or float(q.get("open") or 0) <= 0:
                                q["open"] = self._normalize_txf_price(sid, p)
                            if hms_iso:
                                q["last_trade_ts"] = hms_iso
                        q["last_updated"] = _now_iso()
                        self._mark_push_received(sid)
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
        if self._auth_circuit_broken:
            return False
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
                now_m = pytime.monotonic()
                self._connected_since_m = now_m
                self._last_global_push_m = now_m
                self._reconnect_failures = 0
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

    def _teardown_connection(self) -> None:
        """Close current Yuanta API handle safely without touching subscription records."""
        api = self._api
        self._connected = False
        self._api = None
        if api is not None:
            try:
                api.LogOut()
                api.Close()
                api.Dispose()
            except Exception:
                pass

    def _resubscribe_symbol(self, sid: str, market_hint: Optional[str]) -> None:
        """Snapshot WatchListAll and subscribe WatchlistAll + StockTick (+FiveTickA for stocks)."""
        if not self._connected or self._api is None or not self._dotnet_types:
            return
        try:
            List = self._dotnet_types["List"]
            mkt = self._to_yuanta_market(market_hint)

            q_list = List[self._dotnet_types["Quote"]]()
            q_item = self._dotnet_types["Quote"]()
            q_item.MarketType = mkt
            q_item.StockCode = sid
            q_list.Add(q_item)
            self._api.GetWatchListAll(self._account, q_list)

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

            if not (market_hint and market_hint.strip().upper() == "TAIFEX"):
                f_list = List[self._dotnet_types["FiveTickA"]]()
                f_item = self._dotnet_types["FiveTickA"]()
                f_item.MarketType = mkt
                f_item.StockCode = sid
                f_list.Add(f_item)
                self._api.SubscribeFiveTickA(self._account, f_list)
        except Exception as exc:
            logger.warning("Yuanta resubscribe %s failed: %s", sid, exc)

    def _run_recovery(self, stage: int, sid: Optional[str], reason: str) -> None:
        """Background worker for Stage 1 (soft heal) or Stage 2 (full reconnect + restore)."""
        try:
            if self._auth_circuit_broken:
                return
            if stage == 1:
                logger.warning("Yuanta Stage-1 soft self-heal (%s, sid=%s)", reason, sid)
                if sid:
                    mkt = "TAIFEX" if sid.upper().startswith("TXF") else None
                    self._resubscribe_symbol(sid, mkt)
                    if sid.upper().startswith("TXF"):
                        now_tw = datetime.now(TAIPEI_TZ)
                        ev = threading.Event()
                        self._backfill_txf_1m_from_taifex(sid, self._compute_day_txf_code(now_tw), ev)
                return

            logger.warning("Yuanta Stage-2 full reconnect (%s, sid=%s)", reason, sid)
            with self._yk_lock:
                saved_subs = [(k, v.get("market")) for k, v in self._subs.items()]
                saved_list_subs = list(self._list_subs)
                saved_disp_subs = list(self._disp_subs)
                self._list_subs.clear()
                self._disp_subs.clear()

            self._teardown_connection()
            if not self._ensure_connected():
                self._reconnect_failures += 1
                logger.warning("Yuanta Stage-2 reconnect failed (failures=%d).", self._reconnect_failures)
                return

            self._reconnect_failures = 0
            for sub_sid, sub_mkt in saved_subs:
                self._resubscribe_symbol(sub_sid, sub_mkt)
                if sub_sid.upper().startswith("TXF"):
                    now_tw = datetime.now(TAIPEI_TZ)
                    ev = threading.Event()
                    self._backfill_txf_1m_from_taifex(sub_sid, self._compute_day_txf_code(now_tw), ev)
            if saved_list_subs:
                self.ensure_list_subscribed(saved_list_subs)
            if saved_disp_subs:
                self.ensure_disposition_subscribed(saved_disp_subs)
            logger.info(
                "Yuanta Stage-2 reconnect restored %d stream subs, %d list subs, %d disp subs.",
                len(saved_subs),
                len(saved_list_subs),
                len(saved_disp_subs),
            )
        except Exception as exc:
            logger.warning("Yuanta recovery(%s) error: %s", stage, exc)
        finally:
            with self._recovery_lock:
                self._recovery_in_progress = False

    def _trigger_recovery(
        self,
        *,
        force_reconnect: bool = False,
        sid: Optional[str] = None,
        reason: str = "manual",
        now_m: Optional[float] = None,
        spawn_thread: bool = True,
    ) -> Optional[str]:
        """Schedule non-blocking Stage-1 or Stage-2 recovery respecting cooldowns & circuit breaker."""
        if self._auth_circuit_broken:
            return None
        cur_m = now_m if now_m is not None else pytime.monotonic()
        with self._recovery_lock:
            if self._recovery_in_progress:
                return None
            if force_reconnect:
                backoff = (
                    min(300.0, 60.0 * (2 ** min(self._reconnect_failures, 3)))
                    if self._reconnect_failures > 0
                    else 60.0
                )
                if self._last_reconnect_m > 0 and (cur_m - self._last_reconnect_m) < backoff:
                    return None
                self._recovery_in_progress = True
                self._last_reconnect_m = cur_m
                stage = 2
            else:
                if self._last_soft_heal_m > 0 and (cur_m - self._last_soft_heal_m) < 30.0:
                    return None
                self._recovery_in_progress = True
                self._last_soft_heal_m = cur_m
                stage = 1

        if spawn_thread:
            t = threading.Thread(
                target=self._run_recovery,
                args=(stage, sid, reason),
                daemon=True,
                name=f"yuanta-recovery-s{stage}",
            )
            t.start()
        else:
            self._run_recovery(stage, sid, reason)
        return f"stage{stage}"

    def _maybe_schedule_silence_recovery(
        self,
        sid: Optional[str] = None,
        now_m: Optional[float] = None,
        now_tw: Optional[datetime] = None,
        spawn_thread: bool = True,
    ) -> Optional[str]:
        """Non-blocking watchdog check: trigger Stage 1 (>=30s) or Stage 2 (>=60s) during active sessions."""
        if self._auth_circuit_broken:
            return None
        if not self.is_active_trading_session(sid, now_tw):
            return None
        cur_m = now_m if now_m is not None else pytime.monotonic()
        last_ts = (
            (self._last_push_m.get(sid) if sid else None)
            or self._last_global_push_m
            or self._connected_since_m
        )
        if not self._connected:
            return self._trigger_recovery(
                force_reconnect=True, sid=sid, reason="disconnected", now_m=cur_m, spawn_thread=spawn_thread
            )
        if last_ts <= 0:
            return None
        idle_sec = cur_m - last_ts
        if idle_sec >= 60.0:
            return self._trigger_recovery(
                force_reconnect=True,
                sid=sid,
                reason=f"silence_{int(idle_sec)}s",
                now_m=cur_m,
                spawn_thread=spawn_thread,
            )
        if idle_sec >= 30.0:
            return self._trigger_recovery(
                force_reconnect=False,
                sid=sid,
                reason=f"silence_{int(idle_sec)}s",
                now_m=cur_m,
                spawn_thread=spawn_thread,
            )
        return None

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

    def ensure_disposition_subscribed(
        self,
        stock_ids: list[str],
        market_map: Optional[dict[str, str]] = None,
    ) -> None:
        """Subscribe active disposition stocks to FiveTickA + StockTick + once-per-day GetStkTickDetail."""
        clean_ids = list(dict.fromkeys(sid.strip() for sid in stock_ids if sid and sid.strip()))
        if not clean_ids or not self._ensure_connected() or self._api is None:
            return

        # Ensure WatchlistAll is subscribed first
        self.ensure_list_subscribed(clean_ids, market_map)

        need_disp: list[str] = []
        need_backfill: list[str] = []
        with self._yk_lock:
            total_active = len(self._disp_subs | self._list_subs | set(self._subs))
            for sid in clean_ids:
                if sid not in self._disp_subs:
                    if total_active >= self.MAX_SUBSCRIPTIONS:
                        break
                    self._disp_subs.add(sid)
                    need_disp.append(sid)
                    total_active += 1
                if not self._yk_ticks.get(sid):
                    need_backfill.append(sid)

        if not need_disp and not need_backfill:
            return

        try:
            List = self._dotnet_types["List"]
            FiveCls = self._dotnet_types["FiveTickA"]
            TickCls = self._dotnet_types["StockTick"]
            TickSel = self._dotnet_types["enumStkTickSelectType"]

            for sid in need_backfill:
                if sid in need_disp or sid in self._disp_subs:
                    try:
                        self._api.GetStkTickDetail(
                            self._account,
                            self._to_yuanta_market((market_map or {}).get(sid)),
                            sid,
                            TickSel(1),
                        )
                    except Exception:
                        pass

            if need_disp:
                f_list = List[FiveCls]()
                t_list = List[TickCls]()
                for sid in need_disp:
                    mkt = self._to_yuanta_market((market_map or {}).get(sid))
                    f_item = FiveCls()
                    f_item.MarketType = mkt
                    f_item.StockCode = sid
                    f_list.Add(f_item)

                    t_item = TickCls()
                    t_item.MarketType = mkt
                    t_item.StockCode = sid
                    t_list.Add(t_item)
                self._api.SubscribeFiveTickA(self._account, f_list)
                self._api.SubscribeStockTick(self._account, t_list)
        except Exception as exc:
            logger.warning("Yuanta ensure_disposition_subscribed failed: %s", exc)

    def get_memory_quotes(self, stock_ids: list[str]) -> list[dict[str, Any]]:
        """Read latest pushed quotes purely from memory (<0.1ms, zero DB/API calls)."""
        from backend.crawler.realtime import estimate_eod_volume

        self._maybe_schedule_silence_recovery(None)
        today_iso = datetime.now(TAIPEI_TZ).date().isoformat()
        out: list[dict[str, Any]] = []
        with self._yk_lock:
            for sid_raw in stock_ids:
                sid = sid_raw.strip()
                q_snap = self._yk_quotes.get(sid)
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

                ob = self._yk_orderbooks.get(sid) or {}
                bids = ob.get("bids") or []
                asks = ob.get("asks") or []
                bid1_price = bids[0]["price"] if bids else None
                bid1_vol = bids[0]["volume_lots"] if bids else None
                ask1_price = asks[0]["price"] if asks else None
                ask1_vol = asks[0]["volume_lots"] if asks else None

                ticks_map = self._yk_ticks.get(sid) or {}
                ordered_hms = sorted(ticks_map.keys())
                match_history: list[dict[str, Any]] = []
                total_pv = 0.0
                total_tick_vol = 0
                for hm in ordered_hms:
                    b = ticks_map[hm]
                    bv = int(b.get("volume_lots") or 0)
                    bp = float(b.get("price") or 0.0)
                    bpv = float(b.get("pv") or (bp * bv))
                    if bv > 0 and bp > 0:
                        total_pv += bpv
                        total_tick_vol += bv
                        match_history.append({"time": hm, "price": bp, "volume_lots": bv})
                vwap = round(total_pv / total_tick_vol, 2) if total_tick_vol > 0 else None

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
                        "bid1_price": bid1_price,
                        "bid1_vol": bid1_vol,
                        "ask1_price": ask1_price,
                        "ask1_vol": ask1_vol,
                        "vwap": vwap,
                        "match_history": match_history,
                        "last_trade_ts": q_snap.get("last_trade_ts"),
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
                        "open_price": q_snap.get("open"),
                        "high": q_snap.get("high"),
                        "low": q_snap.get("low"),
                        "prev_close": prev_close,
                        "change_pct": change_pct,
                        "volume_lots": vol_lots,
                        "est_volume_lots": estimate_eod_volume(vol_lots),
                        "limit_up_price": q_snap.get("limit_up"),
                        "limit_down_price": q_snap.get("limit_down"),
                        "last_trade_ts": q_snap.get("last_trade_ts"),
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

    @staticmethod
    def _compute_day_txf_code(dt: datetime) -> str:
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
        return f"TXF{month_code}{str(y)[-1]}"

    def _backfill_txf_1m_from_taifex(self, contract_code: str, day_code: str, done_ev: threading.Event) -> None:
        """Backfill opening-to-now 1-minute TXF bars from TAIFEX MIS getChartData1M (read-only)."""
        try:
            import requests

            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json",
                "Referer": "https://mis.taifex.com.tw/futures/AfterHoursSession/EquityIndices/FuturesDomestic/",
            }
            is_night = contract_code == "TXFPM1"
            sym_candidates = [f"{day_code}-M"] if is_night else [f"{day_code}-F", day_code]
            ticks: list[Any] = []
            for sym in sym_candidates:
                try:
                    resp = requests.post(
                        "https://mis.taifex.com.tw/futures/api/getChartData1M",
                        json={"SymbolID": sym},
                        headers=headers,
                        timeout=6.0,
                    )
                    if resp.ok:
                        data = resp.json()
                        t = (data.get("RtData") or {}).get("Ticks") or []
                        if isinstance(t, list) and len(t) > 0:
                            ticks = t
                            break
                except Exception:
                    continue

            if not ticks and is_night:
                try:
                    ql_resp = requests.post(
                        "https://mis.taifex.com.tw/futures/api/getQuoteList",
                        json={
                            "MarketType": "1",
                            "SymbolType": "F",
                            "KindID": "1",
                            "CID": "TXF",
                            "ExpireMonth": "",
                            "RowSize": "全部",
                            "PageNo": "",
                            "SortColumn": "",
                            "AscDesc": "A",
                        },
                        headers=headers,
                        timeout=6.0,
                    )
                    if ql_resp.ok:
                        ql = (ql_resp.json().get("RtData") or {}).get("QuoteList") or []
                        for item in ql:
                            sid = str(item.get("SymbolID") or "")
                            if sid.startswith("TXF") and sid.endswith("-M"):
                                r2 = requests.post(
                                    "https://mis.taifex.com.tw/futures/api/getChartData1M",
                                    json={"SymbolID": sid},
                                    headers=headers,
                                    timeout=6.0,
                                )
                                if r2.ok:
                                    t2 = (r2.json().get("RtData") or {}).get("Ticks") or []
                                    if isinstance(t2, list) and len(t2) > 0:
                                        ticks = t2
                                        break
                except Exception:
                    pass

            if ticks:
                today_iso = datetime.now(TAIPEI_TZ).date().isoformat()
                parsed: dict[str, dict[str, Any]] = {}
                for row in ticks:
                    if not isinstance(row, list) or len(row) < 5:
                        continue
                    t_str = str(row[0] or "").strip()
                    if len(t_str) < 4 or not t_str[:4].isdigit():
                        continue
                    hm = f"{t_str[:2]}:{t_str[2:4]}"
                    if not self._is_valid_session_hm(contract_code, hm):
                        continue
                    try:
                        close_p = float(row[4])
                    except Exception:
                        continue
                    if close_p <= 0:
                        continue
                    close_p = self._normalize_txf_price(contract_code, close_p)
                    parsed[hm] = {"time": hm, "price": close_p, "volume_lots": 0, "pv": 0.0}
                if parsed:
                    with self._yk_lock:
                        self._reset_daily_state_if_needed(today_iso)
                        existing = self._yk_ticks.setdefault(contract_code, {})
                        for hm, b in parsed.items():
                            existing.setdefault(hm, b)
        except Exception as exc:
            logger.debug("TAIFEX 1m backfill (%s) failed: %s", contract_code, exc)
        finally:
            done_ev.set()

    def _ensure_txf_history_backfill(self, contract_code: str) -> None:
        now_tw = datetime.now(TAIPEI_TZ)
        day_code = self._compute_day_txf_code(now_tw)
        session_date = (
            (now_tw.date() - timedelta(days=1)).isoformat()
            if (contract_code == "TXFPM1" and now_tw.hour < 6)
            else now_tw.date().isoformat()
        )
        key = f"{contract_code}:{session_date}"
        ev: Optional[threading.Event] = None
        started_now = False
        with self._txf_backfill_lock:
            if key not in self._txf_backfill_started:
                self._txf_backfill_started.add(key)
                ev = threading.Event()
                self._txf_backfill_events[key] = ev
                started_now = True
        if started_now and ev is not None:
            t = threading.Thread(
                target=self._backfill_txf_1m_from_taifex,
                args=(contract_code, day_code, ev),
                daemon=True,
                name=f"txf-1m-backfill-{contract_code}",
            )
            t.start()
            ev.wait(timeout=2.5)

    def get_taifex_txf_quote(self) -> Optional[dict[str, Any]]:
        """Read-only in-memory TXF quote + sparkline from Yuanta TAIFEX stream."""
        from backend.services.txf_cache import get_txf_session_date, load_txf_slot, save_txf_slot

        contract_code, session_label, is_live_session = self.get_active_txf_contract()
        if self._connected or self._yk_quotes.get(contract_code):
            self._maybe_schedule_silence_recovery(contract_code)
            with self._yk_lock:
                if contract_code in self._subs:
                    self._subs[contract_code]["last_access"] = pytime.monotonic()
        if not self._yk_quotes.get(contract_code):
            if self._recovery_in_progress or not self._ensure_subscribed(contract_code, "TAIFEX"):
                return None
        self._ensure_txf_history_backfill(contract_code)

        is_night = contract_code == "TXFPM1"
        slot = "night" if is_night else "day"
        session_date = get_txf_session_date(is_night)

        with self._yk_lock:
            q = dict(self._yk_quotes.get(contract_code) or {})
            ticks = dict(self._yk_ticks.get(contract_code) or {})

        # Cold-start / closed-session persistent cache fallback when < 2 live ticks
        valid_live_cnt = sum(1 for hm in ticks if self._is_valid_session_hm(contract_code, hm))
        if valid_live_cnt < 2:
            cached = load_txf_slot(slot)
            if cached and cached.get("points") and (not is_live_session or cached.get("session_date") == session_date):
                restored: dict[str, dict[str, Any]] = {}
                for hm, cp in cached["points"].items():
                    if self._is_valid_session_hm(contract_code, hm):
                        restored[hm] = {"time": hm, "price": float(cp), "volume_lots": 0, "pv": 0.0}
                if len(restored) >= 2:
                    for hm, b in ticks.items():
                        if self._is_valid_session_hm(contract_code, hm):
                            restored[hm] = b
                    ticks = restored
                    with self._yk_lock:
                        existing = self._yk_ticks.setdefault(contract_code, {})
                        for hm, b in restored.items():
                            existing.setdefault(hm, b)
                if not q.get("prev_close") and cached.get("prev_close"):
                    q["prev_close"] = cached["prev_close"]

        price = q.get("price") or q.get("prev_close")
        if price is None:
            return None
        price_f = float(price)
        prev_close = float(q.get("prev_close") or price_f or 0.0)
        change = round(price_f - prev_close, 2) if prev_close else 0.0
        change_pct = round(change / prev_close * 100, 2) if prev_close else 0.0

        valid_hms = [hm for hm in ticks.keys() if self._is_valid_session_hm(contract_code, hm)]
        if contract_code == "TXFPM1":
            ordered_keys = sorted(valid_hms, key=lambda hm: (0 if hm >= "15:00" else 1, hm))
        else:
            ordered_keys = sorted(valid_hms)
        ordered_ticks = [dict(ticks[k]) for k in ordered_keys]

        series: list[float] = []
        persist_pts: dict[str, float] = {}
        for b in ordered_ticks:
            raw_p = b.get("price")
            if raw_p is None:
                continue
            val = self._normalize_txf_price(contract_code, float(raw_p))
            if val <= 0:
                continue
            if prev_close > 0 and abs(val - prev_close) / prev_close > 0.12:
                continue
            series.append(val)
            if b.get("time"):
                persist_pts[str(b["time"])] = val

        if is_live_session and len(persist_pts) >= 2:
            save_txf_slot(slot, session_date, contract_code, persist_pts, prev_close=prev_close)

        cur_p = self._normalize_txf_price(contract_code, price_f)
        if cur_p > 0:
            if not series:
                series = [round(prev_close, 2), cur_p] if prev_close > 0 else [cur_p]
            elif series[-1] != cur_p:
                series.append(cur_p)
        if len(series) == 1 and prev_close > 0 and round(prev_close, 2) != series[0]:
            series.insert(0, round(prev_close, 2))

        max_pts = 100
        if len(series) > max_pts:
            step = (len(series) - 1) / float(max_pts - 1)
            sparkline = [round(series[int(round(i * step))], 2) for i in range(max_pts)]
            if cur_p > 0:
                sparkline[-1] = cur_p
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
