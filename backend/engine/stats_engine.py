"""Disposition Performance Statistics Engine (處置前後連續單日統計與個案明細)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.db.models import DailyQuote, DispositionHistory

TZ_TAIPEI = timezone(timedelta(hours=8))

TIMELINE_BUCKETS: list[tuple[str, str]] = [
    ("pre_2d", "處前2日"),
    ("pre_1d", "處前1日"),
    ("disp_1d", "處置第1天"),
    ("disp_2d", "處置第2天"),
    ("disp_3d", "處置第3天"),
    ("disp_4d", "處置第4天"),
    ("disp_5d", "處置第5天"),
    ("disp_6d", "處置第6天"),
    ("disp_7d", "處置第7天"),
    ("post_1d", "出關第1天"),
    ("post_2d", "出關第2天"),
]


def _pct(new_val: Optional[float], old_val: Optional[float]) -> Optional[float]:
    if new_val is None or old_val is None or old_val <= 0:
        return None
    return round(((new_val - old_val) / old_val) * 100.0, 2)


def _daily_return_and_k(
    quote: DailyQuote, fallback_prev_close: Optional[float] = None
) -> tuple[Optional[float], Optional[float]]:
    """Return (single_day_return_pct, open_close_diff_pct) for a single trading day."""
    ret = (
        round(float(quote.change_pct), 2)
        if quote.change_pct is not None
        else _pct(quote.close, quote.prev_close or fallback_prev_close or quote.open)
    )
    oc = (
        round(float(quote.open_close_diff_pct), 2)
        if quote.open_close_diff_pct is not None
        else _pct(quote.close, quote.open)
    )
    return ret, oc


def _aggregate_bucket(
    key: str,
    label: str,
    records: list[tuple[float, float]],
) -> dict[str, Any]:
    """Aggregate (return_pct, open_close_diff_pct) tuples into timeline_stats item."""
    n = len(records)
    if n == 0:
        return {
            "key": key,
            "label": label,
            "avg_return_pct": 0.0,
            "red_k_prob_pct": 0.0,
            "black_k_prob_pct": 0.0,
            "avg_open_close_diff_pct": 0.0,
            "sample_size": 0,
        }

    avg_ret = round(sum(r[0] for r in records) / n, 2)
    avg_oc = round(sum(r[1] for r in records) / n, 2)
    red_count = sum(1 for ret, oc in records if (oc > 0) or (oc == 0 and ret > 0))
    black_count = sum(1 for ret, oc in records if (oc < 0) or (oc == 0 and ret < 0))
    red_prob = round((red_count / n) * 100.0, 1)
    black_prob = round((black_count / n) * 100.0, 1)

    return {
        "key": key,
        "label": label,
        "avg_return_pct": avg_ret,
        "red_k_prob_pct": red_prob,
        "black_k_prob_pct": black_prob,
        "avg_open_close_diff_pct": avg_oc,
        "sample_size": n,
    }


def compute_disposition_performance(
    db: Session,
    market: str = "ALL",
    interval: str = "ALL",
    offense_type: str = "ALL",
    total_days: str = "ALL",
    lookback_days: int = 60,
    since_date: Optional[date] = None,
) -> dict[str, Any]:
    """Compute 11-day consecutive timeline_stats and all matching recent_cases."""
    today = datetime.now(TZ_TAIPEI).date()
    cutoff_date = since_date if since_date is not None else (today - timedelta(days=max(1, lookback_days)))

    stmt = select(DispositionHistory).where(DispositionHistory.start_date >= cutoff_date)
    if market != "ALL":
        stmt = stmt.where(DispositionHistory.market == market)
    if interval != "ALL" and interval.isdigit():
        stmt = stmt.where(DispositionHistory.matching_interval_min == int(interval))
    if offense_type != "ALL":
        stmt = stmt.where(DispositionHistory.offense_type == offense_type)
    if total_days != "ALL" and total_days.isdigit():
        stmt = stmt.where(DispositionHistory.total_days == int(total_days))

    stmt = stmt.order_by(desc(DispositionHistory.start_date))
    cases = list(db.scalars(stmt).all())

    stock_ids = list({c.stock_id for c in cases})
    quotes_by_stock: dict[str, list[DailyQuote]] = {}
    if stock_ids:
        all_quotes = list(
            db.scalars(
                select(DailyQuote)
                .where(DailyQuote.stock_id.in_(stock_ids))
                .order_by(DailyQuote.trade_date.asc())
            ).all()
        )
        for q in all_quotes:
            quotes_by_stock.setdefault(q.stock_id, []).append(q)

    bucket_samples: dict[str, list[tuple[float, float]]] = {k: [] for k, _ in TIMELINE_BUCKETS}
    recent_cases: list[dict[str, Any]] = []

    for case in cases:
        quotes = quotes_by_stock.get(case.stock_id, [])
        pre_quotes = [q for q in quotes if q.trade_date < case.start_date]
        during_quotes = [q for q in quotes if case.start_date <= q.trade_date <= case.end_date]
        post_quotes = [q for q in quotes if q.trade_date > case.end_date]

        base_close = (
            float(case.base_close_price)
            if case.base_close_price
            else (float(pre_quotes[-1].close) if pre_quotes else None)
        )

        # Extract the 9 consecutive single-day quotes
        day_quotes: dict[str, tuple[Optional[DailyQuote], Optional[float]]] = {
            "pre_2d": (
                pre_quotes[-2] if len(pre_quotes) >= 2 else None,
                pre_quotes[-3].close if len(pre_quotes) >= 3 else None,
            ),
            "pre_1d": (
                pre_quotes[-1] if len(pre_quotes) >= 1 else None,
                pre_quotes[-2].close if len(pre_quotes) >= 2 else None,
            ),
            "disp_1d": (
                during_quotes[0] if len(during_quotes) >= 1 else None,
                base_close,
            ),
            "disp_2d": (
                during_quotes[1] if len(during_quotes) >= 2 else None,
                during_quotes[0].close if len(during_quotes) >= 1 else None,
            ),
            "disp_3d": (
                during_quotes[2] if len(during_quotes) >= 3 else None,
                during_quotes[1].close if len(during_quotes) >= 2 else None,
            ),
            "disp_4d": (
                during_quotes[3] if len(during_quotes) >= 4 else None,
                during_quotes[2].close if len(during_quotes) >= 3 else None,
            ),
            "disp_5d": (
                during_quotes[4] if len(during_quotes) >= 5 else None,
                during_quotes[3].close if len(during_quotes) >= 4 else None,
            ),
            "disp_6d": (
                during_quotes[5] if len(during_quotes) >= 6 else None,
                during_quotes[4].close if len(during_quotes) >= 5 else None,
            ),
            "disp_7d": (
                during_quotes[6] if len(during_quotes) >= 7 else None,
                during_quotes[5].close if len(during_quotes) >= 6 else None,
            ),
            "post_1d": (
                post_quotes[0] if len(post_quotes) >= 1 else None,
                during_quotes[-1].close if during_quotes else base_close,
            ),
            "post_2d": (
                post_quotes[1] if len(post_quotes) >= 2 else None,
                post_quotes[0].close if len(post_quotes) >= 1 else None,
            ),
        }

        case_returns: dict[str, Optional[float]] = {}
        for key, _ in TIMELINE_BUCKETS:
            q_obj, prev_ref = day_quotes[key]
            if q_obj is not None:
                ret, oc = _daily_return_and_k(q_obj, prev_ref)
                case_returns[key] = ret
                if ret is not None and oc is not None:
                    bucket_samples[key].append((ret, oc))
            else:
                case_returns[key] = None

        disp_total_pct = (
            _pct(during_quotes[-1].close, base_close or during_quotes[0].open)
            if during_quotes
            else None
        )
        recent_cases.append(
            {
                "stock_id": case.stock_id,
                "stock_name": case.stock_name,
                "market": case.market,
                "matching_interval_min": case.matching_interval_min,
                "offense_type": case.offense_type,
                "period": f"{case.start_date.strftime('%m/%d')}~{case.end_date.strftime('%m/%d')}",
                "pre_2d_pct": case_returns["pre_2d"],
                "pre_1d_pct": case_returns["pre_1d"],
                "disp_1d_pct": case_returns["disp_1d"],
                "disp_2d_pct": case_returns["disp_2d"],
                "disp_3d_pct": case_returns["disp_3d"],
                "disp_4d_pct": case_returns["disp_4d"],
                "disp_5d_pct": case_returns["disp_5d"],
                "disp_6d_pct": case_returns["disp_6d"],
                "disp_7d_pct": case_returns["disp_7d"],
                "disp_total_pct": disp_total_pct,
                "post_1d_pct": case_returns["post_1d"],
                "post_2d_pct": case_returns["post_2d"],
            }
        )

    timeline_stats = [
        _aggregate_bucket(key, label, bucket_samples[key]) for key, label in TIMELINE_BUCKETS
    ]
    date_from = min((c.start_date for c in cases), default=None)
    date_to = max((c.start_date for c in cases), default=None)

    return {
        "filters": {
            "market": market,
            "interval": interval,
            "offense_type": offense_type,
            "total_days": total_days,
            "lookback_days": lookback_days,
            "since_date": since_date.isoformat() if since_date else None,
        },
        "sample_count": len(cases),
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
        "timeline_stats": timeline_stats,
        "recent_cases": recent_cases,
    }
