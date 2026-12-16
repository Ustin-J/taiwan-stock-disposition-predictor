"""Yuanta Stock Quote Provider skeleton with in-memory push tick & orderbook store."""

from __future__ import annotations

from datetime import datetime
import threading
import time as pytime
from typing import Any, Optional

from backend.services.stock_providers.public_free import (
    TAIPEI_TZ,
    PublicFreeStockProvider,
    _now_iso,
)


class YuantaStockProvider(PublicFreeStockProvider):
    """Yuanta API / Windows push-relay stock provider backed by PublicFreeStockProvider fallback."""

    _PUSH_TTL_SEC = 180.0

    def __init__(self) -> None:
        super().__init__()
        self._push_lock = threading.Lock()
        self._tick_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._orderbook_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._intraday_ticks: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}

    @property
    def provider_name(self) -> str:
        return "yuanta"

    @staticmethod
    def _extract_date_hm(ts_str: str) -> tuple[str, str]:
        try:
            dt = datetime.fromisoformat(ts_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TAIPEI_TZ)
            else:
                dt = dt.astimezone(TAIPEI_TZ)
        except Exception:
            dt = datetime.now(TAIPEI_TZ)
        return dt.date().isoformat(), dt.strftime("%H:%M")

    def push_tick(self, payload: dict[str, Any]) -> dict[str, Any]:
        sid = str(payload.get("stock_id") or "").strip()
        if not sid:
            raise ValueError("stock_id is required")
        if payload.get("price") is None:
            raise ValueError("price is required")

        price = round(float(payload["price"]), 2)
        updated_at = _now_iso()
        ts_str = str(payload.get("timestamp") or updated_at)
        day_str, hm = self._extract_date_hm(ts_str)

        entry = {
            "stock_id": sid,
            "price": price,
            "open": round(float(payload["open"]), 2) if payload.get("open") is not None else None,
            "high": round(float(payload["high"]), 2) if payload.get("high") is not None else None,
            "low": round(float(payload["low"]), 2) if payload.get("low") is not None else None,
            "prev_close": (
                round(float(payload["prev_close"]), 2)
                if payload.get("prev_close") is not None
                else None
            ),
            "volume_lots": (
                int(payload["volume_lots"]) if payload.get("volume_lots") is not None else None
            ),
            "timestamp": ts_str,
            "updated_at": updated_at,
        }

        with self._push_lock:
            self._tick_cache[sid] = (pytime.monotonic(), entry)
            buf = self._intraday_ticks.setdefault((sid, day_str), {})
            buf[hm] = {
                "time": hm,
                "price": price,
                "avg_price": price,
                "volume_lots": int(payload.get("trade_volume_lots") or 0),
            }

        return {
            "status": "ok",
            "stock_id": sid,
            "kind": "tick",
            "provider": self.provider_name,
            "updated_at": updated_at,
        }

    def push_orderbook(self, payload: dict[str, Any]) -> dict[str, Any]:
        sid = str(payload.get("stock_id") or "").strip()
        if not sid:
            raise ValueError("stock_id is required")

        updated_at = _now_iso()
        bids = [
            {"price": round(float(b["price"]), 2), "volume_lots": max(0, int(b["volume_lots"]))}
            for b in (payload.get("bids") or [])[:5]
            if b.get("price") is not None
        ]
        asks = [
            {"price": round(float(a["price"]), 2), "volume_lots": max(0, int(a["volume_lots"]))}
            for a in (payload.get("asks") or [])[:5]
            if a.get("price") is not None
        ]
        entry = {
            "stock_id": sid,
            "bids": bids,
            "asks": asks,
            "total_bid_lots": sum(b["volume_lots"] for b in bids),
            "total_ask_lots": sum(a["volume_lots"] for a in asks),
            "updated_at": updated_at,
        }
        with self._push_lock:
            self._orderbook_cache[sid] = (pytime.monotonic(), entry)

        return {
            "status": "ok",
            "stock_id": sid,
            "kind": "orderbook",
            "provider": self.provider_name,
            "updated_at": updated_at,
        }

    def _get_fresh_tick(self, stock_id: str) -> Optional[dict[str, Any]]:
        now_m = pytime.monotonic()
        with self._push_lock:
            item = self._tick_cache.get(stock_id)
            if not item or (now_m - item[0]) > self._PUSH_TTL_SEC:
                return None
            return dict(item[1])

    def _get_fresh_orderbook(self, stock_id: str) -> Optional[dict[str, Any]]:
        now_m = pytime.monotonic()
        with self._push_lock:
            item = self._orderbook_cache.get(stock_id)
            if not item or (now_m - item[0]) > self._PUSH_TTL_SEC:
                return None
            return dict(item[1])

    def get_stock_intraday(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        data = super().get_stock_intraday(stock_id, market_hint=market_hint)
        sid = stock_id.strip()
        tick = self._get_fresh_tick(sid)
        ob = self._get_fresh_orderbook(sid)
        if tick:
            for fld in ("price", "open", "high", "low", "prev_close", "volume_lots"):
                if tick.get(fld) is not None:
                    data[fld] = tick[fld]
            data["last_updated"] = tick["updated_at"]
        if ob:
            data["bids"] = ob["bids"]
            data["asks"] = ob["asks"]
        data["provider"] = self.provider_name
        return data

    def get_stock_orderbook(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        sid = stock_id.strip()
        ob = self._get_fresh_orderbook(sid)
        if ob:
            return {
                "stock_id": sid,
                "bids": ob["bids"],
                "asks": ob["asks"],
                "total_bid_lots": ob["total_bid_lots"],
                "total_ask_lots": ob["total_ask_lots"],
                "provider": self.provider_name,
                "last_updated": ob["updated_at"],
            }
        data = super().get_stock_orderbook(sid, market_hint=market_hint)
        data["provider"] = self.provider_name
        return data
