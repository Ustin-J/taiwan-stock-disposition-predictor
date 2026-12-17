"""聽牌價量倒推引擎 (TWSE / TPEx Official Cumulative Warning + Clause 1-8 Engine)."""

from __future__ import annotations

import re
import threading
import time as pytime
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.crawler.issued_shares import compute_turnover_rate, get_issued_shares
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


_TDR_PREMIUM_DISCOUNT_KEYWORDS = ("存託憑證", "溢價", "折價")


def _is_tdr(stock_id: str) -> bool:
    """Return True if stock_id is a Taiwan Depositary Receipt (91xxxx)."""
    return bool(re.fullmatch(r"91\d{4}", (stock_id or "").strip()))


def _is_clause_1_to_8(row: AttentionHistory) -> bool:
    """Only Clauses 1-8 (and TDR-specific clauses such as Clause 11) count toward disposition."""
    if row.clause_code is not None and 1 <= row.clause_code <= 8:
        return True
    reason = row.reason or ""
    if re.search(r"第([一二三四五六七八]|[1-8])款", reason):
        return True
    if _is_tdr(row.stock_id) and (
        row.clause_code == 11
        or "第十一款" in reason
        or "第11款" in reason
        or any(k in reason for k in _TDR_PREMIUM_DISCOUNT_KEYWORDS)
    ):
        return True
    return False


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
    stock_id: str,
    stock_market: str,
    current_price: float,
    current_volume_lots: int,
    est_volume_lots: int,
    volume_required: bool,
    today_tw: Optional[date] = None,
    market_open: Optional[bool] = None,
    data_date: Optional[date] = None,
    rt_quote_date: Optional[date] = None,
) -> dict[str, Any]:
    """Reverse-calculate official 6-day cumulative trigger price & fixed volume thresholds."""
    eff_today = today_tw or datetime.now(TZ_TAIPEI).date()
    eff_data_date = data_date or eff_today
    is_open = is_taiwan_market_open() if market_open is None else market_open

    # Deduplicate quotes by trade_date (ascending)
    dedup_by_date: dict[date, DailyQuote] = {}
    for q in quotes:
        if q.close is not None and float(q.close) > 0:
            dedup_by_date[q.trade_date] = q

    # 交易時段與公告基準視窗對齊：
    # - 盤中或今日官方注意公告尚未發布前 (data_date < eff_today)：嚴格排除 >= eff_today，僅取昨日以前收盤價預測今日
    # - 盤後且今日公告已更新 (not is_open and data_date >= eff_today)：保留含今日在內之完整收盤日線預測明日
    predicting_tomorrow = (not is_open) and (eff_data_date >= eff_today)
    if predicting_tomorrow:
        sorted_dates = sorted(d for d in dedup_by_date if d <= eff_data_date)
    else:
        sorted_dates = sorted(d for d in dedup_by_date if d < eff_today)

    complete_pairs: list[tuple[date, float, int]] = [
        (d, float(dedup_by_date[d].close), int(dedup_by_date[d].volume_lots or 0))
        for d in sorted_dates
    ]

    # 若盤後已更新今日公告但 DailyQuote 尚未入庫今日收盤，且即時報價已取得今日收盤價，補入該筆（絕不重複）
    if (
        predicting_tomorrow
        and current_price > 0
        and rt_quote_date == eff_data_date
        and (not complete_pairs or complete_pairs[-1][0] < eff_data_date)
    ):
        complete_pairs.append((eff_data_date, float(current_price), int(current_volume_lots or 0)))

    is_tpex = (stock_market or "").strip().upper() in {"TPEX", "OTC", "TWO"}
    pct_a = 30.0 if is_tpex else 32.0
    pct_b = 23.0 if is_tpex else 25.0
    spread_b = 40.0 if is_tpex else 50.0

    # 1. 固定觸發量門檻（完全獨立於當日成交量）
    shares = get_issued_shares(stock_id, stock_market)
    turnover_10pct_lots: Optional[int] = (
        int(round((shares / 1000.0) * 0.10)) if shares and shares > 0 else None
    )

    ma60_vol_5x_lots: Optional[int] = None
    if complete_pairs:
        vols = [v for _, _, v in complete_pairs[-60:] if v > 0]
        if vols:
            avg_vol = sum(vols) / len(vols)
            val = int(round(avg_vol * 5.0))
            if val > 0:
                ma60_vol_5x_lots = val

    if not volume_required:
        trigger_volume_lots = turnover_10pct_lots
        trigger_volume_label = "純看價（不限成交量）"
        volume_met = False
    else:
        if (
            turnover_10pct_lots is not None
            and turnover_10pct_lots > 0
            and ma60_vol_5x_lots is not None
            and ma60_vol_5x_lots > 0
        ):
            if ma60_vol_5x_lots < turnover_10pct_lots:
                trigger_volume_lots = ma60_vol_5x_lots
                trigger_volume_label = "60日均量5倍"
            else:
                trigger_volume_lots = turnover_10pct_lots
                trigger_volume_label = "週轉10%門檻"
        elif turnover_10pct_lots is not None and turnover_10pct_lots > 0:
            trigger_volume_lots = turnover_10pct_lots
            trigger_volume_label = "週轉10%門檻"
        elif ma60_vol_5x_lots is not None and ma60_vol_5x_lots > 0:
            trigger_volume_lots = ma60_vol_5x_lots
            trigger_volume_label = "60日均量5倍"
        else:
            trigger_volume_lots = None
            trigger_volume_label = "尚無量能基準"

        effective_vol = max(int(current_volume_lots or 0), int(est_volume_lots or 0))
        volume_met = bool(
            trigger_volume_lots is not None
            and trigger_volume_lots > 0
            and effective_vol >= trigger_volume_lots
        )

    if trigger_volume_lots and shares and shares > 0:
        trigger_turnover_rate = round((trigger_volume_lots * 1000.0 / shares) * 100.0, 2)
    elif trigger_volume_lots and trigger_volume_lots == turnover_10pct_lots:
        trigger_turnover_rate = 10.0
    else:
        trigger_turnover_rate = 10.0

    # 2. 預測觸發價精準倒推（每日漲跌幅百分比相加 + 高價股價差條款）
    if current_price <= 0:
        return {
            "trigger_price": 0.0,
            "distance_pct": 0.0,
            "trigger_price_note": "",
            "trigger_rule_tag": "標準漲幅",
            "is_bearish_trigger": False,
            "vol_trigger_price": None,
            "vol_price_met": False,
            "vol_price_unreachable": False,
            "volume_required": volume_required,
            "trigger_volume_lots": trigger_volume_lots,
            "trigger_volume_label": trigger_volume_label,
            "turnover_10pct_lots": turnover_10pct_lots,
            "ma60_vol_5x_lots": ma60_vol_5x_lots,
            "volume_met": volume_met,
            "trigger_turnover_rate": trigger_turnover_rate,
        }

    vol_trigger_price: Optional[float] = None
    vol_price_met = False
    vol_price_unreachable = False

    if len(complete_pairs) >= 6:
        window_6 = complete_pairs[-6:]
        p_prev = window_6[-1][1]
        c_d1 = window_6[1][1]
        sum_5d_pct = 0.0
        for idx in range(1, 6):
            c_i = window_6[idx][1]
            c_prev = window_6[idx - 1][1]
            if c_prev > 0:
                sum_5d_pct += ((c_i - c_prev) / c_prev) * 100.0

        limit_up = round(p_prev * 1.10, 2)
        limit_down = round(p_prev * 0.90, 2)
        is_bearish = sum_5d_pct < 0

        # 第三/四款（60日均量5倍 / 週轉率10%）複合門檻：6日累計漲幅需達 25% 以上
        raw_vol_price = p_prev * (1.0 + (25.0 - sum_5d_pct) / 100.0)
        vol_trigger_price = round(max(0.01, raw_vol_price), 2)
        vol_price_met = bool(current_price >= vol_trigger_price)
        vol_price_unreachable = bool(vol_trigger_price > limit_up)

        if not is_bearish:
            p_a = p_prev * (1.0 + (pct_a - sum_5d_pct) / 100.0)
            p_b = max(p_prev * (1.0 + (pct_b - sum_5d_pct) / 100.0), c_d1 + spread_b)
            if p_b <= p_a:
                raw_trigger = p_b
                trigger_rule_tag = "高價差條款"
            else:
                raw_trigger = p_a
                trigger_rule_tag = "標準漲幅"

            trigger_price = round(max(0.01, raw_trigger), 2)
            if trigger_price <= limit_down:
                trigger_price_note = "跌停仍達標"
            elif trigger_price >= limit_up:
                trigger_price_note = "漲停亦不達標"
            else:
                trigger_price_note = ""
        else:
            p_a = p_prev * (1.0 + (-pct_a - sum_5d_pct) / 100.0)
            p_b = min(p_prev * (1.0 + (-pct_b - sum_5d_pct) / 100.0), c_d1 - spread_b)
            if p_b >= p_a:
                raw_trigger = p_b
                trigger_rule_tag = "高價差條款"
            else:
                raw_trigger = p_a
                trigger_rule_tag = "標準跌幅"

            trigger_price = round(max(0.01, raw_trigger), 2)
            if trigger_price >= limit_up:
                trigger_price_note = "漲停仍達標"
            elif trigger_price <= limit_down:
                trigger_price_note = "跌停亦不達標"
            else:
                trigger_price_note = ""
    else:
        p_prev = complete_pairs[-1][1] if complete_pairs else current_price
        trigger_price = round(p_prev * 1.098, 2)
        trigger_price_note = ""
        trigger_rule_tag = "日線不足"
        is_bearish = False

    distance_pct = round(((trigger_price - current_price) / current_price) * 100.0, 2)

    return {
        "trigger_price": trigger_price,
        "distance_pct": distance_pct,
        "trigger_price_note": trigger_price_note,
        "trigger_rule_tag": trigger_rule_tag,
        "is_bearish_trigger": is_bearish,
        "vol_trigger_price": vol_trigger_price,
        "vol_price_met": vol_price_met,
        "vol_price_unreachable": vol_price_unreachable,
        "volume_required": volume_required,
        "trigger_volume_lots": trigger_volume_lots,
        "trigger_volume_label": trigger_volume_label,
        "turnover_10pct_lots": turnover_10pct_lots,
        "ma60_vol_5x_lots": ma60_vol_5x_lots,
        "volume_met": volume_met,
        "trigger_turnover_rate": trigger_turnover_rate,
    }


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
    win_10d_dates = set(cal_dates[-10:])
    if len(cal_dates) >= 29:
        win_29d_dates: Optional[set[date]] = set(cal_dates[-29:])
        win_30d_dates: Optional[set[date]] = set(cal_dates[-30:]) if len(cal_dates) >= 30 else None
        cutoff_30d = min(win_30d_dates or win_29d_dates)
    else:
        win_29d_dates = None
        win_30d_dates = None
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
    day_trade_att_ids: set[str] = set()
    for row in att_rows:
        reason_txt = row.reason or ""
        if "當日沖銷" in reason_txt or "沖銷" in reason_txt or "當沖" in reason_txt:
            day_trade_att_ids.add(row.stock_id)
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
    live_quote_count = 0
    market_open_now = is_taiwan_market_open()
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
            for q in fetch_realtime_quotes(list(candidate_ids), mkt_map, non_blocking_stale=True):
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
        distinct_10d = sum(1 for d in date_map if d in win_10d_dates)
        if not is_upcoming and not is_official and distinct_10d == 0:
            continue

        if win_29d_dates is not None:
            distinct_29d = sum(1 for d in date_map if d in win_29d_dates)
            distinct_30d = (
                sum(1 for d in date_map if d in win_30d_dates)
                if win_30d_dates is not None
                else len(date_map)
            )
        else:
            distinct_29d = len(date_map)
            distinct_30d = len(date_map)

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
            days_to_disposition = computed_days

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
            and (
                (not market_open_now and (latest_q is None or rt_date >= latest_q.trade_date))
                or (market_open_now and rt_date == today_tw)
            )
        )
        if use_rt:
            live_quote_count += 1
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

        official_warn = (
            (official_info.get("warning_text") or "")
            if (is_official and official_info)
            else ""
        )
        pure_clause1_only = (
            clause1_streak >= 1
            and d_clause1 <= computed_days
            and d_consec > d_clause1
            and d_10d > d_clause1
            and d_30d > d_clause1
            and streak < 4
            and distinct_9d < 5
            and distinct_29d < 11
        )
        volume_required = not pure_clause1_only

        trig = _calculate_trigger_price_and_volume(
            quotes=quotes,
            stock_id=stock_id,
            stock_market=stock_market,
            current_price=current_price,
            current_volume_lots=volume_lots,
            est_volume_lots=est_volume_lots,
            volume_required=volume_required,
            today_tw=today_tw,
            market_open=market_open_now,
            data_date=data_date,
            rt_quote_date=rt_date if use_rt else None,
        )
        trigger_price = trig["trigger_price"]
        distance_pct = trig["distance_pct"]
        trigger_volume_lots = trig["trigger_volume_lots"]
        trigger_turnover_rate = trig["trigger_turnover_rate"]

        price_met = bool(
            current_price > 0
            and trigger_price > 0
            and (
                current_price <= trigger_price
                if trig["is_bearish_trigger"]
                else current_price >= trigger_price
            )
        )
        vol_price_met = bool(trig.get("vol_price_met", False))
        vol_reached = bool(
            volume_required
            and vol_price_met
            and trig["volume_met"]
        )
        is_tingpai_reached = bool(days_to_disposition == 1 and (price_met or vol_reached))
        if not is_tingpai_reached:
            reached_reason: Optional[str] = None
        elif price_met and vol_reached:
            reached_reason = "both"
        elif price_met:
            reached_reason = "price"
        else:
            reached_reason = "price_and_volume"

        if not volume_required:
            vol_condition_mode = "ignore_volume"
        elif vol_price_met:
            vol_condition_mode = "volume_only"
        else:
            vol_condition_mode = "price_and_volume"

        is_unreachable = trig["trigger_price_note"] in ("跌停亦不達標", "漲停亦不達標")
        vol_price_unreachable = bool(trig.get("vol_price_unreachable", False))

        if is_upcoming:
            trigger_scenario = "announced"
        elif (not volume_required) or vol_price_unreachable:
            trigger_scenario = "price_only"
        elif vol_price_met and is_unreachable:
            trigger_scenario = "volume_only"
        elif not vol_price_met:
            trigger_scenario = "price_and_volume"
        else:
            trigger_scenario = "price_or_volume"

        if is_upcoming:
            status_light = "RED"
        elif is_tingpai_reached:
            status_light = "RED"
        elif (not is_unreachable) and abs(distance_pct) <= 3.0:
            status_light = "YELLOW"
        else:
            status_light = "GREEN"

        reason_tags: list[str] = []
        all_att_reasons = " ".join((r.reason or "") for r in date_map.values())
        u_reason = (upcoming_disp.reason or "") if (is_upcoming and upcoming_disp) else ""
        combined_reason_text = f"{u_reason} {official_warn} {all_att_reasons}"
        if is_upcoming and upcoming_disp:
            if "當日沖銷" in u_reason or "沖銷" in u_reason or "當沖" in u_reason or stock_id in day_trade_att_ids:
                reason_tags.append("當沖過高")
            pre_u = [q for q in quotes if q.trade_date < upcoming_disp.start_date and q.close and float(q.close) > 0]
            if len(pre_u) >= 2:
                u_base = float(pre_u[-1].close)
                u_ref = float(pre_u[max(0, len(pre_u) - 7)].close)
                if u_ref > 0:
                    u_ret = ((u_base - u_ref) / u_ref) * 100.0
                    if u_ret > 0:
                        reason_tags.append("漲太兇")
                    elif u_ret < 0:
                        reason_tags.append("跌太兇")
            elif trig["is_bearish_trigger"]:
                reason_tags.append("跌太兇")
            else:
                reason_tags.append("漲太兇")
        else:
            if stock_id in day_trade_att_ids or "當沖" in official_warn or "沖銷" in official_warn:
                reason_tags.append("當沖過高")
            if trig["is_bearish_trigger"]:
                reason_tags.append("跌太兇")
            else:
                reason_tags.append("漲太兇")
        if any(k in combined_reason_text for k in _TDR_PREMIUM_DISCOUNT_KEYWORDS):
            if "溢折價" not in reason_tags:
                reason_tags.append("溢折價")
        if not reason_tags:
            reason_tags.append("其他異常")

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
                "attention_10d": distinct_10d,
                "attention_30d": distinct_30d,
                "days_to_disposition": days_to_disposition,
                "is_upcoming_disposition": is_upcoming,
                "is_active_disposition": stock_id in active_disp_ids,
                "is_live_quote": bool(use_rt and rt.get("quote_date") == today_tw.isoformat()),
                "last_trade_ts": rt.get("last_trade_ts") if use_rt else None,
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
                "trigger_price_note": trig["trigger_price_note"],
                "trigger_rule_tag": trig["trigger_rule_tag"],
                "is_bearish_trigger": bool(trig.get("is_bearish_trigger", False)),
                "reason_tags": reason_tags,
                "volume_required": trig["volume_required"],
                "vol_trigger_price": trig.get("vol_trigger_price"),
                "vol_price_met": vol_price_met,
                "vol_price_unreachable": bool(trig.get("vol_price_unreachable", False)),
                "vol_condition_mode": vol_condition_mode,
                "trigger_scenario": trigger_scenario,
                "trigger_volume_lots": trigger_volume_lots,
                "trigger_volume_label": trig["trigger_volume_label"],
                "turnover_10pct_lots": trig["turnover_10pct_lots"],
                "ma60_vol_5x_lots": trig["ma60_vol_5x_lots"],
                "volume_met": trig["volume_met"],
                "trigger_turnover_rate": trigger_turnover_rate,
                "is_tingpai_reached": is_tingpai_reached,
                "reached_reason": reached_reason,
                "status_light": status_light,
                "ma20_slope": ma20_slope,
                "bb_position": bb_position,
                "trading_flags": get_trading_flags(stock_id),
                "is_tdr": _is_tdr(stock_id),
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

    from backend.services.stock_providers import get_stock_provider

    is_live_quote = (live_quote_count > 0) if (market_open_now and len(items) > 0) else True
    has_yuanta = any(q.get("source") == "yuanta" for q in overrides.values())
    quote_source = "yuanta" if has_yuanta else get_stock_provider().provider_name
    return {
        "data_date": data_date.isoformat(),
        "is_market_open": market_open_now,
        "is_live_quote": is_live_quote,
        "live_quote_count": live_quote_count,
        "quote_source": quote_source,
        "total": len(items),
        "items": items,
    }
