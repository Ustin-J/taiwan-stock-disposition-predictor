"""TWSE (上市) official data crawlers with polite rate limiting and fallbacks."""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.twse.com.tw/",
}

CLAUSE_CHINESE_MAP = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
    "十三": 13,
    "十四": 14,
}


def is_tdr(stock_id: str) -> bool:
    """Return True only for 6-digit TWSE/TPEx TDRs (91xxxx)."""
    sid = (stock_id or "").strip()
    return bool(re.fullmatch(r"91\d{4}", sid))


def is_tradable_stock_or_tdr(stock_id: str) -> bool:
    """Return True for 4-digit common stocks ([1-9]xxx) or 6-digit TDRs (91xxxx).

    Strictly excludes ETFs (00xxxx), ETNs (02xxxx), 6-digit warrants (03~08/70~73xxxx),
    5-digit convertible bonds (e.g. 23171), and preferred shares (e.g. 2881A).
    """
    sid = (stock_id or "").strip()
    return bool(re.fullmatch(r"[1-9]\d{3}", sid)) or is_tdr(sid)


# Backwards-compatible alias
is_common_stock_id = is_tradable_stock_or_tdr


def parse_number(value: Any) -> Optional[float]:
    """Parse numeric string with commas or special markers ('--', 'X', '')."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("+", "")
    if not text or text in {"--", "-", "---", "X", "除息", "除權", "N/A"}:
        return None
    # Strip HTML tags if any (e.g. <p style=...>...</p>)
    text = re.sub(r"<[^>]+>", "", text).strip()
    try:
        return float(text)
    except ValueError:
        return None


def parse_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    """Parse integer from string (handling commas)."""
    num = parse_number(value)
    if num is None:
        return default
    return int(round(num))


def parse_roc_or_iso_date(value: Any) -> Optional[date]:
    """Parse ROC date ('115/12/09', '115.12.09') or ISO/compact date ('2026-12-09', '20261209')."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()

    text = str(value).strip()
    if not text:
        return None

    # Compact YYYYMMDD
    if re.fullmatch(r"\d{8}", text):
        try:
            return datetime.strptime(text, "%Y%m%d").date()
        except ValueError:
            return None

    # Compact ROC YYYMMDD (e.g. '1151210') or YYMMDD
    if re.fullmatch(r"\d{6,7}", text):
        try:
            year = int(text[:-4]) + 1911
            month = int(text[-4:-2])
            day = int(text[-2:])
            return date(year, month, day)
        except ValueError:
            return None

    # ISO YYYY-MM-DD or YYYY/MM/DD
    m_iso = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            return None

    # ROC YYY/MM/DD or YYY.MM.DD
    m_roc = re.match(r"^(\d{2,3})[./-](\d{1,2})[./-](\d{1,2})", text)
    if m_roc:
        try:
            year = int(m_roc.group(1)) + 1911
            return date(year, int(m_roc.group(2)), int(m_roc.group(3)))
        except ValueError:
            return None

    return None


def extract_clause_info(reason_text: str) -> tuple[str, Optional[int]]:
    """Extract primary clause label ('第一款') and numeric code (1..14) from reason text."""
    if not reason_text:
        return ("第一款", 1)
    m = re.search(r"第([一二三四五六七八九十]+|\d+)款", reason_text)
    if m:
        token = m.group(1)
        if token.isdigit():
            code = int(token)
            return (f"第{token}款", code)
        code = CLAUSE_CHINESE_MAP.get(token)
        return (f"第{token}款", code)
    return ("其他", None)


def extract_matching_interval(text: str) -> int:
    """Extract matching interval in minutes (default 2 under current TWSE/TPEx rules)."""
    if not text:
        return 2
    for minutes in (2, 5, 20, 45, 60):
        if f"{minutes}分鐘" in text or f"{minutes} 分鐘" in text or f"{minutes}分盤" in text:
            return minutes
    return 2


