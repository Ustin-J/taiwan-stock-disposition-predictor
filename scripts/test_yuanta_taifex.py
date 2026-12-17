"""Read-only Yuanta SPARK API TAIFEX futures quote test using current .env securities account."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

YUANTA_SDK_DIR = Path(r"C:\YuantaSparkAPI\YuantaSparkAPI_win-x64_Python")


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    _load_dotenv(repo_root / ".env")

    account = os.getenv("YUANTA_ACCOUNT", "").strip()
    password = os.getenv("YUANTA_PASSWORD", "").strip()
    pfx_path = os.getenv("YUANTA_PFX_PATH", "").strip()
    pfx_password = os.getenv("YUANTA_PFX_PASSWORD", "").strip()
    env_mode = os.getenv("YUANTA_ENV", "PROD").strip().upper()

    if not account or not password:
        print("Missing YUANTA_ACCOUNT or YUANTA_PASSWORD in .env")
        return 1

    from pythonnet import load

    load("coreclr")
    import clr

    clr.AddReference("System.Collections")
    from System.Collections.Generic import List

    sys.path.append(str(YUANTA_SDK_DIR))
    if sys.platform == "win32":
        os.add_dll_directory(str(YUANTA_SDK_DIR))
    clr.AddReference("YuantaSparkAPI")

    from YuantaOneAPI import (
        FiveTickA,
        OnResponseEventHandler,
        Quote,
        StockTick,
        WatchlistAll,
        YuantaSparkAPITrader,
        enumEnvironmentMode,
        enumLogType,
        enumMarketType,
        enumQuoteFiveTickIndexType,
        enumQuoteIndexType,
    )

    login_event = threading.Event()
    login_ok = {"value": False}
    counts = {"watch_snap": 0, "watch_push": 0, "tick": 0, "five_tick": 0}

    def on_response(intMark, dwIndex, strIndex, objHandle, objValue) -> None:  # noqa: N803
        try:
            if intMark == 0:
                print(f"[SYS] {objValue}")
                return
            if intMark == 1 and strIndex == "Login":
                status = objValue.LoginStatus
                print(f"[LOGIN] MsgCode={status.MsgCode} MsgContent={status.MsgContent} Count={status.Count}")
                if str(status.MsgCode) in {"0001", "00001"} or int(status.Count) > 0:
                    login_ok["value"] = True
                login_event.set()
                return
            if intMark == 1 and strIndex == "GetWatchListAll":
                q_list = getattr(objValue, "QueryWatchList", None)
                if q_list is None:
                    print("[GET_WATCH] QueryWatchList is None:", objValue)
                    return
                print(f"[GET_WATCH] count={q_list.Count}")
                for i in range(int(q_list.Count)):
                    r = q_list[i]
                    counts["watch_snap"] += 1
                    print(
                        f"  [SNAP] {r.MarketNo} {r.StkCode} ({r.StkName}) "
                        f"deal={r.DealPrice} yst={r.YstPrice} vol={r.TotalVol} "
                        f"bid={r.BuyPrice} ask={r.SellPrice}"
                    )
                return
            if intMark == 2 and strIndex == "SubscribeWatchlistAll":
                counts["watch_push"] += 1
                if objValue.IndexFlag == enumQuoteIndexType.IndexFlag29:
                    f29 = objValue.IndexFlag_29
                    print(f"[PUSH_WATCH] {objValue.StkCode} deal={f29.Deal} vol={f29.Vol} totalVol={f29.TotalVol}")
                return
            if intMark == 2 and strIndex == "SubscribeStockTick":
                counts["tick"] += 1
                if counts["tick"] <= 8:
                    t = objValue.Time
                    print(
                        f"[PUSH_TICK] {objValue.StkCode} {t.bytHour:02d}:{t.bytMin:02d}:{t.bytSec:02d} "
                        f"deal={objValue.DealPrice} vol={objValue.DealVol} inOut={objValue.InOutFlag}"
                    )
                return
            if intMark == 2 and strIndex == "SubscribeFiveTickA":
                counts["five_tick"] += 1
                if counts["five_tick"] <= 6:
                    flag = objValue.IndexFlag
                    if flag in (enumQuoteFiveTickIndexType.IndexFlag50, enumQuoteFiveTickIndexType.IndexFlag51):
                        sub = objValue.IndexFlag_50 if flag == enumQuoteFiveTickIndexType.IndexFlag50 else objValue.IndexFlag_51
                        bids = [(getattr(sub, f"BuyPrice{i}"), getattr(sub, f"BuyVol{i}")) for i in range(1, 6)]
                        asks = [(getattr(sub, f"SellPrice{i}"), getattr(sub, f"SellVol{i}")) for i in range(1, 6)]
                        print(f"[PUSH_5TICK] {objValue.StkCode} bids={bids[:3]} asks={asks[:3]}")
                    else:
                        print(f"[PUSH_5TICK:{flag}] {objValue.StkCode} val={getattr(objValue, 'Value', '')}")
                return
            if intMark == 2:
                print(f"[SUB:{strIndex}] {objValue}")
        except Exception as exc:
            print(f"[ERR] on_response({intMark}, {strIndex}): {exc}")

    api = YuantaSparkAPITrader()
    api.OnResponse += OnResponseEventHandler(on_response)
    api.SetLogType(enumLogType.COMMON)
    api.Open(enumEnvironmentMode.UAT if env_mode == "UAT" else enumEnvironmentMode.PROD)
    time.sleep(3.5)

    if pfx_path:
        api.Login(pfx_path, pfx_password, account, password)
    else:
        api.Login(account, password)

    if not login_event.wait(timeout=15.0) or not login_ok["value"]:
        print("Login failed.")
        return 1

    # Test TAIFEX near-month / continuous codes (2026-12-17 -> Dec 2026 L6 settled 12/16, Jan 2027 is A7, plus TXFPM1 night/all-session)
    codes = ["TXFPM1", "TXFA7", "TXFL6", "MXFPM1", "MXFA7", "CDFA7", "CDFL6"]
    print("Testing TAIFEX codes:", codes)

    q_list = List[Quote]()
    w_list = List[WatchlistAll]()
    t_list = List[StockTick]()
    f_list = List[FiveTickA]()
    for code in codes:
        q = Quote(); q.MarketType = enumMarketType.TAIFEX; q.StockCode = code; q_list.Add(q)
        w = WatchlistAll(); w.MarketType = enumMarketType.TAIFEX; w.StockCode = code; w_list.Add(w)
        t = StockTick(); t.MarketType = enumMarketType.TAIFEX; t.StockCode = code; t_list.Add(t)
        f = FiveTickA(); f.MarketType = enumMarketType.TAIFEX; f.StockCode = code; f_list.Add(f)

    api.GetWatchListAll(account, q_list)
    api.SubscribeWatchlistAll(account, w_list)
    api.SubscribeStockTick(account, t_list)
    api.SubscribeFiveTickA(account, f_list)

    time.sleep(10.0)
    print("SUMMARY COUNTS:", counts)

    try:
        api.UnSubscribeWatchlistAll(account, w_list)
        api.UnSubscribeStockTick(account, t_list)
        api.UnSubscribeFiveTickA(account, f_list)
        api.LogOut()
        api.Close()
        api.Dispose()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
