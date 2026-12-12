"""聽牌價量倒推引擎 (TWSE / TPEx Official Cumulative Warning + Clause 1-8 Engine)."""

from __future__ import annotations

import re
import threading
import time as pytime
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.crawler.issued_shares import compute_turnover_rate
from backend.crawler.tpex import TPExCrawler
from backend.crawler.trading_flags import get_trading_flags
from backend.crawler.twse import TWSECrawler
from backend.db.crud import ensure_active_flags_for_today
from backend.db.models import AttentionHistory, DailyQuote, DispositionHistory

TZ_TAIPEI = timezone(timedelta(hours=8))

_OFFICIAL_CACHE_TTL = 300.0
_OFFICIAL_LOCK = threading.Lock()
_OFFICIAL_CACHE: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})


def _taipei_now_iso() -> str:
    return datetime.now(TZ_TAIPEI).isoformat(timespec="seconds")


def is_taiwan_market_open(now: Optional[datetime] = None) -> bool:
    """Return True if current Taipei time is within regular trading hours (Mon-Fri 09:00-13:30)."""
    dt = now or datetime.now(TZ_TAIPEI)
    if dt.weekday() >= 5:
        return False
    hhmm = dt.hour * 100 + dt.minute
    return 900 <= hhmm <= 1330


def invalidate_official_tingpai_cache() -> None:
    """Clear the cached official TWSE/TPEx cumulative warning map."""
    global _OFFICIAL_CACHE
    with _OFFICIAL_LOCK:
        _OFFICIAL_CACHE = (0.0, {})


def _get_official_tingpai_map() -> dict[str, dict[str, Any]]:
    """Fetch official TWSE notetrans + TPEx warning lists with 5-minute cache."""
    global _OFFICIAL_CACHE
    now_ts = pytime.monotonic()
    with _OFFICIAL_LOCK:
        if _OFFICIAL_CACHE[1] is not None and (now_ts - _OFFICIAL_CACHE[0]) < _OFFICIAL_CACHE_TTL and _OFFICIAL_CACHE[0] > 0:
            return dict(_OFFICIAL_CACHE[1])

    merged: dict[str, dict[str, Any]] = {}
    try:
        merged.update(TWSECrawler(rate_limit_sec=0.2, timeout=8.0).fetch_cumulative_warnings())
    except Exception:
        pass
    try:
        merged.update(TPExCrawler(rate_limit_sec=0.2, timeout=8.0).fetch_cumulative_warnings())
    except Exception:
        pass

    with _OFFICIAL_LOCK:
        _OFFICIAL_CACHE = (pytime.monotonic(), merged)
    return dict(merged)


def _is_clause_1_to_8(row: AttentionHistory) -> bool:
    """Only Clauses 1-8 count toward disposition; Clauses 9-14 (daytrade/PE/etc.) do not."""
    if row.clause_code is not None and 1 <= row.clause_code <= 8:
        return True
    reason = row.reason or ""
    return bool(re.search(r"第([一二三四五六七八]|[1-8])款", reason))


def _classify_offense(db: Session, stock_id: str, ref_date: date) -> tuple[str, int, int]:
    """Determine 初犯 (2分盤, 5天) vs 累犯 (2分盤, 7天) based on dispositions in trailing 30 trading days."""
    cutoff = ref_date - timedelta(days=45)
    recent_disp = db.scalar(
        select(DispositionHistory)
        .where(
            DispositionHistory.stock_id == stock_id,
            DispositionHistory.end_date >= cutoff,
        )
        .order_by(desc(DispositionHistory.end_date))
        .limit(1)
    )
    if recent_disp is not None:
        return "累犯", 2, 7
    return "初犯", 2, 5


