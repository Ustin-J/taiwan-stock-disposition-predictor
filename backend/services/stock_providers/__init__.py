"""Individual stock quote & orderbook provider factory."""

from __future__ import annotations

import os
import threading

from backend.services.stock_providers.base import BaseStockQuoteProvider
from backend.services.stock_providers.public_free import PublicFreeStockProvider
from backend.services.stock_providers.yuanta import YuantaStockProvider

_LOCK = threading.Lock()
_PUBLIC_PROVIDER: PublicFreeStockProvider | None = None
_YUANTA_PROVIDER: YuantaStockProvider | None = None


def get_yuanta_stock_provider() -> YuantaStockProvider:
    """Return the singleton YuantaStockProvider instance."""
    global _YUANTA_PROVIDER
    with _LOCK:
        if _YUANTA_PROVIDER is None:
            _YUANTA_PROVIDER = YuantaStockProvider()
        return _YUANTA_PROVIDER


def get_stock_provider() -> BaseStockQuoteProvider:
    """Return active stock quote provider based on STOCK_QUOTE_PROVIDER env var."""
    global _PUBLIC_PROVIDER
    mode = os.getenv("STOCK_QUOTE_PROVIDER", "public").strip().lower()
    if mode == "yuanta":
        return get_yuanta_stock_provider()
    with _LOCK:
        if _PUBLIC_PROVIDER is None:
            _PUBLIC_PROVIDER = PublicFreeStockProvider()
        return _PUBLIC_PROVIDER
