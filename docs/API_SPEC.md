# REST & Realtime API Specification (`docs/API_SPEC.md`)

> **Single Source of Truth** for Backend (FastAPI) and Frontend (Next.js TypeScript).
> All Agents must strictly adhere to these endpoint paths, query parameters, and JSON field names.

- **Base URL (Local Dev)**: `http://localhost:8000`
- **Content-Type**: `application/json; charset=utf-8`
- **Timestamps**: ISO-8601 with Taiwan offset (`YYYY-MM-DDTHH:mm:ss+08:00`)

---

## 1. `GET /api/predictions` — 注意預測（聽牌倒推引擎）

Returns stocks that are on the verge of entering disposition ("聽牌") based on TWSE/TPEx rules:
- 連 3 天第一款注意 (`CLAUSE_1`)
- 連 5 天注意 (`CONSECUTIVE_5`)
- 10 個交易日內累計 6 次注意 (`CUMULATIVE_10D`)
- 30 個交易日內累計 12 次注意 (`CUMULATIVE_30D`)

### Query Parameters
| Param | Type | Default | Description |
|---|---|---|---|
| `market` | `string` | `"ALL"` | `"ALL"` \| `"TWSE"` \| `"TPEX"` |
| `rule_type` | `string` | `"ALL"` | `"ALL"` \| `"CLAUSE_1"` \| `"CONSECUTIVE"` \| `"CUMULATIVE"` |
| `search` | `string` | `""` | Filter by `stock_id` or `stock_name` |
| `sort_by` | `string` | `"distance_asc"` | `"distance_asc"` \| `"streak_desc"` \| `"change_desc"` |

### Response (`200 OK`)
```json
{
  "data_date": "2026-12-09",
  "is_market_open": false,
  "total": 2,
  "items": [
    {
      "stock_id": "5321",
      "stock_name": "美而快",
      "market": "TPEX",
      "current_price": 72.9,
      "change_pct": 7.21,
      "volume_lots": 1500,
      "est_volume_lots": 1500,
      "turnover_rate": 4.82,
      "attention_streak": 4,
      "attention_clause1_streak": 2,
      "attention_10d": 4,
      "attention_30d": 5,
      "offense_type": "初犯",
      "predicted_interval_min": 5,
      "trigger_rule": "連5天注意 / 連3天第一款",
      "trigger_price": 73.0,
      "distance_to_trigger_price_pct": 0.14,
      "trigger_volume_lots": 2800,
      "trigger_turnover_rate": 6.5,
      "is_tingpai_reached": false,
      "status_light": "YELLOW",
      "ma20_slope": 1.45,
      "bb_position": 7.8,
      "updated_at": "2026-12-09T13:35:00+08:00"
    }
  ]
}
```
> **Status Light Rules**:
> - `"RED"`: `is_tingpai_reached == true` (盤中/收盤價量已達處置門檻，前端顯示 `⚠️ 盤中已達處置標準`)
> - `"YELLOW"`: `distance_to_trigger_price_pct <= 3.0` (距離觸發門檻 3% 以內)
> - `"GREEN"`: Otherwise

---

## 2. `GET /api/dispositions` — 處置坐牢中（關禁閉監控）

Returns all stocks currently in their disposition period (`is_active == true`).

### Query Parameters
| Param | Type | Default | Description |
|---|---|---|---|
| `market` | `string` | `"ALL"` | `"ALL"` \| `"TWSE"` \| `"TPEX"` |
| `interval` | `string` | `"ALL"` | `"ALL"` \| `"5"` \| `"20"` |
| `offense_type` | `string` | `"ALL"` | `"ALL"` \| `"初犯"` \| `"累犯"` |
| `sort_by` | `string` | `"cumulative_return_asc"` | `"cumulative_return_asc"` \| `"cumulative_return_desc"` \| `"remaining_days_asc"` \| `"remaining_days_desc"` |
| `search` | `string` | `""` | Filter by `stock_id` or `stock_name` |

