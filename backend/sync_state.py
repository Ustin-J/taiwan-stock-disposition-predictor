"""Thread-safe global initialization & sync state for cold-start / Render wake-up UI."""

from __future__ import annotations

import threading
from typing import Any

_LOCK = threading.Lock()

sync_state: dict[str, Any] = {
    "initial_sync_done": False,
    "is_syncing": True,
    "stage": "正在同步證交所與櫃買中心最新資料...",
}


def set_sync_state(
    *,
    initial_sync_done: bool | None = None,
    is_syncing: bool | None = None,
    stage: str | None = None,
) -> None:
    """Update the global sync state safely."""
    with _LOCK:
        if initial_sync_done is not None:
            sync_state["initial_sync_done"] = initial_sync_done
        if is_syncing is not None:
            sync_state["is_syncing"] = is_syncing
        if stage is not None:
            sync_state["stage"] = stage


def get_sync_state() -> dict[str, Any]:
    """Return a snapshot of the global sync state for API responses."""
    with _LOCK:
        done = bool(sync_state["initial_sync_done"])
        return {
            "is_initializing": not done,
            "is_syncing": bool(sync_state["is_syncing"]),
            "sync_message": str(sync_state["stage"]),
        }
