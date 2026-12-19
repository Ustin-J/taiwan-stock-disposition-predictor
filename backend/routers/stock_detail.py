"""FastAPI routers for /api/stock/{stock_id}/* and /api/internal/stock/push."""

from __future__ import annotations

import os
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from backend.api.auth import require_auth
from backend.db.database import get_db
from backend.schemas_stock import (
    StockAttentionMonitorResponse,
    StockIntradayResponse,
    StockKlineResponse,
    StockPushPayload,
    StockPushResponse,
)
from backend.services.stock_detail_service import (
    get_stock_attention_monitor_payload,
    get_stock_intraday_payload,
    get_stock_kline_payload,
    push_stock_payload,
)

router = APIRouter(
    prefix="/api/stock",
    tags=["stock-detail"],
    dependencies=[Depends(require_auth)],
)

internal_router = APIRouter(
    prefix="/api/internal/stock",
    tags=["stock-detail-internal"],
)


def _verify_push_token(
    x_market_push_token: Optional[str] = Header(default=None, alias="X-Market-Push-Token"),
    authorization: Optional[str] = Header(default=None),
) -> None:
    expected = os.getenv("MARKET_PUSH_TOKEN", "").strip()
    if not expected:
        local_skip = os.getenv("LOCAL_SKIP_AUTH", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if local_skip and not os.getenv("RENDER", "").strip():
            expected = "dev-market-push-token"
        else:
            raise HTTPException(status_code=503, detail="MARKET_PUSH_TOKEN is not configured")

    provided = (x_market_push_token or "").strip()
    if not provided and authorization:
        if authorization.lower().startswith("bearer "):
            provided = authorization[7:].strip()
        else:
            provided = authorization.strip()

    if not provided or provided != expected:
        raise HTTPException(status_code=401, detail="Invalid market push token")


@router.get("/{stock_id}/intraday", response_model=StockIntradayResponse)
def stock_intraday(
    stock_id: str,
    db: Session = Depends(get_db),
) -> dict:
    return get_stock_intraday_payload(db, stock_id)


@router.get("/{stock_id}/kline", response_model=StockKlineResponse)
def stock_kline(
    stock_id: str,
    period: Literal["day", "week", "month", "adj_day", "5m", "15m", "60m"] = Query("day"),
    limit: int = Query(800, ge=1, le=2000),
    force: bool = Query(False),
    db: Session = Depends(get_db),
) -> dict:
    return get_stock_kline_payload(db, stock_id, period=period, limit=limit, force=force)


@router.get("/{stock_id}/attention-monitor", response_model=StockAttentionMonitorResponse)
def stock_attention_monitor(
    stock_id: str,
    db: Session = Depends(get_db),
) -> dict:
    return get_stock_attention_monitor_payload(db, stock_id)


@internal_router.post("/push", response_model=StockPushResponse)
def stock_push(
    payload: StockPushPayload,
    _: None = Depends(_verify_push_token),
) -> dict:
    try:
        return push_stock_payload(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NotImplementedError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
