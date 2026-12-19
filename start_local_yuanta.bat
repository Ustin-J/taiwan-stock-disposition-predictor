@echo off
chcp 65001 >nul
setlocal
title 台股處置終端（元大即時）
set PYTHONUNBUFFERED=1
cd /d "C:\Users\user\.gemini\antigravity\scratch\tw-disposition-monitor"

echo ==================================================
echo   台股處置預測終端 QUANT v1.0（元大即時連線版）
echo ==================================================
echo [路徑] %CD%

netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo [提示] 8000 埠伺服器已在執行中，正在開啟瀏覽器...
    start "" "http://localhost:8000"
    timeout /t 2 /nobreak >nul
    goto :eof
)

echo [1/2] 正在啟動本機 FastAPI 後端伺服器 (Port 8000)...
echo [提示] 啟動後本視窗可縮小，請勿關閉此視窗（關閉將停止即時報價）。

start "" /b powershell -NoProfile -WindowStyle Hidden -Command "for ($i=0; $i -lt 30; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { Start-Process 'http://localhost:8000'; exit 0 } } catch {}; Start-Sleep -Seconds 1 }; Start-Sleep -Seconds 2; Start-Process 'http://localhost:8000'"

echo [2/2] 前台執行 Uvicorn（即時日誌如下）：
"C:\Users\user\AppData\Local\Python\pythoncore-3.14-64\python.exe" -u -m uvicorn backend.main:app --host 0.0.0.0 --port 8000

echo [結束] 伺服器已停止。
pause
