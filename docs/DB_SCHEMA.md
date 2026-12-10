# Database Schema Specification (`docs/DB_SCHEMA.md`)

> **Single Source of Truth** for all backend database models, crawlers, quantitative engines, and API queries.
>
> - **ORM**: SQLAlchemy 2.x (declarative models in `backend/db/models.py`)
> - **Default Engine**: SQLite (`sqlite:///./data/tw_disposition.db`), configured for seamless migration to PostgreSQL (`postgresql+psycopg2://...`) by avoiding SQLite-specific column types or raw SQL dialects.
> - **Timezone**: All `Date` values represent Taiwan trading dates (`Asia/Taipei`, `YYYY-MM-DD`). All `DateTime` values are stored in UTC or ISO-8601 with `+08:00` offset (`Asia/Taipei`).

---

## 1. `daily_quotes` — 每日收盤行情與技術指標

Stores daily OHLCV, turnover rate, and pre-computed quantitative indicators (20MA slope & Bollinger Band position) for TWSE (上市) and TPEx (上櫃) stocks. Minimum 60 trading days retained for rolling calculations and backtesting.

| Column | Type | Nullable | Default | Description |
|---|---|---|---|---|
| `id` | `Integer` | No | PK, Auto | Surrogate primary key |
| `stock_id` | `String(16)` | No | — | Stock ticker, e.g. `"2313"`, `"4971"` |
| `stock_name` | `String(64)` | No | — | Stock Chinese name, e.g. `"華通"`, `"IET-KY"` |
| `market` | `String(8)` | No | — | `"TWSE"` (上市) or `"TPEX"` (上櫃) |
| `trade_date` | `Date` | No | — | Trading date (`YYYY-MM-DD`) |
| `open` | `Float` | No | — | Opening price (元) |
| `high` | `Float` | No | — | Highest price (元) |
| `low` | `Float` | No | — | Lowest price (元) |
| `close` | `Float` | No | — | Closing price (元) |
| `prev_close` | `Float` | Yes | `NULL` | Previous trading day's close (元) |
| `change_pct` | `Float` | Yes | `NULL` | Daily price change percentage `(close - prev_close) / prev_close * 100` |
| `open_close_diff_pct` | `Float` | Yes | `NULL` | Intraday K-bar body `(close - open) / open * 100` |
| `volume_lots` | `Integer` | No | `0` | Trading volume in lots (張, 1 張 = 1,000 shares) |
| `turnover_value` | `Float` | Yes | `NULL` | Trading value in NTD (成交金額, 元) |
| `turnover_rate` | `Float` | Yes | `NULL` | Daily turnover rate (週轉率, %) |
| `ma20` | `Float` | Yes | `NULL` | 20-day Simple Moving Average of `close` (月線價格) |
| `ma20_slope` | `Float` | Yes | `NULL` | Daily 20MA slope (%): `(today_ma20 - prev_ma20) / prev_ma20 * 100` |
| `bb_upper` | `Float` | Yes | `NULL` | Bollinger Upper Band: `ma20 + 2 * std20` |
| `bb_lower` | `Float` | Yes | `NULL` | Bollinger Lower Band: `ma20 - 2 * std20` |
| `bb_position` | `Float` | Yes | `NULL` | Quantized Bollinger position (`-10.0` to `+10.0`): `((close - ma20) / (2 * std20)) * 10` |
| `created_at` | `DateTime` | No | `now()` | Record creation timestamp |

**Constraints & Indexes**:
- Unique constraint: `uq_daily_quotes_stock_date` on `(stock_id, trade_date)`
- Index: `ix_daily_quotes_trade_date` on `(trade_date)`
- Index: `ix_daily_quotes_stock_id` on `(stock_id)`

---

## 2. `attention_history` — 注意有價證券紀錄

Stores daily official attention stock announcements from TWSE (`notice.html` / API) and TPEx.

