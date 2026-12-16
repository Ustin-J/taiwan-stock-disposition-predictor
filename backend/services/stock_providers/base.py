"""Abstract base class for individual stock quote & orderbook providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional


class BaseStockQuoteProvider(ABC):
    """Abstract interface for individual Taiwan stock quote & 5-level orderbook providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Identifier of this provider (e.g. 'public', 'yuanta')."""

    @abstractmethod
    def get_stock_intraday(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        """Return realtime quote summary + 1m intraday curve points for a stock."""

    @abstractmethod
    def get_stock_orderbook(
        self, stock_id: str, market_hint: Optional[str] = None
    ) -> dict[str, Any]:
        """Return 5-level bid/ask orderbook for a stock."""

    def push_tick(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Accept pushed realtime tick (used by YuantaStockProvider)."""
        raise NotImplementedError(
            f"Provider '{self.provider_name}' does not accept push ticks."
        )

    def push_orderbook(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Accept pushed 5-level orderbook (used by YuantaStockProvider)."""
        raise NotImplementedError(
            f"Provider '{self.provider_name}' does not accept push orderbooks."
        )
