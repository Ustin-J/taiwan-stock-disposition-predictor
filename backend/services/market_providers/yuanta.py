"""Yuanta Market Quote Provider skeleton with push-quote cache overlay."""

from __future__ import annotations

from datetime import datetime
import threading
import time as pytime
from typing import Any, Optional

from backend.services.market_providers.public_free import (
    TAIPEI_TZ,
    PublicFreeMarketProvider,
    _now_iso,
)


class YuantaMarketProvider(PublicFreeMarketProvider):
    """Yuanta API / Windows push-relay provider backed by PublicFreeMarketProvider fallback."""

    _PUSH_TTL_SEC = 180.0

    def __init__(self) -> None:
        super().__init__()
        self._push_lock = threading.Lock()
        self._push_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @property
    def provider_name(self) -> str:
        return "yuanta"

    def push_quote(self, payload: dict[str, Any]) -> dict[str, Any]:
        target = str(payload.get("target") or "").strip().lower()
        if target not in {"taiex", "txf"}:
            raise ValueError("target must be 'taiex' or 'txf'")

        price = float(payload["price"])
        now_m = pytime.monotonic()
        updated_at = _now_iso()

        entry = {
            "target": target,
            "price": price,
            "open": float(payload["open"]) if payload.get("open") is not None else None,
            "high": float(payload["high"]) if payload.get("high") is not None else None,
            "low": float(payload["low"]) if payload.get("low") is not None else None,
            "prev_close": float(payload["prev_close"]) if payload.get("prev_close") is not None else None,
            "volume_billion": (
                float(payload["volume_billion"]) if payload.get("volume_billion") is not None else None
            ),
            "timestamp": payload.get("timestamp") or updated_at,
            "updated_at": updated_at,
        }

        with self._push_lock:
            self._push_cache[target] = (now_m, entry)

        # Also record tick in intraday buffer for smooth charting
        hm = self._extract_hm(entry["timestamp"])
        day_str = self._extract_date(entry["timestamp"])
        with self._lock:
            day_buf = self._tick_buffer.setdefault(day_str, {"taiex": {}, "txf": {}})
            day_buf[target][hm] = price
            # Invalidate short caches so next poll sees pushed data immediately
            self._overview_cache = None
            self._intraday_cache = None

        return {
            "status": "ok",
            "target": target,
            "provider": self.provider_name,
            "updated_at": updated_at,
        }

    def _get_fresh_push(self, target: str) -> Optional[dict[str, Any]]:
        now_m = pytime.monotonic()
        with self._push_lock:
            item = self._push_cache.get(target)
            if not item:
                return None
            ts_m, data = item
            if (now_m - ts_m) > self._PUSH_TTL_SEC:
                return None
            return dict(data)

    def get_overview(self) -> dict[str, Any]:
        base = dict(super().get_overview())
        base["provider"] = self.provider_name
        taiex_push = self._get_fresh_push("taiex")
        txf_push = self._get_fresh_push("txf")

        if taiex_push:
            card = dict(base["taiex"])
            price = taiex_push["price"]
            prev = taiex_push.get("prev_close") or card["prev_close"]
            chg = round(price - prev, 2) if prev else 0.0
            pct = round(chg / prev * 100, 2) if prev else 0.0
            card.update({"price": round(price, 2), "prev_close": round(prev, 2), "change": chg, "change_pct": pct})
            base["taiex"] = card

        if txf_push:
            card = dict(base["txf"])
            price = txf_push["price"]
            prev = txf_push.get("prev_close") or card["prev_close"]
            chg = round(price - prev, 2) if prev else 0.0
            pct = round(chg / prev * 100, 2) if prev else 0.0
            card.update({"price": round(price, 2), "prev_close": round(prev, 2), "change": chg, "change_pct": pct})
            base["txf"] = card

        return base

    def get_intraday(self) -> dict[str, Any]:
        base = dict(super().get_intraday())
        taiex_push = self._get_fresh_push("taiex")
        txf_push = self._get_fresh_push("txf")
        info = dict(base["info"])
        if taiex_push:
            if taiex_push.get("open") is not None:
                info["open"] = taiex_push["open"]
            if taiex_push.get("high") is not None:
                info["high"] = taiex_push["high"]
            if taiex_push.get("low") is not None:
                info["low"] = taiex_push["low"]
            if taiex_push.get("prev_close") is not None:
                info["prev_close"] = taiex_push["prev_close"]
                base["prev_close"] = taiex_push["prev_close"]
            if taiex_push.get("volume_billion") is not None:
                info["volume_billion"] = taiex_push["volume_billion"]
        if txf_push and txf_push.get("prev_close") is not None:
            base["txf_prev_close"] = txf_push["prev_close"]
        base["info"] = info
        return base

    @staticmethod
    def _extract_hm(ts_str: str) -> str:
        try:
            dt = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
            return dt.astimezone(TAIPEI_TZ).strftime("%H:%M")
        except Exception:
            return datetime.now(TAIPEI_TZ).strftime("%H:%M")

    @staticmethod
    def _extract_date(ts_str: str) -> str:
        try:
            dt = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
            return dt.astimezone(TAIPEI_TZ).date().isoformat()
        except Exception:
            return datetime.now(TAIPEI_TZ).date().isoformat()
