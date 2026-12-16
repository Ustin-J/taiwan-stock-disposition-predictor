"""Thread-safe global initialization & sync state for cold-start / Render wake-up UI."""

from __future__ import annotations

import threading
from typing import Any, Optional

_LOCK = threading.Lock()

sync_state: dict[str, Any] = {
    "initial_sync_done": False,
    "is_syncing": True,
    "is_backfilling": False,
    "stage": "正在同步證交所與櫃買中心最新資料...",
    "last_error": None,
}

announcement_sync_status: dict[str, Any] = {
    "twse_latest_date": None,
    "tpex_latest_date": None,
    "twse_last_sync_at": None,
    "tpex_last_sync_at": None,
    "twse_att_count": 0,
    "tpex_att_count": 0,
    "twse_disp_count": 0,
    "tpex_disp_count": 0,
}


def set_sync_state(
    *,
    initial_sync_done: Optional[bool] = None,
    is_syncing: Optional[bool] = None,
    is_backfilling: Optional[bool] = None,
    stage: Optional[str] = None,
    last_error: Optional[str] = None,
    clear_error: bool = False,
) -> None:
    """Update the global sync state safely."""
    with _LOCK:
        if initial_sync_done is not None:
            sync_state["initial_sync_done"] = initial_sync_done
        if is_syncing is not None:
            sync_state["is_syncing"] = is_syncing
        if is_backfilling is not None:
            sync_state["is_backfilling"] = is_backfilling
        if stage is not None:
            sync_state["stage"] = stage
        if clear_error:
            sync_state["last_error"] = None
        elif last_error is not None:
            sync_state["last_error"] = last_error


def get_sync_state() -> dict[str, Any]:
    """Return a snapshot of the global sync state for API responses."""
    with _LOCK:
        done = bool(sync_state["initial_sync_done"])
        return {
            "initial_sync_done": done,
            "is_initializing": not done,
            "is_syncing": bool(sync_state["is_syncing"]),
            "is_backfilling": bool(sync_state["is_backfilling"]),
            "sync_message": str(sync_state["stage"]),
            "last_error": sync_state["last_error"],
        }


def update_announcement_sync_status(
    *,
    twse_latest_date: Optional[str] = None,
    tpex_latest_date: Optional[str] = None,
    twse_last_sync_at: Optional[str] = None,
    tpex_last_sync_at: Optional[str] = None,
    twse_att_count: Optional[int] = None,
    tpex_att_count: Optional[int] = None,
    twse_disp_count: Optional[int] = None,
    tpex_disp_count: Optional[int] = None,
) -> None:
    """Thread-safe update of per-market announcement sync status."""
    with _LOCK:
        if twse_latest_date is not None:
            announcement_sync_status["twse_latest_date"] = twse_latest_date
        if tpex_latest_date is not None:
            announcement_sync_status["tpex_latest_date"] = tpex_latest_date
        if twse_last_sync_at is not None:
            announcement_sync_status["twse_last_sync_at"] = twse_last_sync_at
        if tpex_last_sync_at is not None:
            announcement_sync_status["tpex_last_sync_at"] = tpex_last_sync_at
        if twse_att_count is not None:
            announcement_sync_status["twse_att_count"] = twse_att_count
        if tpex_att_count is not None:
            announcement_sync_status["tpex_att_count"] = tpex_att_count
        if twse_disp_count is not None:
            announcement_sync_status["twse_disp_count"] = twse_disp_count
        if tpex_disp_count is not None:
            announcement_sync_status["tpex_disp_count"] = tpex_disp_count


def get_announcement_sync_status() -> dict[str, Any]:
    """Return a thread-safe snapshot of per-market announcement sync status."""
    with _LOCK:
        return dict(announcement_sync_status)