def compute_disposition_trading_days(
    start_date: date,
    end_date: date,
    text: str = "",
    offense_type: str = "初犯",
) -> int:
    """Compute exact disposition trading days (5 for 初犯, 7 for 累犯 under 2026 rules)."""
    if text:
        if any(k in text for k in ("7個營業日", "七個營業日", "7 個營業日")):
            return 7
        if any(k in text for k in ("5個營業日", "五個營業日", "5 個營業日")):
            return 5
    if start_date and end_date and end_date >= start_date:
        weekdays = sum(
            1
            for i in range((end_date - start_date).days + 1)
            if (start_date + timedelta(days=i)).weekday() < 5
        )
        if weekdays <= 5:
            return 5
        if weekdays <= 8:
            return 7
        return weekdays
    return 7 if offense_type == "累犯" else 5


def extract_offense_type(text: str, disposition_count: int = 1) -> str:
    """Determine '初犯' or '累犯' from reason/cumulative text."""
    if disposition_count > 1:
        return "累犯"
    if any(k in text for k in ("30個營業日內曾發布處置", "三十個營業日內曾發布處置", "累犯", "再次")):
        return "累犯"
    return "初犯"


def parse_date_range(text: str) -> tuple[Optional[date], Optional[date]]:
    """Parse '115/12/04～115/12/17' or '115/12/04~115/12/17' into (start_date, end_date)."""
    if not text:
        return None, None
    parts = re.split(r"[～~\-－至]+", text.strip())
    dates = [parse_roc_or_iso_date(p.strip()) for p in parts if p.strip()]
    valid = [d for d in dates if d is not None]
    if len(valid) >= 2:
        return valid[0], valid[1]
    if len(valid) == 1:
        return valid[0], valid[0]
    return None, None


