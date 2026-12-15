"""Abstract base class for market quote providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseMarketQuoteProvider(ABC):
    """Abstract interface for Taiwan & global market quote providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Identifier of this provider (e.g. 'public', 'yuanta')."""

    @abstractmethod
    def get_overview(self) -> dict[str, Any]:
        """Return overview data for TAIEX and TXF."""

    @abstractmethod
    def get_intraday(self) -> dict[str, Any]:
        """Return intraday curve points and summary info."""

    @abstractmethod
    def get_sectors(self) -> dict[str, Any]:
        """Return all 32 TWSE sector indices with change_pct, amount_billion, weight_pct."""

    @abstractmethod
    def get_global(self) -> dict[str, Any]:
        """Return all 14 global indices & futures."""

    def push_quote(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Accept pushed realtime quote (used by YuantaMarketProvider)."""
        raise NotImplementedError(f"Provider '{self.provider_name}' does not accept push quotes.")
