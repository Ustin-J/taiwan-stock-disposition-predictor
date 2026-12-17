@echo off
chcp 65001 >nul
setlocal
cd /d "C:\Users\user\.gemini\antigravity\scratch\tw-disposition-monitor"

echo ==================================================
echo   台股處置預測終端 QUANT v1.0（元大即時連線版）
echo ==================================================

netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo [提示] 8000 埠已在執行中，將直接重用現有伺服器並開啟瀏覽器...
    start "" "http://localhost:8000"
    goto :eof
)

echo [1/2] 正在背景啟動本機 FastAPI 後端伺服器 (Port 8000)...
start "TW Disposition Monitor (Yuanta)" /min cmd /k "cd /d C:\Users\user\.gemini\antigravity\scratch\tw-disposition-monitor && "C:\Users\user\AppData\Local\Python\pythoncore-3.14-64\python.exe" -m uvicorn backend.main:app --host 0.0.0.0 --port 8000"

echo [2/2] 等待後端服務就緒...
powershell -NoProfile -Command "for ($i=0; $i -lt 30; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Seconds 1 }; exit 1"

if %errorlevel%==0 (
    echo [完成] 伺服器已啟動，正在開啟 http://localhost:8000 ...
    start "" "http://localhost:8000"
) else (
    echo [警告] 等待逾時，請檢查「TW Disposition Monitor (Yuanta)」視窗訊息。
    pause
)
