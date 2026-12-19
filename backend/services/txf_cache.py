"""Local persistent 1-minute TXF intraday cache (separate day & night slots)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import threading
import time as pytime
from typing import Any, Optional

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))
_DEFAULT_CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / ".txf_intraday_cache.json"
_WRITE_THROTTLE_SEC = 60.0

_CACHE_LOCK = threading.Lock()
_MEM_CACHE: Optional[dict[str, Any]] = None
_LAST_WRITE_M: dict[str, float] = {}


def get_txf_session_date(is_night: bool, now_tw: Optional[datetime] = None) -> str:
    """Return YYYY-MM-DD session date (night 00:00-05:59 belongs to previous calendar day)."""
    dt = now_tw or datetime.now(TAIPEI_TZ)
    if is_night and dt.hour < 6:
        return (dt.date() - timedelta(days=1)).isoformat()
    return dt.date().isoformat()


def _read_disk_cache(cache_path: Path = _DEFAULT_CACHE_PATH) -> dict[str, Any]:
    if not cache_path.exists():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:
        logger.debug("TXF cache read failed: %s", exc)
        return {}


def _write_disk_cache(payload: dict[str, Any], cache_path: Path = _DEFAULT_CACHE_PATH) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.with_name(cache_path.name + ".tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, cache_path)
    except Exception as exc:
        logger.debug("TXF cache write failed: %s", exc)


def load_txf_slot(slot: str, cache_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Load cached 'day' or 'night' TXF 1m slot safely from memory/disk."""
    global _MEM_CACHE
    if slot not in ("day", "night"):
        return None
    eff_path = cache_path or _DEFAULT_CACHE_PATH
    with _CACHE_LOCK:
        if _MEM_CACHE is None or eff_path != _DEFAULT_CACHE_PATH:
            data = _read_disk_cache(eff_path)
            if eff_path == _DEFAULT_CACHE_PATH:
                _MEM_CACHE = data
        else:
            data = _MEM_CACHE
        entry = data.get(slot)
        if not isinstance(entry, dict):
            return None
        pts = entry.get("points")
        if not isinstance(pts, dict) or len(pts) < 5:
            return None
        return {
            "session_date": entry.get("session_date"),
            "contract_code": entry.get("contract_code"),
            "prev_close": entry.get("prev_close"),
            "points": {str(k): float(v) for k, v in pts.items() if v is not None},
            "updated_at": entry.get("updated_at"),
        }


def save_txf_slot(
    slot: str,
    session_date: str,
    contract_code: str,
    points: dict[str, float],
    prev_close: Optional[float] = None,
    *,
    force: bool = False,
    cache_path: Optional[Path] = None,
) -> bool:
    """Merge/rollover and throttled-persist TXF 1m points for 'day' or 'night'."""
    global _MEM_CACHE
    if slot not in ("day", "night") or not session_date:
        return False
    eff_path = cache_path or _DEFAULT_CACHE_PATH

    clean_pts = {
        str(k): round(float(v), 2)
        for k, v in (points or {}).items()
        if k and v is not None and float(v) > 0
    }
    if len(clean_pts) < 5:
        return False

    now_m = pytime.monotonic()
    snapshot_to_write: Optional[dict[str, Any]] = None

    with _CACHE_LOCK:
        if _MEM_CACHE is None or eff_path != _DEFAULT_CACHE_PATH:
            data = _read_disk_cache(eff_path)
        else:
            data = dict(_MEM_CACHE)

        existing = data.get(slot) if isinstance(data.get(slot), dict) else {}
        existing_date = str(existing.get("session_date") or "")
        if existing_date and session_date < existing_date:
            return False

        if existing_date == session_date and isinstance(existing.get("points"), dict):
            merged_pts = {str(k): float(v) for k, v in existing["points"].items() if v is not None}
            merged_pts.update(clean_pts)
        else:
            merged_pts = clean_pts

        eff_prev = (
            round(float(prev_close), 2)
            if prev_close is not None and float(prev_close) > 0
            else existing.get("prev_close")
        )
        data[slot] = {
            "session_date": session_date,
            "contract_code": contract_code,
            "prev_close": eff_prev,
            "points": merged_pts,
            "updated_at": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
        }
        if eff_path == _DEFAULT_CACHE_PATH:
            _MEM_CACHE = data

        last_w = _LAST_WRITE_M.get(slot, 0.0)
        if force or (now_m - last_w) >= _WRITE_THROTTLE_SEC:
            _LAST_WRITE_M[slot] = now_m
            snapshot_to_write = json.loads(json.dumps(data))

    if snapshot_to_write is not None:
        if force:
            _write_disk_cache(snapshot_to_write, eff_path)
        else:
            t = threading.Thread(
                target=_write_disk_cache,
                args=(snapshot_to_write, eff_path),
                daemon=True,
                name=f"txf-cache-save-{slot}",
            )
            t.start()
    return True


def reset_mem_cache_for_tests() -> None:
    """Clear in-memory cache (for unit tests)."""
    global _MEM_CACHE
    with _CACHE_LOCK:
        _MEM_CACHE = None
        _LAST_WRITE_M.clear()
