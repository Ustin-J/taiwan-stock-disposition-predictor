"""CRUD and upsert helpers for all database tables."""

from __future__ import annotations

from datetime import date
from typing import Any, Optional, TypeVar

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.db.models import Alert, AttentionHistory, DailyQuote, DispositionHistory

ModelT = TypeVar("ModelT", DailyQuote, AttentionHistory, DispositionHistory, Alert)


def _apply_fields(instance: ModelT, data: dict[str, Any], exclude: set[str] | None = None) -> None:
    skip = exclude or set()
    for key, value in data.items():
        if key not in skip and hasattr(instance, key):
            setattr(instance, key, value)


def upsert_daily_quote(db: Session, data: dict[str, Any]) -> DailyQuote:
    """Insert or update a DailyQuote keyed by (stock_id, trade_date)."""
    stmt = select(DailyQuote).where(
        DailyQuote.stock_id == data["stock_id"],
        DailyQuote.trade_date == data["trade_date"],
    )
    existing = db.execute(stmt).scalar_one_or_none()
    if existing is not None:
        _apply_fields(existing, data, exclude={"id", "created_at"})
        return existing
    obj = DailyQuote(**data)
    db.add(obj)
    return obj


def bulk_upsert_daily_quotes(db: Session, rows: list[dict[str, Any]]) -> int:
    """Upsert a batch of DailyQuote dicts and commit."""
    if not rows:
        return 0
    for row in rows:
        upsert_daily_quote(db, row)
    db.commit()
    return len(rows)


def upsert_attention_history(db: Session, data: dict[str, Any]) -> AttentionHistory:
    """Insert or update an AttentionHistory keyed by (stock_id, announce_date)."""
    stmt = select(AttentionHistory).where(
        AttentionHistory.stock_id == data["stock_id"],
        AttentionHistory.announce_date == data["announce_date"],
    )
    existing = db.execute(stmt).scalar_one_or_none()
    if existing is not None:
        # Merge multiple clauses on the same trading day into a single record
        merged_reason = existing.reason or ""
        new_reason = data.get("reason") or ""
        if new_reason and new_reason not in merged_reason:
            merged_reason = f"{merged_reason}；{new_reason}" if merged_reason else new_reason
        if existing.clause_code == 1 or data.get("clause_code") == 1:
            data = {**data, "clause": "第一款", "clause_code": 1}
        data = {**data, "reason": merged_reason}
        _apply_fields(existing, data, exclude={"id", "created_at"})
        return existing
    obj = AttentionHistory(**data)
    db.add(obj)
    return obj


def bulk_upsert_attention_history(db: Session, rows: list[dict[str, Any]]) -> int:
    """Upsert a batch of AttentionHistory dicts keyed by (stock_id, announce_date) and commit."""
    if not rows:
        return 0
    deduped: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = (row["stock_id"], row["announce_date"])
        if key in deduped:
            prev = deduped[key]
            prev_reason = prev.get("reason") or ""
            new_reason = row.get("reason") or ""
            if new_reason and new_reason not in prev_reason:
                row["reason"] = f"{prev_reason}；{new_reason}" if prev_reason else new_reason
            if prev.get("clause_code") == 1 or row.get("clause_code") == 1:
                row["clause"] = "第一款"
                row["clause_code"] = 1
        deduped[key] = row
    for row in deduped.values():
        upsert_attention_history(db, row)
    db.commit()
    return len(deduped)


def upsert_disposition_history(db: Session, data: dict[str, Any]) -> DispositionHistory:
    """Insert or update a DispositionHistory keyed by (stock_id, start_date)."""
    stmt = select(DispositionHistory).where(
        DispositionHistory.stock_id == data["stock_id"],
        DispositionHistory.start_date == data["start_date"],
    )
    existing = db.execute(stmt).scalar_one_or_none()
    if existing is not None:
        _apply_fields(existing, data, exclude={"id", "created_at"})
        return existing
    obj = DispositionHistory(**data)
    db.add(obj)
    return obj


def bulk_upsert_disposition_history(db: Session, rows: list[dict[str, Any]]) -> int:
    """Upsert a batch of DispositionHistory dicts and commit."""
    if not rows:
        return 0
    deduped: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = (row["stock_id"], row["start_date"])
        deduped[key] = row
    for row in deduped.values():
        upsert_disposition_history(db, row)
    db.commit()
    return len(deduped)


def upsert_alert(db: Session, data: dict[str, Any]) -> tuple[Alert, bool]:
    """Insert an Alert with daily deduplication on (stock_id, alert_type, trigger_date).

    Returns (alert, created) where created is True only if newly inserted.
    """
    stmt = select(Alert).where(
        Alert.stock_id == data["stock_id"],
        Alert.alert_type == data["alert_type"],
        Alert.trigger_date == data["trigger_date"],
    )
    existing = db.execute(stmt).scalar_one_or_none()
    if existing is not None:
        return existing, False
    obj = Alert(**data)
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj, True