### Response (`200 OK`)
```json
{
  "data_date": "2026-12-09",
  "total": 1,
  "items": [
    {
      "stock_id": "6908",
      "stock_name": "宏碁遊戲-創",
      "market": "TWSE",
      "matching_interval_min": 5,
      "offense_type": "初犯",
      "start_date": "2026-12-04",
      "end_date": "2026-12-10",
      "total_days": 5,
      "remaining_days": 2,
      "current_price": 27.0,
      "daily_change_pct": 0.0,
      "base_close_price": 30.0,
      "cumulative_return_pct": -10.0,
      "is_prodigal_zone": true,
      "ma20_slope": 1.3,
      "bb_position": 3.0,
      "volume_lots": 185,
      "turnover_rate": 0.18,
      "reason": "最近30個營業日內曾發布處置，且連續3個營業日達第一款注意標準",
      "updated_at": "2026-12-09T13:35:00+08:00"
    }
  ]
}
```
> **Note**: `is_prodigal_zone` is `true` when `cumulative_return_pct <= -10.0` (浪子回頭觀察區).

---

## 3. `GET /api/daily-report` — 處置日報（每日盤後總結）

Aggregates daily post-market disposition and attention events.

### Query Parameters
| Param | Type | Default | Description |
|---|---|---|---|
| `date` | `string` | Latest trading date | `YYYY-MM-DD` |

### Response (`200 OK`)
```json
{
  "report_date": "2026-12-09",
  "summary": {
    "new_dispositions_count": 2,
    "upcoming_releases_count": 3,
    "new_attentions_count": 12,
    "triggered_alerts_count": 4
  },
  "new_dispositions": [
    {
      "stock_id": "6590",
      "stock_name": "普鴻",
      "market": "TPEX",
      "matching_interval_min": 5,
      "offense_type": "初犯",
      "start_date": "2026-12-10",
      "end_date": "2026-12-23",
      "base_close_price": 140.5,
      "reason": "連續三個營業日達注意交易資訊標準"
    }
  ],
  "upcoming_releases": [
    {
      "stock_id": "3653",
      "stock_name": "健策",
      "market": "TWSE",
      "matching_interval_min": 20,
      "end_date": "2026-12-10",
      "remaining_days": 1,
      "cumulative_return_pct": -5.12,
      "current_price": 4640.0
    }
  ],
  "new_attentions": [
    {
      "stock_id": "3455",
      "stock_name": "由田",
      "market": "TPEX",
      "clause": "第一款",
      "consecutive_days": 2,
      "close_price": 258.0,
      "change_pct": 1.98,
      "turnover_rate": 5.4,
      "reason": "最近六個營業日累積收盤價漲幅達32.15%"
    }
  ],
  "triggered_alerts_summary": [
    {
      "id": 101,
      "stock_id": "3026",
      "stock_name": "禾伸堂",
      "alert_type": "PRODIGAL_RETURN",
      "title": "【浪子回頭】禾伸堂(3026)",
      "message": "禾伸堂(3026) 目前處置後已跌 10.2%，達回檔觀察區！",
      "triggered_at": "2026-12-09T09:08:00+08:00"
    }
  ]
}
```

---

## 4. `GET /api/stats/disposition-performance` — 處置前後統計

Computes historical average return %, Red K probability %, Black K probability %, and open-close spread % across pre-disposition, during-disposition, and post-release periods.

### Query Parameters
| Param | Type | Default | Description |
|---|---|---|---|
| `market` | `string` | `"ALL"` | `"ALL"` \| `"TWSE"` \| `"TPEX"` |
| `interval` | `string` | `"ALL"` | `"ALL"` \| `"5"` \| `"20"` |
| `offense_type` | `string` | `"ALL"` | `"ALL"` \| `"初犯"` \| `"累犯"` |
| `lookback_days` | `integer` | `60` | Number of historical calendar/trading days to include |

