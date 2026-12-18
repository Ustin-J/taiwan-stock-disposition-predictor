"""Strategy Alerts Engine — Scenario A (Official Announcements) & Scenario B (Intraday Signals)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import desc, select, update
from sqlalchemy.orm import Session

from backend.db.crud import ensure_active_flags_for_today
from backend.db.models import Alert, DailyQuote, DispositionHistory
from backend.engine.tingpai import evaluate_predictions, is_taiwan_market_open

TZ_TAIPEI = timezone(timedelta(hours=8))

ALLOWED_ALERT_TYPES = {
    "STRATEGY_SIGNAL",
    "SUNSET_DROP",
    "PRODIGAL_RETURN",
    "MA20_PULLBACK",
    "COMEBACK",
    "OFFICIAL_DISPOSITION",
    "PREDICTION_REACHED",
    "TINGPAI_REACHED",
    "VOLUME_SPIKE",
}

INTRADAY_VOICE_ALERT_TYPES = {
    "VOLUME_SPIKE",
    "SUNSET_DROP",
    "PRODIGAL_RETURN",
    "MA20_PULLBACK",
    "COMEBACK",
    "PREDICTION_REACHED",
    "TINGPAI_REACHED",
    "BUY_SIGNAL",
    "SELL_SIGNAL",
}

_PREDICTION_SCENARIO_LABELS = {
    "price_only": "只看價",
    "volume_only": "只看量",
    "price_and_volume": "價+量都要",
    "price_or_volume": "價或量中一",
}

_DIGIT_ZH = {
    "0": "零",
    "1": "一",
    "2": "二",
    "3": "三",
    "4": "四",
    "5": "五",
    "6": "六",
    "7": "七",
    "8": "八",
    "9": "九",
}


def digits_to_chinese(code: str) -> str:
    return "".join(_DIGIT_ZH.get(ch, ch) for ch in (code or "").strip())


def _days_to_zh(days: int) -> str:
    return {5: "五", 7: "七", 10: "十", 12: "十二"}.get(days, str(days))


def _taipei_now() -> datetime:
    return datetime.now(TZ_TAIPEI)


def compute_ma20_pullback(
    quotes: list[DailyQuote],
    current_price: float,
    effective_quote_date: Optional[date] = None,
    intraday_low: Optional[float] = None,
) -> tuple[Optional[float], Optional[float], bool]:
    """Compute 20MA, distance to 20MA (%), and 柳暗花明 pullback flag."""
    closes_by_date: dict[date, float] = {}
    for q in quotes:
        if q.close is not None and float(q.close) > 0:
            closes_by_date[q.trade_date] = float(q.close)

    if current_price > 0:
        eff_date = effective_quote_date or (max(closes_by_date.keys()) if closes_by_date else None)
        if eff_date is not None:
            closes_by_date[eff_date] = float(current_price)

    sorted_dates = sorted(closes_by_date.keys())
    if len(sorted_dates) < 20 or current_price <= 0:
        return None, None, False

    last_20_closes = [closes_by_date[d] for d in sorted_dates[-20:]]
    ma20 = round(sum(last_20_closes) / 20.0, 2)
    if ma20 <= 0:
        return None, None, False

    dist_pct = round(((float(current_price) - ma20) / ma20) * 100.0, 2)
    in_band = -2.0 <= dist_pct <= 2.0
    touched_from_above = bool(
        intraday_low is not None
        and intraday_low > 0
        and intraday_low <= ma20
        and dist_pct >= -2.0
    )
    return ma20, dist_pct, bool(in_band or touched_from_above)


def count_business_days(start_date: date, end_date: date) -> int:
    """Count weekdays in [start_date + 1, end_date]."""
    if end_date <= start_date:
        return 0
    days = 0
    cur = start_date + timedelta(days=1)
    while cur <= end_date:
        if cur.weekday() < 5:
            days += 1
        cur += timedelta(days=1)
    return days


def _build_event_key(alert: Alert) -> str:
    meta = alert.metadata_json or {}
    if meta.get("event_key"):
        return str(meta["event_key"])
    prefix_map = {
        "OFFICIAL_DISPOSITION": "official_disp",
        "OFFICIAL_ATTENTION": "official_att",
        "SUNSET_DROP": "SUNSET_DROP",
        "PRODIGAL_RETURN": "prodigal",
        "MA20_PULLBACK": "ma20_pullback",
        "COMEBACK": "comeback",
        "PREDICTION_REACHED": "pred_reached",
        "TINGPAI_REACHED": "tingpai",
    }
    prefix = prefix_map.get(alert.alert_type, alert.alert_type.lower())
    ref_d = meta.get("event_date") or alert.trigger_date.isoformat()
    return f"{prefix}_{alert.stock_id}_{ref_d}"


def _build_speech_text(alert: Alert) -> str:
    meta = alert.metadata_json or {}
    if meta.get("speech_text"):
        return str(meta["speech_text"])
    zh_code = digits_to_chinese(alert.stock_id)
    if alert.alert_type == "OFFICIAL_DISPOSITION":
        days_zh = _days_to_zh(int(meta.get("total_days") or 5))
        return f"{alert.stock_name}，{zh_code}，官方公告確定處置，關{days_zh}天"
    if alert.alert_type == "OFFICIAL_ATTENTION":
        return f"{alert.stock_name}，{zh_code}，官方列入注意股"
    if alert.alert_type == "VOLUME_SPIKE":
        return f"{alert.stock_name}，盤中爆量"
    if alert.alert_type == "SUNSET_DROP":
        return f"{alert.stock_name}，{zh_code}，日落西山"
    if alert.alert_type == "PRODIGAL_RETURN":
        return f"{alert.stock_name}，{zh_code}，浪子回頭"
    if alert.alert_type == "MA20_PULLBACK":
        return f"{alert.stock_name}，{zh_code}，柳暗花明"
    if alert.alert_type == "COMEBACK":
        return f"{alert.stock_name}，{zh_code}，東山再起"
    if alert.alert_type == "PREDICTION_REACHED":
        return f"{alert.stock_name}，{zh_code}，盤中已達處置門檻"
    if alert.alert_type == "TINGPAI_REACHED":
        return f"{alert.stock_name}，{zh_code}，盤中達到處置門檻"
    return f"{alert.stock_name}，{zh_code}，有新策略通知"


def _alert_to_dict(alert: Alert) -> dict[str, Any]:
    triggered_at = alert.triggered_at
    if triggered_at.tzinfo is None:
        triggered_at = triggered_at.replace(tzinfo=TZ_TAIPEI)
    meta = alert.metadata_json or {}
    is_voice = (
        alert.alert_type in INTRADAY_VOICE_ALERT_TYPES
        and bool(meta.get("voice_enabled", True))
        and not bool(meta.get("silent", False))
    )
    return {
        "id": alert.id,
        "stock_id": alert.stock_id,
        "stock_name": alert.stock_name,
        "market": alert.market,
        "alert_type": alert.alert_type,
        "event_key": _build_event_key(alert),
        "silent": not is_voice,
        "voice_enabled": is_voice,
        "speech_text": _build_speech_text(alert) if is_voice else None,
        "severity": alert.severity,
        "title": alert.title,
        "message": alert.message,
        "trigger_value": alert.trigger_value,
        "threshold_value": alert.threshold_value,
        "triggered_at": triggered_at.astimezone(TZ_TAIPEI).isoformat(timespec="seconds"),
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
    metadata_json: dict[str, Any],
) -> Optional[Alert]:
    if alert_type not in ALLOWED_ALERT_TYPES:
        return None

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
        triggered_at=_taipei_now(),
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
    """Evaluate Scenario A (Official Announcements) & Scenario B (Intraday Signals 09:00-13:30)."""
    now_tw = _taipei_now()
    today_tw = ref_date or now_tw.date()
    overrides = realtime_overrides or {}
    created_alerts: list[Alert] = []

    # ------------------------------------------------------------------
    # Scenario A: Official TWSE / TPEx Announcements (Highest Priority)
    # ------------------------------------------------------------------
    latest_disp_ann = db.scalar(
        select(DispositionHistory.announce_date)
        .order_by(desc(DispositionHistory.announce_date))
        .limit(1)
    )
    announced_disp_ids: set[str] = set()
    if latest_disp_ann and latest_disp_ann >= today_tw - timedelta(days=2):
        new_disps = list(
            db.scalars(
                select(DispositionHistory)
                .where(DispositionHistory.announce_date == latest_disp_ann)
                .order_by(DispositionHistory.stock_id.asc())
            ).all()
        )
        for d in new_disps:
            announced_disp_ids.add(d.stock_id)
            zh_code = digits_to_chinese(d.stock_id)
            days_zh = _days_to_zh(d.total_days)
            period_str = f"{d.start_date.strftime('%m/%d')} ~ {d.end_date.strftime('%m/%d')}"
            event_key = f"official_disp_{d.stock_id}_{d.start_date.isoformat()}"
            speech_text = f"{d.stock_name}，{zh_code}，官方公告確定處置，關{days_zh}天"
            alert = _create_alert_if_new(
                db,
                stock_id=d.stock_id,
                stock_name=d.stock_name,
                market=d.market,
                alert_type="OFFICIAL_DISPOSITION",
                severity="CRITICAL",
                title=f"【官方確定處置】{d.stock_name}({d.stock_id})",
                message=(
                    f"處置期間 {period_str} · {d.matching_interval_min}分盤 · "
                    f"關{d.total_days}天（{d.offense_type}）"
                ),
                trigger_value=float(d.total_days),
                threshold_value=None,
                trigger_date=d.announce_date,
                metadata_json={
                    "event_key": event_key,
                    "event_date": d.start_date.isoformat(),
                    "silent": True,
                    "voice_enabled": False,
                    "total_days": d.total_days,
                    "start_date": d.start_date.isoformat(),
                    "end_date": d.end_date.isoformat(),
                },
            )
            if alert:
                created_alerts.append(alert)

    # ------------------------------------------------------------------
    # Scenario B: Intraday Trading Signals ONLY (Mon-Fri 09:00 - 13:30)
    # ------------------------------------------------------------------
    if is_taiwan_market_open(now_tw):
        ensure_active_flags_for_today(db, today_tw)
        active_disps = list(
            db.scalars(
                select(DispositionHistory).where(
                    DispositionHistory.start_date <= today_tw,
                    DispositionHistory.end_date >= today_tw,
                )
            ).all()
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
            zh_code = digits_to_chinese(disp.stock_id)

            # B0: SUNSET_DROP (日落西山 <= -20%)
            if cum_return_pct <= -20.0:
                alert = _create_alert_if_new(
                    db,
                    stock_id=disp.stock_id,
                    stock_name=disp.stock_name,
                    market=disp.market,
                    alert_type="SUNSET_DROP",
                    severity="CRITICAL",
                    title=f"【日落西山】{disp.stock_name}({disp.stock_id})",
                    message=(
                        f"{disp.stock_name}({disp.stock_id}) 處置後累計跌幅已達 "
                        f"{cum_return_pct:.2f}%（≤ -20%），觸發日落西山警示！"
                    ),
                    trigger_value=cum_return_pct,
                    threshold_value=-20.0,
                    trigger_date=today_tw,
                    metadata_json={
                        "event_key": f"SUNSET_DROP_{disp.stock_id}_{today_tw.isoformat()}",
                        "event_date": today_tw.isoformat(),
                        "silent": False,
                        "voice_enabled": True,
                        "speech_text": f"{disp.stock_name}，{zh_code}，日落西山",
                        "cumulative_return_pct": cum_return_pct,
                    },
                )
                if alert:
                    created_alerts.append(alert)

            # B1: PRODIGAL_RETURN (浪子回頭 <= -10%)
            if cum_return_pct <= -10.0:
                alert = _create_alert_if_new(
                    db,
                    stock_id=disp.stock_id,
                    stock_name=disp.stock_name,
                    market=disp.market,
                    alert_type="PRODIGAL_RETURN",
                    severity="CRITICAL",
                    title=f"【浪子回頭】{disp.stock_name}({disp.stock_id})",
                    message=f"{disp.stock_name}({disp.stock_id}) 盤中處置累計已跌 {abs(cum_return_pct):.1f}%，達低接觀察區！",
                    trigger_value=cum_return_pct,
                    threshold_value=-10.0,
                    trigger_date=today_tw,
                    metadata_json={
                        "event_key": f"prodigal_{disp.stock_id}_{today_tw.isoformat()}",
                        "event_date": today_tw.isoformat(),
                        "silent": False,
                        "voice_enabled": True,
                        "speech_text": f"{disp.stock_name}，{zh_code}，浪子回頭",
                        "cumulative_return_pct": cum_return_pct,
                    },
                )
                if alert:
                    created_alerts.append(alert)

            # B1b: MA20_PULLBACK (柳暗花明 - 拉回 20MA 月線支撐區)
            rt_low = rt.get("low")
            rt_date_str = rt.get("quote_date")
            eff_q_date = latest_q.trade_date if latest_q else today_tw
            if rt_date_str:
                try:
                    eff_q_date = date.fromisoformat(str(rt_date_str))
                except ValueError:
                    pass
            elif rt.get("price") is not None:
                eff_q_date = today_tw
            eff_low = float(rt_low) if rt_low is not None and float(rt_low) > 0 else (
                float(latest_q.low)
                if latest_q and latest_q.trade_date == eff_q_date and latest_q.low and float(latest_q.low) > 0
                else None
            )
            ma20_val, dist_ma20_pct, is_ma20_pullback = compute_ma20_pullback(
                quotes,
                current_price,
                effective_quote_date=eff_q_date,
                intraday_low=eff_low,
            )
            if is_ma20_pullback and ma20_val is not None and dist_ma20_pct is not None:
                alert = _create_alert_if_new(
                    db,
                    stock_id=disp.stock_id,
                    stock_name=disp.stock_name,
                    market=disp.market,
                    alert_type="MA20_PULLBACK",
                    severity="WARNING",
                    title=f"【柳暗花明】{disp.stock_id} {disp.stock_name}",
                    message=(
                        f"【柳暗花明】{disp.stock_id} {disp.stock_name} 拉回 20MA 附近"
                        f"（現價 {current_price:.2f} / 20MA {ma20_val:.2f}，距月線 {dist_ma20_pct:+.2f}%）"
                    ),
                    trigger_value=dist_ma20_pct,
                    threshold_value=0.0,
                    trigger_date=today_tw,
                    metadata_json={
                        "event_key": f"ma20_pullback_{disp.stock_id}_{today_tw.isoformat()}",
                        "event_date": today_tw.isoformat(),
                        "silent": False,
                        "voice_enabled": True,
                        "speech_text": f"{disp.stock_name}，{zh_code}，柳暗花明",
                        "ma20": ma20_val,
                        "dist_to_ma20_pct": dist_ma20_pct,
                    },
                )
                if alert:
                    created_alerts.append(alert)

            # B2: COMEBACK (東山再起 - 處置末日或出關轉強翻紅)
            is_last_day = today_tw >= disp.end_date
            during_quotes = [q for q in quotes if disp.start_date <= q.trade_date <= today_tw]
            min_during = min((float(q.close) for q in during_quotes), default=current_price)
            had_drawdown = ((min_during - base_price) / base_price) * 100.0 <= -5.0
            if (is_last_day and daily_change_pct > 0) or (had_drawdown and cum_return_pct >= 0.0 and daily_change_pct > 0):
                alert = _create_alert_if_new(
                    db,
                    stock_id=disp.stock_id,
                    stock_name=disp.stock_name,
                    market=disp.market,
                    alert_type="COMEBACK",
                    severity="WARNING",
                    title=f"【東山再起】{disp.stock_name}({disp.stock_id})",
                    message=f"{disp.stock_name}({disp.stock_id}) 盤中轉強翻紅（{daily_change_pct:+.2f}%），留意出關動能！",
                    trigger_value=daily_change_pct,
                    threshold_value=0.0,
                    trigger_date=today_tw,
                    metadata_json={
                        "event_key": f"comeback_{disp.stock_id}_{today_tw.isoformat()}",
                        "event_date": today_tw.isoformat(),
                        "silent": False,
                        "voice_enabled": True,
                        "speech_text": f"{disp.stock_name}，{zh_code}，東山再起",
                    },
                )
                if alert:
                    created_alerts.append(alert)

        # B3: PREDICTION_REACHED (盤中聽牌達標 - 僅限交易時段且確實突破門檻)
        preds = evaluate_predictions(db, realtime_overrides=overrides)
        created_alerts.extend(
            evaluate_prediction_reached_alerts(db, preds, now_tw=now_tw, commit=False)
        )

    if created_alerts:
        db.commit()
        for a in created_alerts:
            db.refresh(a)

    return [_alert_to_dict(a) for a in created_alerts]


def cleanup_disallowed_alerts(db: Session) -> int:
    """Mark any non-whitelisted unread alerts as read to eliminate noise."""
    res = db.execute(
        update(Alert)
        .where(Alert.is_read.is_(False), ~Alert.alert_type.in_(ALLOWED_ALERT_TYPES))
        .values(is_read=True)
    )
    db.commit()
    return int(res.rowcount or 0)


def evaluate_prediction_reached_alerts(
    db: Session,
    preds: dict[str, Any],
    now_tw: Optional[datetime] = None,
    *,
    commit: bool = True,
) -> list[Alert]:
    """Create PREDICTION_REACHED alerts from pre-evaluated tingpai predictions."""
    ref_now = now_tw or _taipei_now()
    if not is_taiwan_market_open(ref_now):
        return []

    today_tw = ref_now.date()
    active_disp_ids = set(
        db.scalars(
            select(DispositionHistory.stock_id).where(
                DispositionHistory.start_date <= today_tw,
                DispositionHistory.end_date >= today_tw,
            )
        ).all()
    )

    created: list[Alert] = []
    for item in preds.get("items", []):
        sid = str(item.get("stock_id") or "").strip()
        if not sid:
            continue
        if item.get("is_upcoming_disposition") or item.get("is_active_disposition") or sid in active_disp_ids:
            continue
        if item.get("days_to_disposition", 99) != 1 or not item.get("is_tingpai_reached"):
            continue

        # Require confirmed today intraday trade (prevent 09:00 pre-trade prev_close false trigger)
        cur_vol = int(item.get("volume_lots") or item.get("current_volume") or 0)
        if not item.get("is_live_quote", False) or cur_vol <= 0:
            continue
        open_price = item.get("open_price")
        if open_price is not None and float(open_price) <= 0:
            continue
        last_trade_ts_raw = item.get("last_trade_ts")
        quote_source = str(item.get("quote_source") or preds.get("quote_source") or "").lower()
        if quote_source == "yuanta":
            if open_price is None or float(open_price) <= 0:
                continue
            if not last_trade_ts_raw:
                continue
        if last_trade_ts_raw:
            try:
                lt = datetime.fromisoformat(str(last_trade_ts_raw))
                lt_tw = lt.replace(tzinfo=TZ_TAIPEI) if lt.tzinfo is None else lt.astimezone(TZ_TAIPEI)
                if lt_tw.date() != today_tw or (lt_tw.hour * 100 + lt_tw.minute) < 900:
                    continue
            except Exception:
                if quote_source == "yuanta":
                    continue

        sname = item["stock_name"]
        zh_code = digits_to_chinese(sid)
        scenario = item.get("trigger_scenario") or ""
        scenario_label = _PREDICTION_SCENARIO_LABELS.get(scenario, "盤中達標")
        current_price = float(item.get("current_price") or 0.0)
        change_pct = float(item.get("change_pct") or 0.0)
        trigger_price = item.get("trigger_price")
        is_bearish = bool(item.get("is_bearish_trigger", False))

        price_met_now = False
        if trigger_price is not None and float(trigger_price) > 0:
            tp_f = float(trigger_price)
            price_met_now = (current_price <= tp_f) if is_bearish else (current_price >= tp_f)

        show_price_threshold = scenario in ("price_only", "price_and_volume") or (
            scenario == "price_or_volume" and price_met_now
        )

        detail_parts: list[str] = []
        if show_price_threshold:
            if trigger_price is not None and float(trigger_price) > 0:
                detail_parts.append(
                    f"跌破門檻 ≤ {float(trigger_price):.2f} 元"
                    if is_bearish
                    else f"突破門檻 ≥ {float(trigger_price):.2f} 元"
                )
            else:
                detail_parts.append("價位達標")

        target_vol_raw = item.get("trigger_volume_lots")
        if scenario in ("volume_only", "price_and_volume", "price_or_volume") and target_vol_raw is not None and float(target_vol_raw) > 0:
            target_vol = int(round(float(target_vol_raw)))
            est_vol = int(item.get("est_volume_lots") or item.get("estimated_volume") or cur_vol)
            if cur_vol >= target_vol:
                detail_parts.append(f"實量 {cur_vol:,} 張 ≥ 門檻 {target_vol:,} 張")
            elif est_vol >= target_vol:
                detail_parts.append(f"預估量 {est_vol:,} 張（目前實量 {cur_vol:,} 張）≥ 門檻 {target_vol:,} 張")

        if not detail_parts:
            detail_parts.append("量能達標")
        detail_text = "，".join(detail_parts)

        speech_text = f"{sname}，{zh_code}，盤中已達處置門檻，現價 {current_price:.2f} 元"
        alert = _create_alert_if_new(
            db,
            stock_id=sid,
            stock_name=sname,
            market=item["market"],
            alert_type="PREDICTION_REACHED",
            severity="CRITICAL",
            title=f"【盤中達標・{scenario_label}】{sname}({sid})",
            message=(
                f"{sname}({sid}) 盤中已達處置門檻（{scenario_label}），"
                f"現價 {current_price:.2f} 元（{change_pct:+.2f}%），{detail_text}，留意處置風險！"
            ),
            trigger_value=current_price,
            threshold_value=trigger_price,
            trigger_date=today_tw,
            metadata_json={
                "event_key": f"pred_reached_{today_tw.isoformat()}_{sid}",
                "event_date": today_tw.isoformat(),
                "silent": False,
                "voice_enabled": True,
                "speech_text": speech_text,
                "trigger_scenario": scenario,
            },
        )
        if alert:
            created.append(alert)

    if created and commit:
        db.commit()
        for a in created:
            db.refresh(a)
    return created