| Column | Type | Nullable | Default | Description |
|---|---|---|---|---|
| `id` | `Integer` | No | PK, Auto | Surrogate primary key |
| `stock_id` | `String(16)` | No | — | Stock ticker |
| `stock_name` | `String(64)` | No | — | Stock Chinese name |
| `market` | `String(8)` | No | — | `"TWSE"` or `"TPEX"` |
| `announce_date` | `Date` | No | — | Official announcement trading date |
| `clause` | `String(32)` | No | — | Primary triggered clause label, e.g. `"第一款"`, `"第二款"`, `"第六款"` |
| `clause_code` | `Integer` | Yes | `NULL` | Numeric clause ID (`1`..`14`) parsed from official reason |
| `reason` | `Text` | No | — | Full official attention reason text |
| `consecutive_days` | `Integer` | No | `1` | Consecutive attention trading days up to `announce_date` (連 N 天) |
| `consecutive_clause1_days` | `Integer` | No | `0` | Consecutive Clause 1 (第一款) attention days up to `announce_date` |
| `count_10d` | `Integer` | No | `1` | Total attention announcements in the trailing 10 trading days |
| `count_30d` | `Integer` | No | `1` | Total attention announcements in the trailing 30 trading days |
| `close_price` | `Float` | Yes | `NULL` | Closing price on `announce_date` |
| `change_pct` | `Float` | Yes | `NULL` | Daily change % on `announce_date` |
| `turnover_rate` | `Float` | Yes | `NULL` | Turnover rate % on `announce_date` |
| `volume_lots` | `Integer` | Yes | `NULL` | Trading volume (張) on `announce_date` |
| `raw_payload` | `JSON` | Yes | `NULL` | Original raw JSON/row from TWSE/TPEx for auditing |
| `created_at` | `DateTime` | No | `now()` | Record creation timestamp |

**Constraints & Indexes**:
- Unique constraint: `uq_attention_stock_date_clause` on `(stock_id, announce_date, clause)`
- Index: `ix_attention_announce_date` on `(announce_date)`
- Index: `ix_attention_stock_id` on `(stock_id)`

---

## 3. `disposition_history` — 處置有價證券紀錄（含目前坐牢與歷史回測）

Stores both currently active and historical disposition records from TWSE (`punish.html` / API) and TPEx.

| Column | Type | Nullable | Default | Description |
|---|---|---|---|---|
| `id` | `Integer` | No | PK, Auto | Surrogate primary key |
| `stock_id` | `String(16)` | No | — | Stock ticker |
| `stock_name` | `String(64)` | No | — | Stock Chinese name |
| `market` | `String(8)` | No | — | `"TWSE"` or `"TPEX"` |
| `announce_date` | `Date` | No | — | Date the disposition was announced |
| `start_date` | `Date` | No | — | Disposition start trading date (處置起日) |
| `end_date` | `Date` | No | — | Disposition end trading date (處置訖日) |
| `total_days` | `Integer` | No | `10` | Total disposition trading days (usually 10 or 12) |
| `matching_interval_min` | `Integer` | No | `5` | Matching interval in minutes: `5` (5分盤), `20` (20分盤), `45`, `60` |
| `offense_type` | `String(16)` | No | `"初犯"` | `"初犯"` (first offense in 30 days) or `"累犯"` (repeat offense) |
| `disposition_count` | `Integer` | No | `1` | Number of times disposed in recent window |
| `base_close_price` | `Float` | Yes | `NULL` | Closing price on the trading day immediately **before** `start_date` (進處置基準價) |
| `reason` | `Text` | No | — | Official disposition reason / triggered rule |
| `measure_summary` | `Text` | Yes | `NULL` | Summary of trading restrictions (e.g., 人工撮合、預收款券) |
| `is_active` | `Boolean` | No | `True` | `True` if currently in disposition period; `False` after release |
| `raw_payload` | `JSON` | Yes | `NULL` | Original raw JSON/row from TWSE/TPEx |
| `created_at` | `DateTime` | No | `now()` | Record creation timestamp |