def _calculate_trigger_price_and_volume(
    quotes: list[DailyQuote],
    current_price: float,
    current_volume_lots: int,
    current_turnover_rate: Optional[float],
    clause1_streak: int,
) -> tuple[float, float, int, float]:
    """Reverse-calculate tomorrow's trigger_price, distance_pct, trigger_volume_lots, trigger_turnover_rate."""
    if current_price <= 0:
        return 0.0, 0.0, 0, 0.0

    ref_close = float(quotes[-1].close) if quotes and quotes[-1].close else current_price

    if len(quotes) >= 6:
        recent_5 = quotes[-5:]
        sum_5d_pct = sum(float(q.change_pct or 0.0) for q in recent_5)
        needed_pct = 25.0 - sum_5d_pct
        if clause1_streak >= 2:
            trigger_price = round(
                ref_close * (1.0 + max(-2.0, min(10.0, needed_pct)) / 100.0), 2
            )
        else:
            clamped_pct = max(0.5, min(9.8, needed_pct if needed_pct > 0 else 3.0))
            trigger_price = round(ref_close * (1.0 + clamped_pct / 100.0), 2)
    else:
        trigger_price = round(ref_close * 1.03, 2)

    distance_pct = round(((trigger_price - current_price) / current_price) * 100.0, 2)

    if quotes:
        vols = [max(0, int(q.volume_lots or 0)) for q in quotes[-60:]]
        avg_vol = sum(vols) / max(len(vols), 1)
        trigger_volume_lots = max(int(round(avg_vol * 4.0)), int(current_volume_lots * 1.2), 500)
    else:
        trigger_volume_lots = max(int(current_volume_lots * 1.5), 1000)

    if current_turnover_rate and current_turnover_rate > 0 and current_volume_lots > 0:
        ratio = trigger_volume_lots / current_volume_lots
        trigger_turnover_rate = round(max(5.0, min(20.0, current_turnover_rate * ratio)), 2)
    else:
        trigger_turnover_rate = 10.0

    return trigger_price, distance_pct, trigger_volume_lots, trigger_turnover_rate


