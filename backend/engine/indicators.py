"""Technical indicator calculations (MA20, MA20 slope, Bollinger Bands & position)."""

from __future__ import annotations

import math
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import DailyQuote


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _std_pop(values: list[float], mean_val: float) -> float:
    """Population standard deviation (matches pandas std(ddof=0) / standard BB)."""
    variance = sum((x - mean_val) ** 2 for x in values) / len(values)
    return math.sqrt(variance)


def compute_indicators_series(closes: list[float]) -> list[dict[str, Optional[float]]]:
    """Compute MA20, MA20 slope (%), BB upper/lower, and BB position (-10..+10) for a close series.

    Args:
        closes: List of closing prices ordered oldest-to-newest.

    Returns:
        List of indicator dicts aligned 1:1 with ``closes``.
    """
    results: list[dict[str, Optional[float]]] = []
    prev_ma20: Optional[float] = None

    for idx, close in enumerate(closes):
        if idx < 19:
            results.append(
                {
                    "ma20": None,
                    "ma20_slope": None,
                    "bb_upper": None,
                    "bb_lower": None,
                    "bb_position": None,
                }
            )
            continue

        window = closes[idx - 19 : idx + 1]
        ma20 = _mean(window)
        std20 = _std_pop(window, ma20)
        bb_upper = ma20 + 2.0 * std20
        bb_lower = ma20 - 2.0 * std20

        if prev_ma20 is not None and prev_ma20 > 0:
            ma20_slope = round(((ma20 - prev_ma20) / prev_ma20) * 100.0, 2)
        else:
            ma20_slope = None

        if std20 > 0:
            raw_pos = ((close - ma20) / (2.0 * std20)) * 10.0
            bb_position = round(max(-12.0, min(12.0, raw_pos)), 2)
        else:
            bb_position = 0.0

        results.append(
            {
                "ma20": round(ma20, 2),
                "ma20_slope": ma20_slope,
                "bb_upper": round(bb_upper, 2),
                "bb_lower": round(bb_lower, 2),
                "bb_position": bb_position,
            }
        )
        prev_ma20 = ma20

    return results


def compute_latest_indicators(closes: list[float]) -> dict[str, Optional[float]]:
    """Return only the latest indicator dict for a close price series."""
    if not closes:
        return {
            "ma20": None,
            "ma20_slope": None,
            "bb_upper": None,
            "bb_lower": None,
            "bb_position": None,
        }
    return compute_indicators_series(closes)[-1]


def update_quote_indicators(db: Session, stock_id: Optional[str] = None) -> int:
    """Recompute and persist technical indicators on ``daily_quotes`` rows.

    Args:
        db: SQLAlchemy session.
        stock_id: Optional single ticker to update; updates all tickers if omitted.

    Returns:
        Number of quote rows updated.
    """
    if stock_id:
        stock_ids = [stock_id]
    else:
        stock_ids = list(db.scalars(select(DailyQuote.stock_id).distinct()).all())

    updated = 0
    for sid in stock_ids:
        quotes = list(
            db.scalars(
                select(DailyQuote)
                .where(DailyQuote.stock_id == sid)
                .order_by(DailyQuote.trade_date.asc())
            ).all()
        )
        if not quotes:
            continue

        closes = [float(q.close) for q in quotes]
        series = compute_indicators_series(closes)

        for i, (q, ind) in enumerate(zip(quotes, series)):
            changed = False
            for field in ("ma20", "ma20_slope", "bb_upper", "bb_lower", "bb_position"):
                new_val = ind[field]
                if getattr(q, field) != new_val:
                    setattr(q, field, new_val)
                    changed = True

            if q.prev_close is None and i > 0:
                q.prev_close = quotes[i - 1].close
                changed = True
            if q.change_pct is None and q.prev_close and q.prev_close > 0:
                q.change_pct = round(((q.close - q.prev_close) / q.prev_close) * 100.0, 2)
                changed = True
            if q.open_close_diff_pct is None and q.open and q.open > 0:
                q.open_close_diff_pct = round(((q.close - q.open) / q.open) * 100.0, 2)
                changed = True

            if changed:
                updated += 1

    db.commit()
    return updated