def get_latest_trade_date(db: Session) -> Optional[date]:
    """Return the most recent trade_date in daily_quotes."""
    return db.execute(select(func.max(DailyQuote.trade_date))).scalar_one_or_none()


def get_latest_quote(db: Session, stock_id: str) -> Optional[DailyQuote]:
    """Return the latest DailyQuote for a given stock_id."""
    stmt = (
        select(DailyQuote)
        .where(DailyQuote.stock_id == stock_id)
        .order_by(DailyQuote.trade_date.desc())
        .limit(1)
    )
    return db.execute(stmt).scalar_one_or_none()


def get_stock_quotes(
    db: Session, stock_id: str, limit: int = 60, ascending: bool = True
) -> list[DailyQuote]:
    """Return recent DailyQuote rows for a stock."""
    stmt = (
        select(DailyQuote)
        .where(DailyQuote.stock_id == stock_id)
        .order_by(DailyQuote.trade_date.desc())
        .limit(limit)
    )
    rows = list(db.execute(stmt).scalars().all())
    if ascending:
        rows.reverse()
    return rows


def get_active_dispositions(
    db: Session,
    market: str = "ALL",
    interval: Optional[int] = None,
    offense_type: str = "ALL",
) -> list[DispositionHistory]:
    """Return active disposition records matching optional filters."""
    stmt = select(DispositionHistory).where(DispositionHistory.is_active.is_(True))
    if market and market != "ALL":
        stmt = stmt.where(DispositionHistory.market == market)
    if interval is not None:
        stmt = stmt.where(DispositionHistory.matching_interval_min == interval)
    if offense_type and offense_type != "ALL":
        stmt = stmt.where(DispositionHistory.offense_type == offense_type)
    stmt = stmt.order_by(DispositionHistory.end_date.asc(), DispositionHistory.stock_id.asc())
    return list(db.execute(stmt).scalars().all())


def get_recent_attentions(
    db: Session,
    announce_date: Optional[date] = None,
    market: str = "ALL",
) -> list[AttentionHistory]:
    """Return AttentionHistory rows for a date (defaults to latest available)."""
    target_date = announce_date
    if target_date is None:
        target_date = db.execute(select(func.max(AttentionHistory.announce_date))).scalar_one_or_none()
    if target_date is None:
        return []
    stmt = select(AttentionHistory).where(AttentionHistory.announce_date == target_date)
    if market and market != "ALL":
        stmt = stmt.where(AttentionHistory.market == market)
    stmt = stmt.order_by(AttentionHistory.consecutive_days.desc(), AttentionHistory.stock_id.asc())
    return list(db.execute(stmt).scalars().all())


def get_alerts(db: Session, unread_only: bool = False, limit: int = 50) -> list[Alert]:
    """Return recent alerts ordered newest first."""
    stmt = select(Alert)
    if unread_only:
        stmt = stmt.where(Alert.is_read.is_(False))
    stmt = stmt.order_by(Alert.triggered_at.desc(), Alert.id.desc()).limit(limit)
    return list(db.execute(stmt).scalars().all())


def get_unread_alerts_count(db: Session) -> int:
    """Return count of unread alerts."""
    stmt = select(func.count(Alert.id)).where(Alert.is_read.is_(False))
    return int(db.execute(stmt).scalar_one() or 0)


def mark_alert_read(db: Session, alert_id: int) -> Optional[Alert]:
    """Mark a single alert as read."""
    alert = db.get(Alert, alert_id)
    if alert is None:
        return None
    alert.is_read = True
    db.commit()
    db.refresh(alert)
    return alert


def mark_all_alerts_read(db: Session) -> int:
    """Mark all unread alerts as read and return updated row count."""
    stmt = update(Alert).where(Alert.is_read.is_(False)).values(is_read=True)
    result = db.execute(stmt)
    db.commit()
    return int(result.rowcount or 0)


_LAST_ACTIVE_REFRESH_DATE: Optional[date] = None


def refresh_disposition_active_flags(db: Session, as_of_date: date) -> int:
    """Update is_active on DispositionHistory based on start_date <= as_of_date <= end_date."""
    global _LAST_ACTIVE_REFRESH_DATE
    deactivated = db.execute(
        update(DispositionHistory)
        .where(
            DispositionHistory.is_active.is_(True),
            (DispositionHistory.end_date < as_of_date) | (DispositionHistory.start_date > as_of_date),
        )
        .values(is_active=False)
    )
    activated = db.execute(
        update(DispositionHistory)
        .where(
            DispositionHistory.is_active.is_(False),
            DispositionHistory.start_date <= as_of_date,
            DispositionHistory.end_date >= as_of_date,
        )
        .values(is_active=True)
    )
    db.commit()
    _LAST_ACTIVE_REFRESH_DATE = as_of_date
    return int((deactivated.rowcount or 0) + (activated.rowcount or 0))


def ensure_active_flags_for_today(db: Session, as_of_date: date) -> None:
    """Refresh DispositionHistory.is_active once per Taiwan calendar day rollover."""
    if _LAST_ACTIVE_REFRESH_DATE != as_of_date:
        refresh_disposition_active_flags(db, as_of_date)
