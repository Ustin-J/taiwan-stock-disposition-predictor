"""Official TWSE / TPEx industry classification & stock name service."""

from __future__ import annotations

import json
import logging
import threading
import time as pytime
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import requests
import urllib3

from backend.crawler.twse import DEFAULT_HEADERS, is_tradable_stock_or_tdr

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

TWSE_INDUSTRY_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_INDUSTRY_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
INDUSTRY_MAP_FILE = DATA_DIR / "industry_map.json"

INDUSTRY_CODE_MAP: dict[str, str] = {
    "01": "水泥工業",
    "02": "食品工業",
    "03": "塑膠工業",
    "04": "紡織纖維",
    "05": "電機機械",
    "06": "電器電纜",
    "07": "化學工業",
    "08": "玻璃陶瓷",
    "09": "造紙工業",
    "10": "鋼鐵工業",
    "11": "橡膠工業",
    "12": "汽車工業",
    "13": "電子工業",
    "14": "建材營造",
    "15": "航運業",
    "16": "觀光餐旅",
    "17": "金融保險業",
    "18": "貿易百貨",
    "19": "綜合",
    "20": "電機機械",
    "21": "電器電纜",
    "22": "生技醫療業",
    "23": "油電燃氣業",
    "24": "半導體業",
    "25": "電腦及週邊設備業",
    "26": "光電業",
    "27": "通信網路業",
    "28": "電子零組件業",
    "29": "電子通路業",
    "30": "資訊服務業",
    "31": "其他電子業",
    "32": "文化創意業",
    "33": "農業科技業",
    "34": "電子商務",
    "35": "綠能環保",
    "36": "數位雲端",
    "37": "運動休閒",
    "38": "居家生活",
    "80": "管理股票",
    "91": "存託憑證",
    "99": "其他",
}

_LOCK = threading.Lock()
_LOADED_DATE: Optional[str] = None
_LAST_FAIL_TS: float = 0.0
_FAIL_COOLDOWN_SEC: float = 120.0
_INDUSTRY_MAP: dict[str, str] = {}
_NAME_MAP: dict[str, str] = {}
_MARKET_MAP: dict[str, str] = {}


def _today_taipei_str() -> str:
    return datetime.now(TAIPEI_TZ).date().isoformat()


def _map_industry_code(raw_code: Any) -> str:
    code = str(raw_code or "").strip()
    if not code:
        return ""
    if code.isdigit():
        padded = code.zfill(2)
        return INDUSTRY_CODE_MAP.get(padded, "")
    return code


def _load_from_disk() -> bool:
    global _LOADED_DATE, _INDUSTRY_MAP, _NAME_MAP, _MARKET_MAP
    if not INDUSTRY_MAP_FILE.exists():
        return False
    try:
        payload = json.loads(INDUSTRY_MAP_FILE.read_text(encoding="utf-8"))
        updated_date = str(payload.get("updated_date") or "")
        ind_map = payload.get("industries") or {}
        name_map = payload.get("names") or {}
        mkt_map = payload.get("markets") or {}
        if not isinstance(ind_map, dict) or not ind_map:
            return False
        _INDUSTRY_MAP = {str(k): str(v) for k, v in ind_map.items()}
        _NAME_MAP = {str(k): str(v) for k, v in name_map.items()}
        _MARKET_MAP = {str(k): str(v) for k, v in mkt_map.items()}
        _LOADED_DATE = updated_date
        return True
    except Exception as exc:
        logger.warning("Failed to load %s: %s", INDUSTRY_MAP_FILE, exc)
        return False


def _save_to_disk(updated_date: str, industries: dict[str, str], names: dict[str, str], markets: dict[str, str]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_date": updated_date,
            "industries": industries,
            "names": names,
            "markets": markets,
        }
        INDUSTRY_MAP_FILE.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("Failed to write %s: %s", INDUSTRY_MAP_FILE, exc)