class TWSECrawler:
    """Polite HTTP crawler for TWSE official announcements and daily quotes."""

    BASE_URL = "https://www.twse.com.tw"

    def __init__(self, rate_limit_sec: float = 0.6, timeout: float = 15.0) -> None:
        self.rate_limit_sec = rate_limit_sec
        self.timeout = timeout
        self.session = requests.Session()
        self.session.verify = False
        self.session.headers.update(DEFAULT_HEADERS)
        self._last_request_ts = 0.0

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.rate_limit_sec:
            time.sleep(self.rate_limit_sec - elapsed)
        self._last_request_ts = time.monotonic()

    def _get_json(
        self, path: str, params: dict[str, Any], retries: int = 2
    ) -> Optional[dict[str, Any]]:
        url = f"{self.BASE_URL}{path}"
        is_announcement = path in {
            "/rwd/zh/announcement/notice",
            "/rwd/zh/announcement/punish",
        }
        headers = {"Cache-Control": "no-cache", "Pragma": "no-cache"} if is_announcement else None
        for attempt in range(retries):
            self._throttle()
            req_params = dict(params)
            if is_announcement:
                req_params["_t"] = str(int(time.time() * 1000))
            try:
                resp = self.session.get(
                    url, params=req_params, headers=headers, timeout=self.timeout
                )
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict):
                    return None
                return data
            except Exception as exc:
                if attempt < retries - 1:
                    time.sleep(0.8)
                    continue
                logger.warning("TWSE request failed (%s): %s", url, exc)
                return None
        return None

    def fetch_attention_notices(
        self, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """Fetch TWSE attention stock announcements (注意有價證券)."""
        payload = self._get_json(
            "/rwd/zh/announcement/notice",
            {
                "startDate": start_date.strftime("%Y%m%d"),
                "endDate": end_date.strftime("%Y%m%d"),
                "response": "json",
            },
        )
        if not payload or payload.get("stat") != "OK":
            return []

        fields: list[str] = payload.get("fields", [])
        rows: list[list[Any]] = payload.get("data", [])
        results: list[dict[str, Any]] = []

        for row in rows:
            if len(row) < 6:
                continue
            row_map = dict(zip(fields, row)) if len(fields) == len(row) else {}
            stock_id = str(row_map.get("證券代號", row[1])).strip()
            stock_name = str(row_map.get("證券名稱", row[2])).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue

            cum_text = str(row_map.get("累計次數", row[3])).strip()
            reason = str(row_map.get("注意交易資訊", row[4])).strip()
            ann_date = parse_roc_or_iso_date(row_map.get("公告日期", row[5])) or end_date
            close_price = parse_number(row_map.get("收盤價", row[6] if len(row) > 6 else None))

            clause, clause_code = extract_clause_info(reason)
            consec_match = re.search(r"連(\d+)次|連續(\d+)個營業日", cum_text + " " + reason)
            consec_days = 1
            if consec_match:
                consec_days = int(consec_match.group(1) or consec_match.group(2) or 1)

            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": stock_name,
                    "market": "TWSE",
                    "announce_date": ann_date,
                    "clause": clause,
                    "clause_code": clause_code,
                    "reason": reason or "達公布注意交易資訊標準",
                    "consecutive_days": consec_days,
                    "consecutive_clause1_days": consec_days if clause_code == 1 else 0,
                    "count_10d": consec_days,
                    "count_30d": consec_days,
                    "close_price": close_price,
                    "change_pct": None,
                    "turnover_rate": None,
                    "volume_lots": None,
                    "raw_payload": {"fields": fields, "row": row},
                }
            )
        return results

    def fetch_cumulative_warnings(self) -> dict[str, dict[str, Any]]:
        """Fetch official TWSE cumulative abnormal attention stocks (notetrans)."""
        payload = self._get_json("/rwd/zh/announcement/notetrans", {"response": "json"})
        if not payload or payload.get("stat") != "OK":
            return {}
        out: dict[str, dict[str, Any]] = {}
        for row in payload.get("data", []):
            if len(row) < 4:
                continue
            stock_id = str(row[1]).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            stock_name = str(row[2]).strip()
            warning_text = str(row[3]).strip()
            out[stock_id] = {
                "stock_id": stock_id,
                "stock_name": stock_name,
                "market": "TWSE",
                "warning_text": warning_text,
            }
        return out

    def fetch_dispositions(
        self, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """Fetch TWSE disposition announcements (處置有價證券) with retries."""
        payload = None
        for attempt in range(3):
            payload = self._get_json(
                "/rwd/zh/announcement/punish",
                {
                    "startDate": start_date.strftime("%Y%m%d"),
                    "endDate": end_date.strftime("%Y%m%d"),
                    "response": "json",
                },
            )
            if payload and payload.get("stat") == "OK":
                break
            if attempt < 2:
                time.sleep(1.5)

        latest_payload = None
        for attempt in range(3):
            latest_payload = self._get_json("/rwd/zh/announcement/punish", {"response": "json"})
            if latest_payload and latest_payload.get("stat") == "OK":
                break
            if attempt < 2:
                time.sleep(1.5)
        rows: list[list[Any]] = []
        fields: list[str] = []
        if payload and payload.get("stat") == "OK":
            fields = payload.get("fields", [])
            rows.extend(payload.get("data", []))
        if latest_payload and latest_payload.get("stat") == "OK":
            if not fields:
                fields = latest_payload.get("fields", [])
            rows.extend(latest_payload.get("data", []))
        if not rows:
            return []
        today = datetime.now(TAIPEI_TZ).date()
        merged: dict[tuple[str, date], dict[str, Any]] = {}

        for row in rows:
            if len(row) < 6:
                continue
            row_map = dict(zip(fields, row)) if len(fields) == len(row) else {}
            ann_date = parse_roc_or_iso_date(row_map.get("公告日期", row[1])) or end_date
            stock_id = str(row_map.get("證券代號", row[2])).strip()
            stock_name = str(row_map.get("證券名稱", row[3])).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue

            cum_text = str(row_map.get("累計", row[4])).strip()
            reason = str(row_map.get("處置條件", row[5])).strip()
            period_text = str(row_map.get("處置起迄時間", row[6] if len(row) > 6 else "")).strip()
            measure = str(row_map.get("處置措施", row[7] if len(row) > 7 else "")).strip()
            content = str(row_map.get("處置內容", row[8] if len(row) > 8 else "")).strip()

            d_start, d_end = parse_date_range(period_text)
            if d_start is None:
                d_start = ann_date + timedelta(days=1)
            if d_end is None:
                d_end = d_start + timedelta(days=13)

            disp_count = parse_int(re.sub(r"[^\d]", "", cum_text), default=1) or 1
            interval = extract_matching_interval(f"{measure} {content}")
            offense_type = extract_offense_type(f"{cum_text} {reason} {content}", disp_count)

            total_days = compute_disposition_trading_days(
                d_start, d_end, f"{measure} {content} {reason}", offense_type
            )

            merged[(stock_id, d_start)] = {
                "stock_id": stock_id,
                "stock_name": stock_name,
                "market": "TWSE",
                "announce_date": ann_date,
                "start_date": d_start,
                "end_date": d_end,
                "total_days": total_days,
                "matching_interval_min": interval,
                "offense_type": offense_type,
                "disposition_count": disp_count,
                "base_close_price": None,
                "reason": reason or content or "達處置交易資訊標準",
                "measure_summary": measure or content or f"每{interval}分鐘撮合一次",
                "is_active": d_start <= today <= d_end,
                "raw_payload": {"fields": fields, "row": row},
            }
        results = list(merged.values())
        upcoming_cnt = sum(1 for r in results if r["start_date"] > today)
        logger.info(
            "TWSE fetch_dispositions: total=%d, upcoming(start_date>%s)=%d",
            len(results),
            today,
            upcoming_cnt,
        )
        return results

    def fetch_daily_quotes_all(self, trade_date: Optional[date] = None) -> list[dict[str, Any]]:
        """Fetch all TWSE daily quotes for a given date (MI_INDEX) or latest (STOCK_DAY_ALL)."""
        if trade_date is not None:
            return self._fetch_mi_index(trade_date)

        payload = self._get_json("/rwd/zh/afterTrading/STOCK_DAY_ALL", {"response": "json"})
        if not payload or payload.get("stat") != "OK":
            return self._fetch_stock_day_all_openapi()

        raw_date = parse_roc_or_iso_date(payload.get("date"))
        effective_date = raw_date or datetime.now(TAIPEI_TZ).date()
        rows: list[list[Any]] = payload.get("data", [])
        results: list[dict[str, Any]] = []

        for row in rows:
            if len(row) < 9:
                continue
            stock_id = str(row[0]).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            stock_name = str(row[1]).strip()
            shares = parse_int(row[2], default=0) or 0
            turnover_val = parse_number(row[3])
            open_p = parse_number(row[4])
            high_p = parse_number(row[5])
            low_p = parse_number(row[6])
            close_p = parse_number(row[7])
            if close_p is None or open_p is None or high_p is None or low_p is None:
                continue

            change_val = parse_number(row[8])
            prev_close = round(close_p - change_val, 2) if change_val is not None else None
            change_pct = (
                round((close_p - prev_close) / prev_close * 100, 2)
                if prev_close and prev_close > 0
                else None
            )
            oc_diff_pct = (
                round((close_p - open_p) / open_p * 100, 2) if open_p > 0 else None
            )

            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": stock_name,
                    "market": "TWSE",
                    "trade_date": effective_date,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "prev_close": prev_close,
                    "change_pct": change_pct,
                    "open_close_diff_pct": oc_diff_pct,
                    "volume_lots": shares // 1000,
                    "turnover_value": turnover_val,
                    "turnover_rate": None,
                }
            )
        return results

    def _fetch_stock_day_all_openapi(self) -> list[dict[str, Any]]:
        """Fallback to TWSE OpenAPI STOCK_DAY_ALL when RWD endpoint is unavailable."""
        self._throttle()
        url = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
        try:
            resp = self.session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            items = resp.json()
            if not isinstance(items, list):
                return []
        except Exception as exc:
            logger.warning("TWSE OpenAPI STOCK_DAY_ALL failed: %s", exc)
            return []

        default_date = datetime.now(TAIPEI_TZ).date()
        results: list[dict[str, Any]] = []
        for item in items:
            stock_id = str(item.get("Code", "")).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            close_p = parse_number(item.get("ClosingPrice"))
            open_p = parse_number(item.get("OpeningPrice"))
            high_p = parse_number(item.get("HighestPrice"))
            low_p = parse_number(item.get("LowestPrice"))
            if close_p is None or open_p is None or high_p is None or low_p is None:
                continue
            change_val = parse_number(item.get("Change"))
            prev_close = round(close_p - change_val, 2) if change_val is not None else None
            change_pct = (
                round((close_p - prev_close) / prev_close * 100, 2)
                if prev_close and prev_close > 0
                else None
            )
            oc_diff_pct = (
                round((close_p - open_p) / open_p * 100, 2) if open_p > 0 else None
            )
            shares = parse_int(item.get("TradeVolume"), default=0) or 0
            eff_date = parse_roc_or_iso_date(item.get("Date")) or default_date
            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": str(item.get("Name", "")).strip(),
                    "market": "TWSE",
                    "trade_date": eff_date,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "prev_close": prev_close,
                    "change_pct": change_pct,
                    "open_close_diff_pct": oc_diff_pct,
                    "volume_lots": shares // 1000,
                    "turnover_value": parse_number(item.get("TradeValue")),
                    "turnover_rate": None,
                }
            )
        return results

    def _fetch_mi_index(self, trade_date: date) -> list[dict[str, Any]]:
        """Fetch historical TWSE daily quotes via MI_INDEX for a specific date."""
        payload = self._get_json(
            "/rwd/zh/afterTrading/MI_INDEX",
            {
                "date": trade_date.strftime("%Y%m%d"),
                "type": "ALLBUT0999",
                "response": "json",
            },
        )
        if not payload or payload.get("stat") != "OK":
            return []

        tables = payload.get("tables", [])
        target_table: Optional[dict[str, Any]] = None
        for tbl in tables:
            fields = tbl.get("fields", [])
            if "證券代號" in fields and "收盤價" in fields:
                target_table = tbl
                break
        if target_table is None:
            return []

        results: list[dict[str, Any]] = []
        for row in target_table.get("data", []):
            if len(row) < 11:
                continue
            stock_id = str(row[0]).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            stock_name = str(row[1]).strip()
            shares = parse_int(row[2], default=0) or 0
            turnover_val = parse_number(row[4])
            open_p = parse_number(row[5])
            high_p = parse_number(row[6])
            low_p = parse_number(row[7])
            close_p = parse_number(row[8])
            if close_p is None or open_p is None or high_p is None or low_p is None:
                continue

            sign_html = str(row[9])
            diff_val = parse_number(row[10])
            if diff_val is not None:
                if "-" in sign_html:
                    diff_val = -abs(diff_val)
                prev_close = round(close_p - diff_val, 2)
            else:
                prev_close = None

            change_pct = (
                round((close_p - prev_close) / prev_close * 100, 2)
                if prev_close and prev_close > 0
                else None
            )
            oc_diff_pct = (
                round((close_p - open_p) / open_p * 100, 2) if open_p > 0 else None
            )

            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": stock_name,
                    "market": "TWSE",
                    "trade_date": trade_date,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "prev_close": prev_close,
                    "change_pct": change_pct,
                    "open_close_diff_pct": oc_diff_pct,
                    "volume_lots": shares // 1000,
                    "turnover_value": turnover_val,
                    "turnover_rate": None,
                }
            )
        return results
