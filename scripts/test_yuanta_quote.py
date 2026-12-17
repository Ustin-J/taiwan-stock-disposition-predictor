"""Read-only Yuanta Spark API quote & 5-level orderbook test script (NO order functions)."""

from __future__ import annotations

import os
import signal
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
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    _load_dotenv(repo_root / ".env")

    account = os.getenv("YUANTA_ACCOUNT", "").strip()
    password = os.getenv("YUANTA_PASSWORD", "").strip()
    pfx_path = os.getenv("YUANTA_PFX_PATH", "").strip()
    pfx_password = os.getenv("YUANTA_PFX_PASSWORD", "").strip()
    env_mode = os.getenv("YUANTA_ENV", "PROD").strip().upper()
    stock_code = os.getenv("YUANTA_TEST_STOCK", "2330").strip()

    if not account or not password:
        print(
            "Missing YUANTA_ACCOUNT or YUANTA_PASSWORD in .env. "
            "Please add them to .env (never commit .env)."
        )
        return 1

    if not YUANTA_SDK_DIR.exists():
        print(f"Yuanta SDK directory not found: {YUANTA_SDK_DIR}")
        return 1

    try:
        from pythonnet import load

        load("coreclr")
        import clr
    except ImportError:
        print("pythonnet is not installed. Run: pip install pythonnet")
        return 1

    clr.AddReference("System.Collections")
    from System.Collections.Generic import List

    sys.path.append(str(YUANTA_SDK_DIR))
    if sys.platform == "win32":
        os.add_dll_directory(str(YUANTA_SDK_DIR))

    clr.AddReference("YuantaSparkAPI")

    # Strictly read-only imports (no order / cancel / modify classes)
    from YuantaOneAPI import (
        FiveTickA,
        OnResponseEventHandler,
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
    stop_event = threading.Event()
    login_ok = {"value": False}

    def on_response(intMark, dwIndex, strIndex, objHandle, objValue) -> None:  # noqa: N803
        try:
            if intMark == 0:
                print(f"[SYS] {objValue}")
                return

            if intMark == 1 and strIndex == "Login":
                status = objValue.LoginStatus
                msg_code = str(status.MsgCode)
                msg_content = str(status.MsgContent)
                cnt = int(status.Count)
                print(
                    f"[LOGIN] MsgCode={msg_code!r} MsgContent={msg_content!r} "
                    f"Count={cnt} RawStatus={status} RawResult={objValue}"
                )
                datas = getattr(objValue, "LoginList", None)
                if datas is not None and cnt > 0:
                    for idx in range(cnt):
                        d = datas[idx]
                        print(
                            f"  [LOGIN_DATA #{idx}] Account={d.Account} Name={d.Name} "
                            f"InvestorID={d.InvestorID} SellerNo={d.SellerNo}"
                        )
                if msg_code in {"0001", "00001"} or cnt > 0:
                    login_ok["value"] = True
                login_event.set()
                return

            if intMark == 2 and strIndex == "SubscribeStockTick":
                t = objValue.Time
                ts = f"{t.bytHour:02d}:{t.bytMin:02d}:{t.bytSec:02d}.{t.ushtMSec:03d}"
                print(
                    f"[TICK] {objValue.StkCode} {ts} "
                    f"deal={objValue.DealPrice} vol={objValue.DealVol} "
                    f"bid={objValue.BuyPrice} ask={objValue.SellPrice} "
                    f"inOutFlag={objValue.InOutFlag} type={objValue.Type}"
                )
                return

            if intMark == 2 and strIndex == "SubscribeWatchlistAll":
                flag = objValue.IndexFlag
                if flag == enumQuoteIndexType.IndexFlag29:
                    f29 = objValue.IndexFlag_29
                    t = f29.Time
                    ts = f"{t.bytHour:02d}:{t.bytMin:02d}:{t.bytSec:02d}.{t.ushtMSec:03d}"
                    print(
                        f"[WATCH] {objValue.StkCode} {ts} "
                        f"deal={f29.Deal} vol={f29.Vol} totalVol={f29.TotalVol} "
                        f"totalOutVol={f29.TotalOutVol} totalInVol={f29.TotalInVol}"
                    )
                return

            if intMark == 2 and strIndex == "SubscribeFiveTickA":
                flag = objValue.IndexFlag
                if flag in (
                    enumQuoteFiveTickIndexType.IndexFlag50,
                    enumQuoteFiveTickIndexType.IndexFlag51,
                ):
                    f50 = (
                        objValue.IndexFlag_50
                        if flag == enumQuoteFiveTickIndexType.IndexFlag50
                        else objValue.IndexFlag_51
                    )
                    bids = [
                        (getattr(f50, f"BuyPrice{i}"), getattr(f50, f"BuyVol{i}"))
                        for i in range(1, 6)
                    ]
                    asks = [
                        (getattr(f50, f"SellPrice{i}"), getattr(f50, f"SellVol{i}"))
                        for i in range(1, 6)
                    ]
                    print(f"[5TICK] {objValue.StkCode} bids={bids} asks={asks}")
                elif flag in (
                    enumQuoteFiveTickIndexType.IndexFlag20,
                    enumQuoteFiveTickIndexType.IndexFlag21,
                    enumQuoteFiveTickIndexType.IndexFlag42,
                    enumQuoteFiveTickIndexType.IndexFlag43,
                ):
                    attr = f"IndexFlag_{int(flag)}"
                    sub = getattr(objValue, attr, None)
                    if sub is not None:
                        levels = [
                            (getattr(sub, f"Price{i}"), getattr(sub, f"Vol{i}"))
                            for i in range(1, 6)
                        ]
                        print(f"[5TICK:{flag}] {objValue.StkCode} levels={levels}")
        except Exception as exc:
            print(f"[ERR] on_response({intMark}, {strIndex}): {exc}")

    def _handle_sigint(_sig, _frame) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_sigint)

    api = YuantaSparkAPITrader()
    api.OnResponse += OnResponseEventHandler(on_response)
    api.SetLogType(enumLogType.COMMON)

    mode = (
        enumEnvironmentMode.UAT
        if env_mode == "UAT"
        else enumEnvironmentMode.PROD
    )
    print(f"Opening Yuanta Spark API in {env_mode} mode...")
    open_ret = api.Open(mode)
    print(f"api.Open({env_mode}) returned: {open_ret}; waiting 4s for all hosts to connect...")
    time.sleep(4.0)

    if pfx_path:
        print(f"Logging in with PFX cert ({pfx_path}) for account={account[:4]}***...")
        login_ret = api.Login(pfx_path, pfx_password, account, password)
    else:
        print(f"Logging in with Windows cert store for account={account[:4]}***...")
        login_ret = api.Login(account, password)
    print(f"api.Login(...) immediate return: {login_ret}")

    if not login_event.wait(timeout=15.0) or not login_ok["value"]:
        print("Login failed or timed out.")
        api.Close()
        api.Dispose()
        return 1

    time.sleep(1.5)

    # Subscribe read-only quote streams for target stock (default: 2330)
    tick_list = List[StockTick]()
    tick_item = StockTick()
    tick_item.MarketType = enumMarketType.TWSE
    tick_item.StockCode = stock_code
    tick_list.Add(tick_item)
    api.SubscribeStockTick(account, tick_list)

    watch_list = List[WatchlistAll]()
    watch_item = WatchlistAll()
    watch_item.MarketType = enumMarketType.TWSE
    watch_item.StockCode = stock_code
    watch_list.Add(watch_item)
    api.SubscribeWatchlistAll(account, watch_list)

    five_list = List[FiveTickA]()
    five_item = FiveTickA()
    five_item.MarketType = enumMarketType.TWSE
    five_item.StockCode = stock_code
    five_list.Add(five_item)
    api.SubscribeFiveTickA(account, five_list)

    print(f"Subscribed read-only quotes for {stock_code}. Press Ctrl+C to exit (auto-exit in 30s)...")
    stop_event.wait(timeout=30.0)

    try:
        api.UnSubscribeStockTick(account, tick_list)
        api.UnSubscribeWatchlistAll(account, watch_list)
        api.UnSubscribeFiveTickA(account, five_list)
        api.LogOut()
        api.Close()
        api.Dispose()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
