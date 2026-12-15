"""Market quote provider factory."""

from __future__ import annotations

import os
import threading

from backend.services.market_providers.base import BaseMarketQuoteProvider
from backend.services.market_providers.public_free import PublicFreeMarketProvider
from backend.services.market_providers.yuanta import YuantaMarketProvider

_LOCK = threading.Lock()
_PUBLIC_PROVIDER: PublicFreeMarketProvider | None = None
_YUANTA_PROVIDER: YuantaMarketProvider | None = None


def get_yuanta_provider() -> YuantaMarketProvider:
    """Return the singleton YuantaMarketProvider instance."""
    global _YUANTA_PROVIDER
    with _LOCK:
        if _YUANTA_PROVIDER is None:
            _YUANTA_PROVIDER = YuantaMarketProvider()
        return _YUANTA_PROVIDER


def get_market_provider() -> BaseMarketQuoteProvider:
    """Return active market quote provider based on MARKET_QUOTE_PROVIDER env var."""
    global _PUBLIC_PROVIDER
    mode = os.getenv("MARKET_QUOTE_PROVIDER", "public").strip().lower()
    if mode == "yuanta":
        return get_yuanta_provider()
    with _LOCK:
        if _PUBLIC_PROVIDER is None:
            _PUBLIC_PROVIDER = PublicFreeMarketProvider()
        return _PUBLIC_PROVIDER
