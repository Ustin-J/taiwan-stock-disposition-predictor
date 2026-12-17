"""FastAPI routers for /api/market/* and /api/internal/market/push."""

from __future__ import annotations

import os
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from backend.api.auth import require_auth
from backend.db.database import get_db
from backend.schemas_market import (
    MarketGlobalResponse,
    MarketIntradayResponse,
    MarketKlineResponse,
    MarketOverviewResponse,
    MarketPushPayload,
    MarketPushResponse,
    MarketSectorsResponse,
)
from backend.services.market_service import (
    get_market_global,
    get_market_intraday,
    get_market_kline,
    get_market_overview,
    get_market_sectors,
    get_market_txf_live,
    push_market_quote,
)

router = APIRouter(
    prefix="/api/market",
    tags=["market"],
    dependencies=[Depends(require_auth)],
)

internal_router = APIRouter(
    prefix="/api/internal/market",
    tags=["market-internal"],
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


@router.get("/overview", response_model=MarketOverviewResponse)
def market_overview() -> dict:
    return get_market_overview()


@router.get("/txf-live")
def market_txf_live() -> dict:
    return get_market_txf_live()


@router.get("/intraday", response_model=MarketIntradayResponse)
def market_intraday() -> dict:
    return get_market_intraday()


@router.get("/kline", response_model=MarketKlineResponse)
def market_kline(
    period: Literal["day", "week", "month"] = Query("day"),
    limit: int = Query(800, ge=1, le=2000),
    db: Session = Depends(get_db),
) -> dict:
    return get_market_kline(db, period=period, limit=limit)


@router.get("/sectors", response_model=MarketSectorsResponse)
def market_sectors() -> dict:
    return get_market_sectors()


@router.get("/global", response_model=MarketGlobalResponse)
def market_global() -> dict:
    return get_market_global()


@internal_router.post("/push", response_model=MarketPushResponse)
def market_push(
    payload: MarketPushPayload,
    _: None = Depends(_verify_push_token),
) -> dict:
    try:
        return push_market_quote(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