def refresh_industry_map(force: bool = False) -> dict[str, str]:
    """Fetch TWSE & TPEx company industry maps, cache in memory, and persist to JSON."""
    global _LOADED_DATE, _LAST_FAIL_TS, _INDUSTRY_MAP, _NAME_MAP, _MARKET_MAP
    today_str = _today_taipei_str()

    with _LOCK:
        if not force:
            if _LOADED_DATE == today_str and _INDUSTRY_MAP:
                return dict(_INDUSTRY_MAP)
            if not _INDUSTRY_MAP and _load_from_disk() and _LOADED_DATE == today_str:
                return dict(_INDUSTRY_MAP)
            if _LAST_FAIL_TS > 0 and (pytime.monotonic() - _LAST_FAIL_TS) < _FAIL_COOLDOWN_SEC:
                return dict(_INDUSTRY_MAP)

    industries: dict[str, str] = {}
    names: dict[str, str] = {}
    markets: dict[str, str] = {}

    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)

    # 1. TWSE Listed companies
    try:
        resp = session.get(TWSE_INDUSTRY_URL, verify=False, timeout=8.0)
        resp.raise_for_status()
        rows = resp.json()
        if isinstance(rows, list):
            for row in rows:
                sid = str(row.get("公司代號") or "").strip()
                if not is_tradable_stock_or_tdr(sid):
                    continue
                name = str(row.get("公司簡稱") or "").strip()
                ind = _map_industry_code(row.get("產業別"))
                if ind:
                    industries[sid] = ind
                if name:
                    names[sid] = name
                markets[sid] = "TWSE"
    except Exception as exc:
        logger.warning("TWSE industry map fetch failed: %s", exc)

    # 2. TPEx OTC companies
    try:
        resp = session.get(TPEX_INDUSTRY_URL, verify=False, timeout=8.0)
        resp.raise_for_status()
        rows = resp.json()
        if isinstance(rows, list):
            for row in rows:
                sid = str(row.get("SecuritiesCompanyCode") or "").strip()
                if not is_tradable_stock_or_tdr(sid):
                    continue
                name = str(row.get("CompanyAbbreviation") or "").strip()
                ind = _map_industry_code(row.get("SecuritiesIndustryCode"))
                if ind:
                    industries[sid] = ind
                if name:
                    names[sid] = name
                markets[sid] = "TPEx"
    except Exception as exc:
        logger.warning("TPEx industry map fetch failed: %s", exc)

    with _LOCK:
        if industries:
            _INDUSTRY_MAP = industries
            _NAME_MAP = names
            _MARKET_MAP = markets
            _LOADED_DATE = today_str
            _LAST_FAIL_TS = 0.0
            _save_to_disk(today_str, industries, names, markets)
        else:
            _LAST_FAIL_TS = pytime.monotonic()
            if not _INDUSTRY_MAP:
                _load_from_disk()
        return dict(_INDUSTRY_MAP)


def _ensure_loaded() -> None:
    """Load industry map from memory or disk cache only (never block request threads with HTTP)."""
    today_str = _today_taipei_str()
    with _LOCK:
        if _LOADED_DATE == today_str and _INDUSTRY_MAP:
            return
        if not _INDUSTRY_MAP:
            _load_from_disk()


def get_industry(stock_id: str) -> str:
    """Return official Chinese industry name for ``stock_id`` (or empty string)."""
    _ensure_loaded()
    sid = (stock_id or "").strip()
    with _LOCK:
        return _INDUSTRY_MAP.get(sid, "")


def get_stock_name(stock_id: str) -> str:
    """Return official Chinese short name for ``stock_id`` (or empty string)."""
    _ensure_loaded()
    sid = (stock_id or "").strip()
    with _LOCK:
        return _NAME_MAP.get(sid, "")


def get_stock_market(stock_id: str) -> str:
    """Return 'TWSE' or 'TPEx' if known, else empty string."""
    _ensure_loaded()
    sid = (stock_id or "").strip()
    with _LOCK:
        return _MARKET_MAP.get(sid, "")
