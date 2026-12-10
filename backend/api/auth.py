"""Google OAuth 2.0 authentication & signed HTTP-only cookie session."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import secrets
from typing import Any, Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

logger = logging.getLogger(__name__)


def _load_local_env() -> None:
    """Load backend/.env if present without overriding existing env vars."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
    except Exception as exc:
        logger.debug("Failed to read backend/.env: %s", exc)


_load_local_env()

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE_NAME = "tw_disp_session"
STATE_COOKIE_NAME = "tw_disp_oauth_state"
SESSION_MAX_AGE_SEC = 7 * 24 * 60 * 60  # 7 days

_FALLBACK_SECRET = secrets.token_urlsafe(32)


def _get_session_secret() -> str:
    return os.getenv("SESSION_SECRET", "").strip() or _FALLBACK_SECRET


def _get_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_get_session_secret(), salt="tw-disp-session-v1")


def _is_dev_bypass() -> bool:
    """Allow auth bypass ONLY when not running on Render AND LOCAL_SKIP_AUTH/DEV_BYPASS_AUTH is true."""
    if os.getenv("RENDER", "").strip():
        return False
    truthy = {"1", "true", "yes", "on"}
    local_skip = os.getenv("LOCAL_SKIP_AUTH", "false").strip().lower() in truthy
    dev_bypass = os.getenv("DEV_BYPASS_AUTH", "false").strip().lower() in truthy
    return local_skip or dev_bypass


def _get_allowed_emails() -> set[str]:
    raw = os.getenv("ALLOWED_GMAIL_EMAILS", "").strip()
    if not raw:
        return set()
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def _resolve_proto_and_host(request: Request) -> tuple[str, str]:
    proto_hdr = request.headers.get("x-forwarded-proto", "")
    proto = proto_hdr.split(",")[0].strip() if proto_hdr else request.url.scheme
    host_hdr = request.headers.get("x-forwarded-host", "") or request.headers.get("host", "")
    host = host_hdr.split(",")[0].strip() if host_hdr else request.url.netloc
    return proto, host


def _build_callback_url(request: Request) -> str:
    proto, host = _resolve_proto_and_host(request)
    return f"{proto}://{host}/api/auth/callback"


def get_session_user(request: Request) -> Optional[dict[str, Any]]:
    if _is_dev_bypass():
        return {
            "authenticated": True,
            "email": "local-dev@localhost",
            "name": "Local Dev",
            "picture": "",
        }
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    try:
        data = _get_serializer().loads(token, max_age=SESSION_MAX_AGE_SEC)
        if not isinstance(data, dict) or not data.get("email"):
            return None
        allowed = _get_allowed_emails()
        email = str(data["email"]).strip().lower()
        if allowed and email not in allowed:
            return None
        return {
            "authenticated": True,
            "email": email,
            "name": str(data.get("name") or email),
            "picture": str(data.get("picture") or ""),
        }
    except (BadSignature, SignatureExpired):
        return None


def require_auth(request: Request) -> dict[str, Any]:
    """FastAPI dependency protecting all business endpoints."""
    user = get_session_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


@router.get("/login")
def auth_login(request: Request) -> RedirectResponse:
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        return RedirectResponse(url="/?error=oauth_not_configured", status_code=302)

    callback_url = _build_callback_url(request)
    proto, _ = _resolve_proto_and_host(request)
    state = secrets.token_urlsafe(24)

    params = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email profile",
            "access_type": "online",
            "prompt": "select_account",
            "state": state,
        }
    )
    resp = RedirectResponse(
        url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}",
        status_code=302,
    )
    resp.set_cookie(
        key=STATE_COOKIE_NAME,
        value=state,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=(proto == "https"),
    )
    return resp


@router.get("/callback")
async def auth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
) -> RedirectResponse:
    if error or not code:
        return RedirectResponse(url="/?error=oauth_denied", status_code=302)

    expected_state = request.cookies.get(STATE_COOKIE_NAME)
    if not expected_state or not state or not secrets.compare_digest(expected_state, state):
        return RedirectResponse(url="/?error=invalid_state", status_code=302)

    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return RedirectResponse(url="/?error=oauth_not_configured", status_code=302)

    callback_url = _build_callback_url(request)
    proto, _ = _resolve_proto_and_host(request)

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            token_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": callback_url,
                    "grant_type": "authorization_code",
                },
            )
            token_resp.raise_for_status()
            access_token = token_resp.json().get("access_token")
            if not access_token:
                return RedirectResponse(url="/?error=token_exchange_failed", status_code=302)

            userinfo_resp = await client.get(
                "https://www.googleapis.com/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            userinfo_resp.raise_for_status()
            userinfo = userinfo_resp.json()
    except Exception as exc:
        logger.warning("Google OAuth callback failed: %s", exc)
        return RedirectResponse(url="/?error=oauth_failed", status_code=302)

    email = str(userinfo.get("email") or "").strip().lower()
    if not email:
        return RedirectResponse(url="/?error=missing_email", status_code=302)

    allowed = _get_allowed_emails()
    if allowed and email not in allowed:
        resp = RedirectResponse(url="/?error=unauthorized", status_code=302)
        resp.delete_cookie(STATE_COOKIE_NAME)
        return resp

    payload = {
        "email": email,
        "name": str(userinfo.get("name") or email),
        "picture": str(userinfo.get("picture") or ""),
    }
    signed = _get_serializer().dumps(payload)

    resp = RedirectResponse(url="/", status_code=302)
    resp.delete_cookie(STATE_COOKIE_NAME)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=signed,
        max_age=SESSION_MAX_AGE_SEC,
        httponly=True,
        samesite="lax",
        secure=(proto == "https"),
    )
    return resp


@router.get("/me")
def auth_me(request: Request) -> dict[str, Any]:
    user = get_session_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


@router.post("/logout")
def auth_logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE_NAME)
    response.delete_cookie(STATE_COOKIE_NAME)
    return {"ok": True}
