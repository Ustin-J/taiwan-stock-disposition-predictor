"""Individual stock quote & orderbook provider factory."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import threading

from backend.services.stock_providers.base import BaseStockQuoteProvider
from backend.services.stock_providers.public_free import PublicFreeStockProvider
from backend.services.stock_providers.yuanta import YuantaStockProvider
from backend.services.stock_providers.yuanta_spark import (
    YuantaSparkStockProvider,
    is_yuanta_spark_available,
)

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_PUBLIC_PROVIDER: PublicFreeStockProvider | None = None
_YUANTA_PROVIDER: YuantaStockProvider | None = None
_YUANTA_SPARK_PROVIDER: YuantaSparkStockProvider | None = None
_DOTENV_LOADED = False


def _load_dotenv_once() -> None:
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True
    env_path = Path(__file__).resolve().parents[3] / ".env"
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))
    except Exception:
        pass


def get_yuanta_stock_provider() -> YuantaStockProvider:
    """Return the singleton YuantaStockProvider instance."""
    global _YUANTA_PROVIDER
    with _LOCK:
        if _YUANTA_PROVIDER is None:
            _YUANTA_PROVIDER = YuantaStockProvider()
        return _YUANTA_PROVIDER


def get_stock_provider() -> BaseStockQuoteProvider:
    """Return active stock quote provider: Yuanta SPARK on Windows when configured, else PublicFree."""
    global _PUBLIC_PROVIDER, _YUANTA_SPARK_PROVIDER
    _load_dotenv_once()
    mode = os.getenv("STOCK_QUOTE_PROVIDER", "").strip().lower()

    if mode != "public" and is_yuanta_spark_available():
        with _LOCK:
            if _YUANTA_SPARK_PROVIDER is None:
                try:
                    _YUANTA_SPARK_PROVIDER = YuantaSparkStockProvider()
                except Exception as exc:
                    logger.warning("Failed to create YuantaSparkStockProvider: %s", exc)
                    _YUANTA_SPARK_PROVIDER = None
            if _YUANTA_SPARK_PROVIDER is not None:
                return _YUANTA_SPARK_PROVIDER

    if mode == "yuanta":
        return get_yuanta_stock_provider()

    with _LOCK:
        if _PUBLIC_PROVIDER is None:
            _PUBLIC_PROVIDER = PublicFreeStockProvider()
        return _PUBLIC_PROVIDER


def close_stock_providers() -> None:
    """Gracefully close active stock providers on server shutdown."""
    global _YUANTA_SPARK_PROVIDER
    with _LOCK:
        prov = _YUANTA_SPARK_PROVIDER
        _YUANTA_SPARK_PROVIDER = None
    if prov is not None:
        prov.close()