### Response (`200 OK`)
```json
{
  "filters": {
    "market": "ALL",
    "interval": "ALL",
    "offense_type": "ALL",
    "lookback_days": 60
  },
  "sample_count": 48,
  "timeline_stats": [
    {
      "key": "pre_5d",
      "label": "處前5日",
      "avg_return_pct": 4.12,
      "red_k_prob_pct": 68.8,
      "black_k_prob_pct": 31.2,
      "avg_open_close_diff_pct": 2.45,
      "sample_size": 48
    },
    {
      "key": "pre_3d",
      "label": "處前3日",
      "avg_return_pct": 3.45,
      "red_k_prob_pct": 64.6,
      "black_k_prob_pct": 35.4,
      "avg_open_close_diff_pct": 1.98,
      "sample_size": 48
    },
    {
      "key": "pre_1d",
      "label": "處前1日",
      "avg_return_pct": 2.15,
      "red_k_prob_pct": 58.3,
      "black_k_prob_pct": 41.7,
      "avg_open_close_diff_pct": 1.12,
      "sample_size": 48
    },
    {
      "key": "disp_1d",
      "label": "處置第1天",
      "avg_return_pct": -0.85,
      "red_k_prob_pct": 41.7,
      "black_k_prob_pct": 58.3,
      "avg_open_close_diff_pct": -0.62,
      "sample_size": 48
    },
    {
      "key": "disp_3d",
      "label": "處置第3天",
      "avg_return_pct": -0.32,
      "red_k_prob_pct": 45.8,
      "black_k_prob_pct": 54.2,
      "avg_open_close_diff_pct": -0.15,
      "sample_size": 46
    },
    {
      "key": "disp_total",
      "label": "處置全程",
      "avg_return_pct": 1.85,
      "red_k_prob_pct": 52.1,
      "black_k_prob_pct": 47.9,
      "avg_open_close_diff_pct": 0.74,
      "sample_size": 42
    },
    {
      "key": "post_1d",
      "label": "出關後1日",
      "avg_return_pct": -1.12,
      "red_k_prob_pct": 39.5,
      "black_k_prob_pct": 60.5,
      "avg_open_close_diff_pct": -0.95,
      "sample_size": 38
    },
    {
      "key": "post_3d",
      "label": "出關後3日",
      "avg_return_pct": 0.45,
      "red_k_prob_pct": 50.0,
      "black_k_prob_pct": 50.0,
      "avg_open_close_diff_pct": 0.21,
      "sample_size": 36
    },
    {
      "key": "post_5d",
      "label": "出關後5日",
      "avg_return_pct": 1.62,
      "red_k_prob_pct": 55.6,
      "black_k_prob_pct": 44.4,
      "avg_open_close_diff_pct": 0.88,
      "sample_size": 34
    }
  ],
  "recent_cases": [
    {
      "stock_id": "3026",
      "stock_name": "禾伸堂",
      "market": "TWSE",
      "matching_interval_min": 5,
      "offense_type": "累犯",
      "period": "08/14~08/20",
      "pre_2d_pct": 6.0,
      "pre_1d_pct": 1.0,
      "disp_1d_pct": -6.0,
      "disp_2d_pct": 7.0,
      "disp_total_pct": -3.2,
      "post_1d_pct": 2.4
    }
  ]
}
```

---

## 5. Alerts & Notification Center Endpoints

### `GET /api/alerts`
Query params: `unread_only` (`bool`, default `false`), `limit` (`int`, default `50`).

```json
{
  "unread_count": 2,
  "items": [
    {
      "id": 101,
      "stock_id": "3026",
      "stock_name": "禾伸堂",
      "market": "TWSE",
      "alert_type": "PRODIGAL_RETURN",
      "severity": "CRITICAL",
      "title": "【浪子回頭】禾伸堂(3026)",
      "message": "禾伸堂(3026) 目前處置後已跌 10.2%，達回檔觀察區！",
      "trigger_value": -10.2,
      "threshold_value": -10.0,
      "triggered_at": "2026-12-09T09:08:00+08:00",
      "is_read": false
    }
  ]
}
```

### `POST /api/alerts/{id}/read`
Marks a single alert as read.
```json
{
  "id": 101,
  "is_read": true,
  "unread_count": 1
}
```

### `POST /api/alerts/read-all`
Marks all unread alerts as read.
```json
{
  "updated": 2,
  "unread_count": 0
}
```

---

## 6. Realtime Market Data & Strategy Polling / Stream

### `GET /api/realtime/quotes`
Polling endpoint called every 10–30 seconds by the frontend during trading hours (`09:00–13:30` Asia/Taipei) or manually via refresh.

Query params: `stock_ids` (optional comma-separated list, e.g. `5321,6908`).

```json
{
  "is_market_open": true,
  "last_updated": "2026-12-09T10:15:30+08:00",
  "quotes": [
    {
      "stock_id": "5321",
      "price": 73.2,
      "change_pct": 7.65,
      "volume_lots": 1820,
      "est_volume_lots": 3100,
      "is_tingpai_reached": true
    }
  ],
  "new_alerts": []
}
```

### `GET /api/realtime/stream`
Server-Sent Events (`text/event-stream`) alternative emitting `quote_update` and `alert` events with the same JSON payload structure as `GET /api/realtime/quotes`.

---

## 7. Health & Admin Trigger Endpoints (Internal / Dev)

- `GET /api/health` → `{ "status": "ok", "db": "connected", "scheduler": "running" }`
- `POST /api/admin/sync` → Triggers manual crawl + indicator calculation + strategy alert evaluation (useful for initial setup & testing).
