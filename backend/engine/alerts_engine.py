"""Strategy Alert Detector (浪子回頭 / 東山再起 / 聽牌達標 / 即將出關)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.db.models import Alert, DailyQuote, DispositionHistory
from backend.engine.tingpai import evaluate_predictions

TZ_TAIPEI = timezone(timedelta(hours=8))


def count_business_days(start_exclusive: date, end_inclusive: date) -> int:
    """Count weekdays (Mon-Fri) in (start_exclusive, end_inclusive]."""
    if end_inclusive <= start_exclusive:
        return 0
    days = 0
    cur = start_exclusive + timedelta(days=1)
    while cur <= end_inclusive:
        if cur.weekday() < 5:
            days += 1
        cur += timedelta(days=1)
    return days


def _alert_to_dict(alert: Alert) -> dict[str, Any]:
    ts = alert.triggered_at
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=TZ_TAIPEI)
    return {
        "id": alert.id,
        "stock_id": alert.stock_id,
        "stock_name": alert.stock_name,
        "market": alert.market,
        "alert_type": alert.alert_type,
        "severity": alert.severity,
        "title": alert.title,
        "message": alert.message,
        "trigger_value": alert.trigger_value,
        "threshold_value": alert.threshold_value,
        "triggered_at": ts.astimezone(TZ_TAIPEI).isoformat(timespec="seconds"),
        "is_read": bool(alert.is_read),
    }


def _create_alert_if_new(
    db: Session,
    *,
    stock_id: str,
    stock_name: str,
    market: str,
    alert_type: str,
    severity: str,
    title: str,
    message: str,
    trigger_value: Optional[float],
    threshold_value: Optional[float],
    trigger_date: date,
    metadata_json: Optional[dict[str, Any]] = None,
) -> Optional[Alert]:
    existing = db.scalar(
        select(Alert).where(
            Alert.stock_id == stock_id,
            Alert.alert_type == alert_type,
            Alert.trigger_date == trigger_date,
        )
    )
    if existing is not None:
        return None

    alert = Alert(
        stock_id=stock_id,
        stock_name=stock_name,
        market=market,
        alert_type=alert_type,
        severity=severity,
        title=title,
        message=message,
        trigger_value=trigger_value,
        threshold_value=threshold_value,
        trigger_date=trigger_date,
        triggered_at=datetime.now(TZ_TAIPEI),
        is_read=False,
        metadata_json=metadata_json,
    )
    db.add(alert)
    db.flush()
    return alert


def evaluate_all_alerts(
    db: Session,
    realtime_overrides: Optional[dict[str, dict[str, Any]]] = None,
    ref_date: Optional[date] = None,
) -> list[dict[str, Any]]:
    """Evaluate all 4 strategy alert rules and persist new alerts with daily deduplication.

    Returns:
        List of newly created alert dicts.
    """
    latest_quote_date = db.scalar(select(DailyQuote.trade_date).order_by(desc(DailyQuote.trade_date)).limit(1))
    trigger_date = ref_date or latest_quote_date or datetime.now(TZ_TAIPEI).date()
    overrides = realtime_overrides or {}
    created_alerts: list[Alert] = []

    # 1. Evaluate active dispositions for PRODIGAL_RETURN, COMEBACK, UPCOMING_RELEASE
    active_disps = list(
        db.scalars(select(DispositionHistory).where(DispositionHistory.is_active.is_(True))).all()
    )

    for disp in active_disps:
        quotes = list(
            db.scalars(
                select(DailyQuote)
                .where(DailyQuote.stock_id == disp.stock_id)
                .order_by(DailyQuote.trade_date.asc())
            ).all()
        )
        latest_q = quotes[-1] if quotes else None
        rt = overrides.get(disp.stock_id, {})

        current_price = float(
            rt.get("price") or (latest_q.close if latest_q else None) or disp.base_close_price or 0.0
        )
        daily_change_pct = float(
            rt.get("change_pct")
            if rt.get("change_pct") is not None
            else (latest_q.change_pct if latest_q and latest_q.change_pct is not None else 0.0)
        )
        base_price = float(disp.base_close_price or 0.0)

        if base_price <= 0 or current_price <= 0:
            continue

        cum_return_pct = round(((current_price - base_price) / base_price) * 100.0, 2)
        ma20_slope = float(latest_q.ma20_slope) if latest_q and latest_q.ma20_slope is not None else None
        bb_position = float(latest_q.bb_position) if latest_q and latest_q.bb_position is not None else None
        meta = {
            "base_close_price": base_price,
            "current_price": current_price,
            "cumulative_return_pct": cum_return_pct,
            "ma20_slope": ma20_slope,
            "bb_position": bb_position,
        }

        # Rule A: PRODIGAL_RETURN (浪子回頭) <= -10.0%
        if cum_return_pct <= -10.0:
            alert = _create_alert_if_new(
                db,
                stock_id=disp.stock_id,
                stock_name=disp.stock_name,
                market=disp.market,
                alert_type="PRODIGAL_RETURN",
                severity="CRITICAL",
                title=f"【浪子回頭】{disp.stock_name}({disp.stock_id})",
                message=f"{disp.stock_name}({disp.stock_id}) 目前處置後已跌 {abs(cum_return_pct):.1f}%，達回檔觀察區！",
                trigger_value=cum_return_pct,
                threshold_value=-10.0,
                trigger_date=trigger_date,
                metadata_json=meta,
            )
            if alert:
                created_alerts.append(alert)

        # Rule B: COMEBACK (東山再起) - had drawdown <= -5% during disposition, now recovering
        during_quotes = [q for q in quotes if disp.start_date <= q.trade_date <= trigger_date]
        min_during_close = min((float(q.close) for q in during_quotes), default=current_price)
        max_drawdown_pct = ((min_during_close - base_price) / base_price) * 100.0
        if max_drawdown_pct <= -5.0 and (cum_return_pct >= 0.0 or (daily_change_pct >= 3.0 and cum_return_pct > -3.0)):
            alert = _create_alert_if_new(
                db,
                stock_id=disp.stock_id,
                stock_name=disp.stock_name,
                market=disp.market,
                alert_type="COMEBACK",
                severity="WARNING",
                title=f"【東山再起】{disp.stock_name}({disp.stock_id})",
                message=(
                    f"{disp.stock_name}({disp.stock_id}) 處置期間回檔後強勢反彈，"
                    f"目前累計 {cum_return_pct:+.1f}%！"
                ),
                trigger_value=cum_return_pct,
                threshold_value=0.0,
                trigger_date=trigger_date,
                metadata_json=meta,
            )
            if alert:
                created_alerts.append(alert)

        # Rule C: UPCOMING_RELEASE (即將出關) - remaining_days <= 2 and drawdown <= -5.0%
        remaining_days = count_business_days(trigger_date, disp.end_date)
        if 0 < remaining_days <= 2 and cum_return_pct <= -5.0:
            alert = _create_alert_if_new(
                db,
                stock_id=disp.stock_id,
                stock_name=disp.stock_name,
                market=disp.market,
                alert_type="UPCOMING_RELEASE",
                severity="INFO",
                title=f"【即將出關】{disp.stock_name}({disp.stock_id})",
                message=(
                    f"{disp.stock_name}({disp.stock_id}) 剩餘 {remaining_days} 個交易日出關，"
                    f"處置累計 {cum_return_pct:+.1f}%，留意出關行情！"
                ),
                trigger_value=float(remaining_days),
                threshold_value=2.0,
                trigger_date=trigger_date,
                metadata_json=meta,
            )
            if alert:
                created_alerts.append(alert)

    # 2. Evaluate TINGPAI_REACHED (聽牌達標) — ONLY for days_to_disposition == 1
    preds = evaluate_predictions(db, realtime_overrides=overrides)
    for item in preds.get("items", []):
        if item.get("days_to_disposition", 99) != 1 or not item.get("is_tingpai_reached"):
            continue
        sid = item["stock_id"]
        sname = item["stock_name"]
        alert = _create_alert_if_new(
            db,
            stock_id=sid,
            stock_name=sname,
            market=item["market"],
            alert_type="TINGPAI_REACHED",
            severity="CRITICAL",
            title=f"【聽牌達標】{sname}({sid})",
            message=(
                f"{sname}({sid}) 價量已達處置門檻（{item['trigger_rule']}），"
                f"預估明日進入 {item['predicted_interval_min']}分盤處置（關{item.get('predicted_total_days', 5)}天）！"
            ),
            trigger_value=item["current_price"],
            threshold_value=item["trigger_price"],
            trigger_date=trigger_date,
            metadata_json={
                "trigger_price": item["trigger_price"],
                "current_price": item["current_price"],
                "trigger_rule": item["trigger_rule"],
                "predicted_interval_min": item["predicted_interval_min"],
            },
        )
        if alert:
            created_alerts.append(alert)

    if created_alerts:
        db.commit()
        for a in created_alerts:
            db.refresh(a)

    return [_alert_to_dict(a) for a in created_alerts]
