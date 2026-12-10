# 部署指南 — Taiwan Stock Disposition Predictor

本專案已整合為 **單一服務（Single Web Service）** 架構：Next.js 靜態匯出至 `frontend/out/`，並由 FastAPI（`backend/main.py`）同時託管 `/api/*` 與前端網頁，可直接部署至 Render 免費方案。

---

## 1. 推送至 GitHub

```bash
git remote add origin https://github.com/<你的帳號>/taiwan-stock-disposition-predictor.git
git push -u origin main
```

---

## 2. 部署至 Render（Blueprint 或 Web Service）

### 方式 A：使用 `render.yaml`（推薦）
1. 登入 [Render Dashboard](https://dashboard.render.com/) → **New +** → **Blueprint**。
2. 選擇你的 GitHub 倉庫，Render 會自動讀取根目錄的 `render.yaml` 並建立免費 Web Service。

### 方式 B：手動建立 Web Service
- **Runtime**: `Python 3`
- **Build Command**:
  ```bash
  pip install -r backend/requirements.txt && cd frontend && npm install && npm run build
  ```
- **Start Command**:
  ```bash
  uvicorn backend.main:app --host 0.0.0.0 --port $PORT
  ```
- **Environment Variables**:
  - `TZ=Asia/Taipei`

> **休眠喚醒自動補資料**：Render 免費方案重啟後若本地 SQLite 為空，`backend/main.py` 會在背景自動執行近 22 個交易日回補與今日官方資料同步，確保網頁開啟即可看到完整數據。
