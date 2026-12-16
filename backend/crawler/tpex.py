"""TPEx (上櫃) official data crawlers with polite rate limiting and fallbacks."""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from backend.crawler.twse import (
    DEFAULT_HEADERS,
    TAIPEI_TZ,
    compute_disposition_trading_days,
    extract_clause_info,
    extract_matching_interval,
    extract_offense_type,
    is_tradable_stock_or_tdr,
    parse_date_range,
    parse_int,
    parse_number,
    parse_roc_or_iso_date,
)

logger = logging.getLogger(__name__)

TPEX_HEADERS = {
    **DEFAULT_HEADERS,
    "Referer": "https://www.tpex.org.tw/",
}


class TPExCrawler:
    """Polite HTTP crawler for TPEx official announcements and daily quotes."""

    BASE_URL = "https://www.tpex.org.tw"

    def __init__(self, rate_limit_sec: float = 0.6, timeout: float = 15.0) -> None:
        self.rate_limit_sec = rate_limit_sec
        self.timeout = timeout
        self.session = requests.Session()
        self.session.verify = False
        self.session.headers.update(TPEX_HEADERS)
        self._last_request_ts = 0.0

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.rate_limit_sec:
            time.sleep(self.rate_limit_sec - elapsed)
        self._last_request_ts = time.monotonic()

    def _get_json(
        self, url: str, params: Optional[dict[str, Any]] = None, retries: int = 2
    ) -> Any:
        is_bulletin = "/www/zh-tw/bulletin/" in url
        headers = {"Cache-Control": "no-cache", "Pragma": "no-cache"} if is_bulletin else None
        for attempt in range(retries):
            self._throttle()
            req_params = dict(params) if params is not None else {}
            if is_bulletin:
                req_params["_"] = str(int(time.time() * 1000))
            try:
                resp = self.session.get(
                    url,
                    params=req_params or None,
                    headers=headers,
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                if attempt < retries - 1:
                    time.sleep(0.8)
                    continue
                logger.warning("TPEx request failed (%s): %s", url, exc)
                return None

    @staticmethod
    def _extract_rows(payload: Any) -> list[list[Any]]:
        if not isinstance(payload, dict):
            return []
        tables = payload.get("tables")
        if isinstance(tables, list) and tables:
            data = tables[0].get("data")
            if isinstance(data, list):
                return data
        aa_data = payload.get("aaData")
        if isinstance(aa_data, list):
            return aa_data
        return []

    def fetch_attention_notices(
        self, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """Fetch TPEx attention stock announcements (上櫃注意有價證券)."""
        payload = self._get_json(
            f"{self.BASE_URL}/www/zh-tw/bulletin/attention",
            {
                "startDate": start_date.strftime("%Y/%m/%d"),
                "endDate": end_date.strftime("%Y/%m/%d"),
                "response": "json",
            },
            retries=3,
        )
        rows = self._extract_rows(payload)
        if rows:
            return self._parse_attention_rows(rows, end_date)

        # Fallback to TPEx OpenAPI
        openapi = self._get_json(
            f"{self.BASE_URL}/openapi/v1/tpex_trading_warning_information"
        )
        if isinstance(openapi, list):
            return self._parse_attention_openapi(openapi, start_date, end_date)
        return []

    def fetch_cumulative_warnings(self) -> dict[str, dict[str, Any]]:
        """Fetch official TPEx cumulative abnormal attention stocks (warning)."""
        payload = self._get_json(
            f"{self.BASE_URL}/www/zh-tw/bulletin/warning", {"response": "json"}
        )
        rows = self._extract_rows(payload)
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            if len(row) < 4:
                continue
            stock_id = str(row[1]).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            stock_name = re.sub(r"\([^)]*\)$", "", str(row[2]).strip()).strip()
            warning_text = str(row[3]).strip()
            out[stock_id] = {
                "stock_id": stock_id,
                "stock_name": stock_name,
                "market": "TPEX",
                "warning_text": warning_text,
            }
        return out

    def _parse_attention_rows(
        self, rows: list[list[Any]], default_date: date
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for row in rows:
            if len(row) < 6:
                continue
            stock_id = str(row[1]).strip() if len(row) > 1 else ""
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            stock_name = re.sub(r"\([^)]*\)$", "", str(row[2]).strip()).strip()
            cum_count = parse_int(row[3], default=1) or 1
            reason = str(row[4]).strip()
            ann_date = parse_roc_or_iso_date(row[5]) or default_date
            close_price = parse_number(row[6]) if len(row) > 6 else None
            clause, clause_code = extract_clause_info(reason)
            consec_match = re.search(r"連(\d+)次|連續(\d+)個營業日", reason)
            consec_days = (
                int(consec_match.group(1) or consec_match.group(2) or 1)
                if consec_match
                else 1
            )
            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": stock_name,
                    "market": "TPEX",
                    "announce_date": ann_date,
                    "clause": clause,
                    "clause_code": clause_code,
                    "reason": reason or "達公布注意交易資訊標準",
                    "consecutive_days": consec_days,
                    "consecutive_clause1_days": consec_days if clause_code == 1 else 0,
                    "count_10d": cum_count,
                    "count_30d": cum_count,
                    "close_price": close_price,
                    "change_pct": None,
                    "turnover_rate": None,
                    "volume_lots": None,
                    "raw_payload": {"row": row},
                }
            )
        return results

    def _parse_attention_openapi(
        self, items: list[dict[str, Any]], start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for item in items:
            stock_id = str(item.get("SecuritiesCompanyCode", "")).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            ann_date = parse_roc_or_iso_date(item.get("Date")) or end_date
            if ann_date < start_date or ann_date > end_date:
                continue
            reason = str(item.get("TradingInformation", "")).strip()
            clause, clause_code = extract_clause_info(reason)
            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": str(item.get("CompanyName", "")).strip(),
                    "market": "TPEX",
                    "announce_date": ann_date,
                    "clause": clause,
                    "clause_code": clause_code,
                    "reason": reason or "達公布注意交易資訊標準",
                    "consecutive_days": 1,
                    "consecutive_clause1_days": 1 if clause_code == 1 else 0,
                    "count_10d": 1,
                    "count_30d": 1,
                    "close_price": parse_number(item.get("Close")),
                    "change_pct": None,
                    "turnover_rate": None,
                    "volume_lots": None,
                    "raw_payload": item,
                }
            )
        return results

    def fetch_dispositions(
        self, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """Fetch TPEx disposition announcements (上櫃處置有價證券), bulletin primary + OpenAPI fallback."""
        import time as pytime

        today = datetime.now(TAIPEI_TZ).date()
        merged: dict[tuple[str, date], dict[str, Any]] = {}

        # 1. Primary: Fetch bulletin/disposal with date range, cache-busting, & retries
        rows: list[list[Any]] = []
        for attempt in range(3):
            payload = self._get_json(
                f"{self.BASE_URL}/www/zh-tw/bulletin/disposal",
                {
                    "startDate": start_date.strftime("%Y/%m/%d"),
                    "endDate": end_date.strftime("%Y/%m/%d"),
                    "response": "json",
                },
            )
            rows = self._extract_rows(payload)
            if rows:
                break
            if attempt < 2:
                pytime.sleep(1.0)
        if rows:
            for item in self._parse_disposition_rows(rows, end_date, today):
                merged[(item["stock_id"], item["start_date"])] = item

        # 2. Fallback / supplement: Fetch TPEx OpenAPI without overwriting primary rows
        openapi = None
        for attempt in range(2):
            openapi = self._get_json(f"{self.BASE_URL}/openapi/v1/tpex_disposal_information")
            if isinstance(openapi, list) and len(openapi) > 0:
                break
            if attempt < 1:
                pytime.sleep(1.0)
        if isinstance(openapi, list):
            for item in self._parse_disposition_openapi(openapi, today):
                if item["end_date"] >= start_date or item["announce_date"] >= start_date:
                    key = (item["stock_id"], item["start_date"])
                    if key not in merged:
                        merged[key] = item

        results = list(merged.values())
        upcoming_cnt = sum(1 for r in results if r["start_date"] > today)
        logger.info(
            "TPEx fetch_dispositions: total=%d, upcoming(start_date>%s)=%d",
            len(results),
            today,
            upcoming_cnt,
        )
        return results

    def _parse_disposition_rows(
        self, rows: list[list[Any]], default_date: date, today: date
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for row in rows:
            if len(row) < 7:
                continue
            ann_date = parse_roc_or_iso_date(row[1]) or default_date
            stock_id = str(row[2]).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            stock_name = re.sub(r"\([^)]*\)$", "", str(row[3]).strip()).strip()
            period_text = str(row[5]).strip()
            reason = str(row[6]).strip()
            measure = str(row[7]).strip() if len(row) > 7 else ""
            content = str(row[8]).strip() if len(row) > 8 else ""

            d_start, d_end = parse_date_range(period_text)
            if d_start is None:
                d_start = ann_date + timedelta(days=1)
            if d_end is None:
                d_end = d_start + timedelta(days=13)

            interval = extract_matching_interval(f"{measure} {content} {reason}")
            offense_type = extract_offense_type(f"{measure} {content} {reason}", 1)
            total_days = compute_disposition_trading_days(
                d_start, d_end, f"{measure} {content} {reason}", offense_type
            )

            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": stock_name,
                    "market": "TPEX",
                    "announce_date": ann_date,
                    "start_date": d_start,
                    "end_date": d_end,
                    "total_days": total_days,
                    "matching_interval_min": interval,
                    "offense_type": offense_type,
                    "disposition_count": 2 if offense_type == "累犯" else 1,
                    "base_close_price": None,
                    "reason": reason or content or "達處置交易資訊標準",
                    "measure_summary": measure or f"每{interval}分鐘撮合一次",
                    "is_active": d_start <= today <= d_end,
                    "raw_payload": {"row": row},
                }
            )
        return results

    def _parse_disposition_openapi(
        self, items: list[dict[str, Any]], today: date
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for item in items:
            stock_id = str(item.get("SecuritiesCompanyCode", "")).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            ann_date = parse_roc_or_iso_date(item.get("Date")) or today
            period = str(item.get("DispositionPeriod", "")).strip()
            d_start, d_end = parse_date_range(period)
            if d_start is None:
                d_start = ann_date + timedelta(days=1)
            if d_end is None:
                d_end = d_start + timedelta(days=13)
            measure = str(
                item.get("DisposalCondition") or item.get("DispositionMeasures") or ""
            ).strip()
            reason = str(
                item.get("DispositionReasons") or item.get("Reason") or measure
            ).strip()
            interval = extract_matching_interval(f"{measure} {reason}")
            offense_type = extract_offense_type(f"{measure} {reason}", 1)
            total_days = compute_disposition_trading_days(
                d_start, d_end, f"{measure} {reason}", offense_type
            )
            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": str(item.get("CompanyName", "")).strip(),
                    "market": "TPEX",
                    "announce_date": ann_date,
                    "start_date": d_start,
                    "end_date": d_end,
                    "total_days": total_days,
                    "matching_interval_min": interval,
                    "offense_type": offense_type,
                    "disposition_count": 2 if offense_type == "累犯" else 1,
                    "base_close_price": None,
                    "reason": reason or "達處置交易資訊標準",
                    "measure_summary": measure or f"每{interval}分鐘撮合一次",
                    "is_active": d_start <= today <= d_end,
                    "raw_payload": item,
                }
            )
        return results

    def fetch_daily_quotes_all(self, trade_date: Optional[date] = None) -> list[dict[str, Any]]:
        """Fetch TPEx daily quotes for a specific date or latest available."""
        target = trade_date or datetime.now(TAIPEI_TZ).date()
        payload = self._get_json(
            f"{self.BASE_URL}/www/zh-tw/afterTrading/dailyQuotes",
            {"date": target.strftime("%Y/%m/%d"), "response": "json"},
        )
        rows = self._extract_rows(payload)
        if rows:
            effective_date = parse_roc_or_iso_date(payload.get("date")) or target
            return self._parse_daily_rows(rows, effective_date)

        if trade_date is None:
            openapi = self._get_json(
                f"{self.BASE_URL}/openapi/v1/tpex_mainboard_daily_close_quotes"
            )
            if isinstance(openapi, list):
                return self._parse_daily_openapi(openapi, target)
        return []

    def _parse_daily_rows(
        self, rows: list[list[Any]], effective_date: date
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for row in rows:
            if len(row) < 9:
                continue
            stock_id = str(row[0]).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            stock_name = str(row[1]).strip()
            close_p = parse_number(row[2])
            change_val = parse_number(row[3])
            open_p = parse_number(row[4])
            high_p = parse_number(row[5])
            low_p = parse_number(row[6])
            shares = parse_int(row[7], default=0) or 0
            turnover_val = parse_number(row[8])
            if close_p is None or open_p is None or high_p is None or low_p is None:
                continue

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
                    "market": "TPEX",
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

    def _parse_daily_openapi(
        self, items: list[dict[str, Any]], default_date: date
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for item in items:
            stock_id = str(item.get("SecuritiesCompanyCode", "")).strip()
            if not is_tradable_stock_or_tdr(stock_id):
                continue
            close_p = parse_number(item.get("Close"))
            open_p = parse_number(item.get("Open"))
            high_p = parse_number(item.get("High"))
            low_p = parse_number(item.get("Low"))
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
            shares = parse_int(item.get("TradingShares"), default=0) or 0
            eff_date = parse_roc_or_iso_date(item.get("Date")) or default_date
            results.append(
                {
                    "stock_id": stock_id,
                    "stock_name": str(item.get("CompanyName", "")).strip(),
                    "market": "TPEX",
                    "trade_date": eff_date,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "prev_close": prev_close,
                    "change_pct": change_pct,
                    "open_close_diff_pct": oc_diff_pct,
                    "volume_lots": shares // 1000,
                    "turnover_value": parse_number(item.get("TransactionAmount")),
                    "turnover_rate": None,
                }
            )
        return results