def evaluate_predictions(
    db: Session,
    market: str = "ALL",
    rule_type: str = "ALL",
    search: str = "",
    sort_by: str = "days_asc",
    show_all: bool = False,
    realtime_overrides: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Compute tingpai predictions + merge official upcoming dispositions (start_date > today)."""
    today_tw = datetime.now(TZ_TAIPEI).date()
    trading_dates = list(
        db.scalars(
            select(DailyQuote.trade_date).distinct().order_by(DailyQuote.trade_date.asc())
        ).all()
    )
    latest_quote_date = trading_dates[-1] if trading_dates else None
    latest_att_date = db.scalar(
        select(AttentionHistory.announce_date)
        .order_by(desc(AttentionHistory.announce_date))
        .limit(1)
    )
    data_date = latest_att_date or latest_quote_date or today_tw

    cal_dates = [d for d in trading_dates if d <= data_date]
    if not cal_dates or cal_dates[-1] < data_date:
        cal_dates.append(data_date)

    win_9d_dates = set(cal_dates[-9:])
    if len(cal_dates) >= 29:
        win_29d_dates: Optional[set[date]] = set(cal_dates[-29:])
        cutoff_30d = min(win_29d_dates)
    else:
        win_29d_dates = None
        cutoff_30d = data_date - timedelta(days=43)

    official_tingpai_map = _get_official_tingpai_map()

    ensure_active_flags_for_today(db, today_tw)
    # Upcoming dispositions officially announced (start_date > today_tw), newest start_date first
    upcoming_disps = list(
        db.scalars(
            select(DispositionHistory)
            .where(DispositionHistory.start_date > today_tw)
            .order_by(DispositionHistory.start_date.desc(), DispositionHistory.stock_id.asc())
        ).all()
    )
    upcoming_disp_map: dict[str, DispositionHistory] = {}
    for ud in upcoming_disps:
        if ud.stock_id not in upcoming_disp_map:
            upcoming_disp_map[ud.stock_id] = ud

    # Load latest disposition start_date per stock (only count already-started/past dispositions for reset)
    latest_disp_start: dict[str, date] = {}
    for disp in db.scalars(
        select(DispositionHistory)
        .where(DispositionHistory.start_date <= today_tw)
        .order_by(desc(DispositionHistory.start_date))
    ).all():
        if disp.stock_id not in latest_disp_start:
            latest_disp_start[disp.stock_id] = disp.start_date

    active_disp_ids = set(
        db.scalars(
            select(DispositionHistory.stock_id).where(
                DispositionHistory.start_date <= today_tw,
                DispositionHistory.end_date >= today_tw,
            )
        ).all()
    )

    # Load attention records in the 30-trading-day window, keeping ONLY Clauses 1-8
    att_rows = list(
        db.scalars(
            select(AttentionHistory)
            .where(AttentionHistory.announce_date >= cutoff_30d)
            .order_by(desc(AttentionHistory.announce_date), desc(AttentionHistory.id))
        ).all()
    )

    att_by_stock_date: dict[str, dict[date, AttentionHistory]] = {}
    for row in att_rows:
        if not _is_clause_1_to_8(row):
            continue
        disp_start = latest_disp_start.get(row.stock_id)
        if disp_start is not None and row.announce_date < disp_start:
            continue
        per_stock = att_by_stock_date.setdefault(row.stock_id, {})
        if row.announce_date not in per_stock:
            per_stock[row.announce_date] = row

    candidate_ids = (
        set(att_by_stock_date.keys())
        | set(official_tingpai_map.keys())
        | set(upcoming_disp_map.keys())
    )
    items: list[dict[str, Any]] = []
    overrides = dict(realtime_overrides) if realtime_overrides is not None else {}
    if realtime_overrides is None and candidate_ids:
        try:
            from backend.crawler.realtime import fetch_realtime_quotes

            mkt_map: dict[str, str] = {}
            for sid in candidate_ids:
                if sid in upcoming_disp_map:
                    mkt_map[sid] = upcoming_disp_map[sid].market
                elif sid in official_tingpai_map:
                    mkt_map[sid] = official_tingpai_map[sid]["market"]
                elif sid in att_by_stock_date and att_by_stock_date[sid]:
                    first_att = next(iter(att_by_stock_date[sid].values()))
                    mkt_map[sid] = first_att.market
            for q in fetch_realtime_quotes(list(candidate_ids), mkt_map):
                overrides[q["stock_id"]] = q
        except Exception:
            pass
    search_lower = search.strip().lower()

    for stock_id in candidate_ids:
        upcoming_disp = upcoming_disp_map.get(stock_id)
        is_upcoming = upcoming_disp is not None
        official_info = official_tingpai_map.get(stock_id)
        is_official = (official_info is not None) and not is_upcoming
        date_map = att_by_stock_date.get(stock_id, {})
        sorted_dates = sorted(date_map.keys(), reverse=True)
        latest_att = date_map[sorted_dates[0]] if sorted_dates else None

        stock_name = (
            upcoming_disp.stock_name
            if upcoming_disp
            else (
                official_info["stock_name"]
                if official_info
                else (latest_att.stock_name if latest_att else stock_id)
            )
        )
        stock_market = (
            upcoming_disp.market
            if upcoming_disp
            else (
                official_info["market"]
                if official_info
                else (latest_att.market if latest_att else "TWSE")
            )
        )

        if market != "ALL" and stock_market != market:
            continue
        if (
            search_lower
            and search_lower not in stock_id.lower()
            and search_lower not in stock_name.lower()
        ):
            continue

        distinct_9d = sum(1 for d in date_map if d in win_9d_dates)
        if not is_upcoming and not is_official and distinct_9d == 0:
            continue

        if win_29d_dates is not None:
            distinct_29d = sum(1 for d in date_map if d in win_29d_dates)
        else:
            distinct_29d = len(date_map)

        # Consecutive trading days walking backwards from latest trading date
        streak = 0
        clause1_streak = 0
        start_idx = len(cal_dates) - 1
        if cal_dates[start_idx] not in date_map:
            if start_idx >= 1 and cal_dates[start_idx - 1] in date_map:
                start_idx -= 1
            else:
                start_idx = -1

        if start_idx >= 0:
            for idx in range(start_idx, -1, -1):
                d = cal_dates[idx]
                if d in date_map:
                    streak += 1
                else:
                    break
            for idx in range(start_idx, -1, -1):
                d = cal_dates[idx]
                rec = date_map.get(d)
                if rec is not None and (rec.clause_code == 1 or "第一款" in (rec.reason or "")):
                    clause1_streak += 1
                else:
                    break

        # Active disposition filter: exclude unless upcoming, official tingpai, or Clause 1 streak >= 2
        if stock_id in active_disp_ids and not is_upcoming and not is_official and clause1_streak < 2:
            continue

        d_clause1 = max(1, 3 - clause1_streak) if clause1_streak >= 1 else 99
        d_consec = max(1, 5 - streak) if streak >= 1 else 99
        d_10d = max(1, 6 - distinct_9d)
        d_30d = max(1, 12 - distinct_29d)
        computed_days = min(d_clause1, d_consec, d_10d, d_30d)

        if is_upcoming or is_official:
            days_to_disposition = 1
        else:
            # Non-official stocks that didn't appear in official notetrans/warning are at least 2 days out
            days_to_disposition = max(2, computed_days)

        if not show_all and not is_upcoming and days_to_disposition > 3:
            continue

        matched_rules: list[str] = []
        rule_tags: set[str] = set()
        if is_upcoming and upcoming_disp:
            matched_rules.append(upcoming_disp.reason or "官方已公告處置")
            rule_tags.add("CLAUSE_1")
        elif is_official and official_info and official_info.get("warning_text"):
            matched_rules.append(official_info["warning_text"])
            rule_tags.add("CUMULATIVE")
        if clause1_streak >= 1 and d_clause1 == computed_days:
            matched_rules.append("連3天第一款")
            rule_tags.add("CLAUSE_1")
        if streak >= 2 and d_consec == computed_days:
            matched_rules.append("連5天注意")
            rule_tags.add("CONSECUTIVE")
        if distinct_9d >= 2 and d_10d == computed_days:
            matched_rules.append("10日內6次")
            rule_tags.add("CUMULATIVE")
        if distinct_29d >= 5 and d_30d == computed_days:
            matched_rules.append("30日內12次")
            rule_tags.add("CUMULATIVE")
        if not matched_rules:
            matched_rules.append(latest_att.clause if latest_att else "第一款")
            rule_tags.add("CLAUSE_1")

        if rule_type != "ALL" and rule_type not in rule_tags:
            continue

        quotes = list(
            db.scalars(
                select(DailyQuote)
                .where(DailyQuote.stock_id == stock_id)
                .order_by(DailyQuote.trade_date.asc())
            ).all()
        )
        latest_q = quotes[-1] if quotes else None

        rt_raw = overrides.get(stock_id, {})
        rt_date_str = rt_raw.get("quote_date")
        try:
            rt_date = date.fromisoformat(rt_date_str) if rt_date_str else today_tw
        except ValueError:
            rt_date = today_tw
        use_rt = bool(
            rt_raw
            and rt_raw.get("price") is not None
            and (latest_q is None or rt_date >= latest_q.trade_date)
        )
        rt = rt_raw if use_rt else {}

        current_price = float(
            rt.get("price")
            or (latest_q.close if latest_q else None)
            or (latest_att.close_price if latest_att else None)
            or 0.0
        )
        change_pct = float(
            rt.get("change_pct")
            if rt.get("change_pct") is not None
            else (
                latest_q.change_pct
                if latest_q and latest_q.change_pct is not None
                else ((latest_att.change_pct if latest_att else None) or 0.0)
            )
        )
        volume_lots = int(
            rt.get("volume_lots")
            if rt.get("volume_lots") is not None
            else (
                latest_q.volume_lots
                if latest_q
                else ((latest_att.volume_lots if latest_att else None) or 0)
            )
        )
        est_volume_lots = int(rt.get("est_volume_lots") or volume_lots)
        computed_turnover = compute_turnover_rate(volume_lots, stock_id, stock_market)
        if computed_turnover > 0:
            turnover_rate = computed_turnover
        else:
            fallback_turnover = float(
                (
                    latest_q.turnover_rate
                    if latest_q and latest_q.turnover_rate is not None
                    else (latest_att.turnover_rate if latest_att else None)
                )
                or 0.0
            )
            turnover_rate = fallback_turnover

        trigger_price, distance_pct, trigger_volume_lots, trigger_turnover_rate = (
            _calculate_trigger_price_and_volume(
                quotes=quotes,
                current_price=current_price,
                current_volume_lots=volume_lots,
                current_turnover_rate=turnover_rate,
                clause1_streak=clause1_streak,
            )
        )

        is_tingpai_reached = bool(
            days_to_disposition == 1
            and (
                (current_price > 0 and current_price >= trigger_price)
                or (
                    trigger_volume_lots > 0
                    and est_volume_lots >= trigger_volume_lots
                    and distance_pct <= 1.0
                )
            )
        )

        if is_upcoming:
            status_light = "RED"
        elif is_tingpai_reached:
            status_light = "RED"
        elif days_to_disposition == 1 or distance_pct <= 3.0:
            status_light = "YELLOW"
        else:
            status_light = "GREEN"

        if is_upcoming and upcoming_disp:
            offense_type = upcoming_disp.offense_type
            if stock_id in active_disp_ids:
                offense_type = "累犯"
            predicted_interval_min = upcoming_disp.matching_interval_min
            predicted_total_days = upcoming_disp.total_days
            is_repeat = (stock_id in active_disp_ids) or (offense_type == "累犯")
        else:
            offense_type, predicted_interval_min, predicted_total_days = _classify_offense(
                db, stock_id, data_date
            )
            is_repeat = (stock_id in active_disp_ids) or (offense_type == "累犯")

        ma20_slope = (
            float(latest_q.ma20_slope)
            if latest_q and latest_q.ma20_slope is not None
            else None
        )
        bb_position = (
            float(latest_q.bb_position)
            if latest_q and latest_q.bb_position is not None
            else None
        )

        items.append(
            {
                "stock_id": stock_id,
                "stock_name": stock_name,
                "market": stock_market,
                "current_price": round(current_price, 2),
                "change_pct": round(change_pct, 2),
                "volume_lots": volume_lots,
                "current_volume": volume_lots,
                "est_volume_lots": est_volume_lots,
                "estimated_volume": est_volume_lots,
                "turnover_rate": round(turnover_rate, 2),
                "attention_streak": streak,
                "attention_clause1_streak": clause1_streak,
                "attention_10d": distinct_9d,
                "attention_30d": distinct_29d,
                "days_to_disposition": days_to_disposition,
                "is_upcoming_disposition": is_upcoming,
                "disposition_start_date": upcoming_disp.start_date.isoformat() if upcoming_disp else None,
                "disposition_end_date": upcoming_disp.end_date.isoformat() if upcoming_disp else None,
                "is_official_tingpai": is_official,
                "is_repeat_disposition": is_repeat,
                "offense_type": offense_type,
                "predicted_interval_min": predicted_interval_min,
                "predicted_total_days": predicted_total_days,
                "trigger_rule": " / ".join(matched_rules),
                "trigger_price": trigger_price,
                "distance_to_trigger_price_pct": distance_pct,
                "trigger_volume_lots": trigger_volume_lots,
                "trigger_turnover_rate": trigger_turnover_rate,
                "is_tingpai_reached": is_tingpai_reached,
                "status_light": status_light,
                "ma20_slope": ma20_slope,
                "bb_position": bb_position,
                "trading_flags": get_trading_flags(stock_id),
                "updated_at": _taipei_now_iso(),
            }
        )

    if sort_by == "streak_desc":
        items.sort(
            key=lambda x: (x["attention_streak"], x["attention_10d"]),
            reverse=True,
        )
    elif sort_by == "change_desc":
        items.sort(key=lambda x: x["change_pct"], reverse=True)
    elif sort_by == "volume_desc":
        items.sort(key=lambda x: x["volume_lots"], reverse=True)
    else:
        items.sort(
            key=lambda x: (
                0 if x.get("is_upcoming_disposition") else (1 if x["is_official_tingpai"] else 2),
                x["days_to_disposition"],
                x["distance_to_trigger_price_pct"],
            )
        )

    return {
        "data_date": data_date.isoformat(),
        "is_market_open": is_taiwan_market_open(),
        "total": len(items),
        "items": items,
    }