**Constraints & Indexes**:
- Unique constraint: `uq_disposition_stock_start` on `(stock_id, start_date)`
- Index: `ix_disposition_is_active` on `(is_active)`
- Index: `ix_disposition_dates` on `(start_date, end_date)`

---

## 4. `alerts` — 策略通知紀錄

Stores strategy alerts displayed in the top-right Notification Center (`🔔 通知`) and real-time Toast popups.

| Column | Type | Nullable | Default | Description |
|---|---|---|---|---|
| `id` | `Integer` | No | PK, Auto | Surrogate primary key |
| `stock_id` | `String(16)` | No | — | Stock ticker |
| `stock_name` | `String(64)` | No | — | Stock Chinese name |
| `market` | `String(8)` | No | — | `"TWSE"` or `"TPEX"` |
| `alert_type` | `String(32)` | No | — | Enum: `"PRODIGAL_RETURN"` (浪子回頭), `"COMEBACK"` (東山再起), `"TINGPAI_REACHED"` (聽牌達標), `"UPCOMING_RELEASE"` (即將出關) |
| `severity` | `String(16)` | No | `"WARNING"` | `"INFO"` \| `"WARNING"` \| `"CRITICAL"` |
| `title` | `String(128)` | No | — | Short alert title, e.g. `"【浪子回頭】禾伸堂(3026)"` |
| `message` | `Text` | No | — | Detailed message, e.g. `"禾伸堂(3026) 目前處置後已跌 10.2%，達回檔觀察區！"` |
| `trigger_value` | `Float` | Yes | `NULL` | Observed metric value when triggered (e.g. `-10.2`) |
| `threshold_value` | `Float` | Yes | `NULL` | Configured threshold value (e.g. `-10.0`) |
| `trigger_date` | `Date` | No | — | Trading date of trigger (used for deduplication per day/type/stock) |
| `triggered_at` | `DateTime` | No | `now()` | Exact timestamp when the alert was generated |
| `is_read` | `Boolean` | No | `False` | Read status in Notification Center |
| `metadata_json` | `JSON` | Yes | `NULL` | Extra context (e.g. `base_close_price`, `current_price`, `bb_position`, `ma20_slope`) |

**Constraints & Indexes**:
- Unique constraint: `uq_alert_daily_dedup` on `(stock_id, alert_type, trigger_date)` (prevents duplicate spam for the same condition on the same trading day)
- Index: `ix_alerts_is_read` on `(is_read)`
- Index: `ix_alerts_triggered_at` on `(triggered_at)`

---

## 5. Technical Indicator Formulas (Shared Contract)

All backend engines must compute the following metrics consistently:

1. **月線價格 (`ma20`)**:
   $$\text{MA20}_t = \frac{1}{20} \sum_{i=0}^{19} \text{Close}_{t-i}$$
2. **月線斜率 (`ma20_slope`, %)**:
   $$\text{MA20\_Slope}_t = \frac{\text{MA20}_t - \text{MA20}_{t-1}}{\text{MA20}_{t-1}} \times 100$$
   - `< 0%`: 弱勢下彎
   - `0% ~ 0.5%`: 剛起漲／低斜率
   - `> 1.0%`: 強勢股
   - `> 3.0%`: 急漲／過陡（注意修正風險）
3. **布林通道位階 (`bb_position`, -10 ~ +10)**:
   $$\text{BB\_Position}_t = \frac{\text{Close}_t - \text{MA20}_t}{2 \times \sigma_{20, t}} \times 10$$
   - `+10`: 貼近布林上軌（高基期）
   - `0`: 回到 20MA 月線附近
   - `-10`: 貼近布林下軌（低基期）
   - Note: Values beyond `[-12, +12]` may be kept raw or clamped to `[-10, +10]` for display; store exact float rounded to 2 decimals.
