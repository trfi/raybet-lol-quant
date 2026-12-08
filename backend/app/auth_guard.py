"""HMAC-signed bearer authentication middleware for public VPS/Dokploy deployments."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware

from backend.config import get_settings

TOKEN_TTL_SEC = 7 * 24 * 3600
_PROCESS_NONCE = secrets.token_hex(16)
_EXEMPT_PREFIXES = ("/api/health", "/api/auth/", "/health")


class LoginRequest(BaseModel):
    password: str


def _signing_key(password: str) -> bytes:
    return hashlib.sha256(f"raybet-desk-auth:{password}:{_PROCESS_NONCE}".encode("utf-8")).digest()


def issue_dashboard_token(password: str, ttl_sec: int = TOKEN_TTL_SEC) -> tuple[str, int]:
    exp = int(time.time()) + ttl_sec
    payload = f"v1.{exp}"
    sig = hmac.new(_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}", ttl_sec


def verify_dashboard_token(token: str, password: str) -> bool:
    if not password:
        return True
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or parts[0] != "v1":
        return False
    try:
        exp = int(parts[1])
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{parts[0]}.{parts[1]}"
    expected = hmac.new(_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(parts[2], expected)


def extract_request_token(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.query_params.get("token") or "").strip()


class DashboardAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Any) -> Any:
        path = request.url.path
        if not path.startswith("/api/") or request.method == "OPTIONS":
            return await call_next(request)
        if any(path == p or path.startswith(p) for p in _EXEMPT_PREFIXES):
            return await call_next(request)

        password = (get_settings().dashboard_password or "").strip()
        if not password:
            return await call_next(request)

        token = extract_request_token(request)
        if not verify_dashboard_token(token, password):
            return JSONResponse(
                status_code=401,
                content={"detail": "Phiên đăng nhập hết hạn hoặc chưa xác thực. Vui lòng nhập mật khẩu Dashboard."},
            )
        return await call_next(request)


auth_router = APIRouter(prefix="/api", tags=["auth"])


@auth_router.get("/health")
async def api_health() -> dict[str, str]:
    return {"status": "ok"}


@auth_router.get("/auth/status")
async def get_auth_status(request: Request) -> dict[str, bool]:
    password = (get_settings().dashboard_password or "").strip()
    if not password:
        return {"auth_required": False, "authenticated": True}
    token = extract_request_token(request)
    return {"auth_required": True, "authenticated": verify_dashboard_token(token, password)}


@auth_router.post("/auth/login")
async def post_auth_login(req: LoginRequest) -> dict[str, Any]:
    password = (get_settings().dashboard_password or "").strip()
    if not password:
        token, ttl = issue_dashboard_token("open")
        return {"token": token, "expires_in_sec": ttl}
    if not hmac.compare_digest(req.password or "", password):
        raise HTTPException(status_code=401, detail="Mật khẩu Dashboard không đúng.")
    token, ttl = issue_dashboard_token(password)
    return {"token": token, "expires_in_sec": ttl}
