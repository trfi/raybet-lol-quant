from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.providers.raybet.credentials import (
    DEFAULT_DATA_DIR,
    RaybetSessionState,
    apply_localstorage_dict,
    apply_user_token_value,
    decode_jwt_claims,
    estimate_token_ttl_sec,
    load_session_from_disk,
    persist_session_to_disk,
)
from backend.providers.raybet.models import (
    GAME_API_MIRRORS,
    MERCHANT_API_MIRRORS,
    CaptchaRequiredError,
    RaybetAccountProfile,
    RaybetAuthError,
    RaybetBlockedError,
)

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_HTTP_HEADERS = {"User-Agent": _DEFAULT_UA, "Origin": "https://www.rbvn6.com", "Referer": "https://www.rbvn6.com/"}


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _resolve_validated_token_ttl_sec(session: RaybetSessionState) -> int | None:
    ttl = estimate_token_ttl_sec(session)
    return ttl if (ttl is not None and ttl > 0) else None


class RaybetAuthManager:
    def __init__(
        self,
        data_dir: Path = DEFAULT_DATA_DIR,
        proxy_url: str | None = None,
        session: RaybetSessionState | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.proxy_url = proxy_url or None
        self.session = session or load_session_from_disk(data_dir)

    def auth_headers(self, lang: str = "vi_VN") -> dict[str, str]:
        if not self.session.jwt:
            raise RaybetAuthError("Missing Raybet game JWT.")
        return {"lang": lang, "Authorization": f"Bearer {self.session.jwt}", "Pragma": "no-cache"}

    async def validate_game_jwt(self, client: httpx.AsyncClient) -> RaybetAccountProfile:
        if not self.session.jwt:
            raise RaybetAuthError("Raybet game JWT is empty.")
        last_err: Exception | None = None
        for base in GAME_API_MIRRORS:
            try:
                resp = await client.get(f"{base}/user", headers=self.auth_headers())
                if resp.status_code == 403:
                    raise RaybetBlockedError(f"HTTP 403 Forbidden from {base}/user")
                payload = resp.json()
                code = payload.get("code")
                if code == 200 and isinstance(payload.get("result"), dict):
                    r = payload["result"]
                    prof = RaybetAccountProfile(
                        user_id=int(r.get("id") or 0),
                        username=str(r.get("username") or self.session.username or ""),
                        nickname=str(r.get("nickname") or ""),
                        currency=str(r.get("currency") or "VND(K)"),
                        balance_k=float(r.get("balance") or 0.0),
                        status=int(r.get("status") or 1),
                        max_stake_pct=float(r.get("max_stake") or 0.0),
                        max_bonus_k=float(r.get("max_bonus") or 0.0),
                    )
                    self.session.username = prof.username
                    self.session.user_id = prof.user_id
                    self.session.cached_balance_k = prof.balance_k
                    return prof
                if code in (401, 500):
                    raise RaybetAuthError(f"Game JWT rejected (code={code}, desc={payload.get('desc')})")
            except (RaybetBlockedError, RaybetAuthError):
                raise
            except Exception as exc:
                last_err = exc
        raise RaybetAuthError(f"Unable to validate Raybet JWT across mirrors: {last_err}")

    async def refresh_jwt_via_merchant_token(self, client: httpx.AsyncClient) -> str:
        if not self.session.merchant_token:
            raise RaybetAuthError("Missing merchant userToken for gameUrl JWT refresh.")
        params = {
            "lobbyUrl": "https://www.rbvn6.com/",
            "gameCode": "esports",
            "platName": "esports",
            "token": self.session.merchant_token,
            "platform": 1,
            "platformName": 1,
            "deviceId": self.session.device_id or secrets.token_hex(16),
        }
        for base in MERCHANT_API_MIRRORS:
            resp = await client.get(f"{base}/user/gameUrl", params=params, headers={"Content-Language": "vi-VN"})
            if resp.status_code == 403:
                raise RaybetBlockedError(f"HTTP 403 Forbidden from {base}/user/gameUrl")
            body = resp.json()
            if body.get("result") == 0 and isinstance(body.get("data"), dict):
                url = str(body["data"].get("url") or "")
                if "payload=" in url:
                    fresh_jwt = url.split("payload=", 1)[1].split("&", 1)[0]
                    if fresh_jwt:
                        self.session.jwt = fresh_jwt
                        return fresh_jwt
            if body.get("result") == 401:
                raise RaybetAuthError("Merchant userToken expired (401).")
        raise RaybetAuthError("Failed to refresh game JWT from /user/gameUrl.")

    async def check_login_captcha_gate(self, client: httpx.AsyncClient) -> None:
        params = {"platform": 1, "platformName": 1, "deviceId": self.session.device_id}
        resp = await client.get(f"{MERCHANT_API_MIRRORS[0]}/register/info", params=params)
        if resp.status_code == 403:
            raise RaybetBlockedError("HTTP 403 on /register/info")
        if resp.json().get("enable"):
            raise CaptchaRequiredError(
                "Raybet /user/login requires Cloudflare Turnstile / GeeTest CAPTCHA; "
                "paste fresh localStorage.json via Hot Token Updater."
            )

    async def ensure_authenticated(self, client: httpx.AsyncClient) -> RaybetAccountProfile:
        if self.session.jwt:
            try:
                return await self.validate_game_jwt(client)
            except RaybetAuthError:
                pass
        if self.session.merchant_token:
            try:
                await self.refresh_jwt_via_merchant_token(client)
                return await self.validate_game_jwt(client)
            except RaybetAuthError:
                pass
        await self.check_login_captcha_gate(client)
        raise RaybetAuthError("Both game JWT and merchant userToken expired; fresh browser login required.")


async def check_session_health(
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    mgr = RaybetAuthManager(data_dir=data_dir, proxy_url=proxy_url)
    if not mgr.session.has_credentials:
        return {
            "username": mgr.session.username or "",
            "balance_k": mgr.session.cached_balance_k,
            "currency": "VND_K",
            "session_valid": False,
            "token_expires_in_sec": 0,
            "user_token_expired": True,
            "captcha_required": False,
            "credential_source": mgr.session.source,
            "last_synced_at": _iso_now(),
            "message": "Chưa cấu hình phiên Raybet (localStorage.json hoặc biến môi trường RAYBET_*).",
        }
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(proxy=proxy_url or None, timeout=15.0, headers=_HTTP_HEADERS)
    try:
        profile = await mgr.ensure_authenticated(client)
        ttl = _resolve_validated_token_ttl_sec(mgr.session)
        return {
            "username": profile.username,
            "balance_k": profile.balance_k,
            "currency": "VND_K",
            "session_valid": True,
            "token_expires_in_sec": ttl,
            "user_token_expired": False,
            "captcha_required": False,
            "credential_source": mgr.session.source,
            "last_synced_at": _iso_now(),
            "message": f"Đã xác thực {profile.username} ({profile.balance_k:.2f} K) trên rbvn6.com",
        }
    except (CaptchaRequiredError, RaybetAuthError) as exc:
        is_captcha = isinstance(exc, CaptchaRequiredError)
        return {
            "username": mgr.session.username or "",
            "balance_k": mgr.session.cached_balance_k,
            "currency": "VND_K",
            "session_valid": False,
            "token_expires_in_sec": 0,
            "user_token_expired": True,
            "captcha_required": is_captcha,
            "credential_source": mgr.session.source,
            "last_synced_at": _iso_now(),
            "message": f"Phiên Raybet hết hạn{' (dính CAPTCHA khi đăng nhập lại)' if is_captcha else ''}: {exc}",
        }
    finally:
        if owns_client:
            await client.aclose()


async def update_raybet_credentials(
    local_storage_json: str | None = None,
    user_token: str | None = None,
    jwt: str | None = None,
    device_id: str | None = None,
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    if not any(x and str(x).strip() for x in (local_storage_json, user_token, jwt)):
        raise RaybetAuthError("Vui lòng dán nội dung localStorage.json hoặc userToken / JWT hợp lệ.")

    candidate = load_session_from_disk(data_dir=data_dir)
    if local_storage_json and local_storage_json.strip():
        try:
            parsed = json.loads(local_storage_json.strip())
            if isinstance(parsed, str):
                parsed = json.loads(parsed)
        except Exception as exc:
            raise RaybetAuthError(f"JSON localStorage không hợp lệ: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RaybetAuthError("localStorage.json phải là một JSON object.")
        candidate.jwt = ""
        candidate.merchant_token = ""
        apply_localstorage_dict(candidate, parsed)

    if user_token and user_token.strip():
        if not (jwt and jwt.strip()) and not (local_storage_json and local_storage_json.strip()):
            candidate.jwt = ""
        apply_user_token_value(candidate, user_token)
    if jwt and jwt.strip():
        candidate.jwt = jwt.strip()
    if device_id and device_id.strip():
        candidate.device_id = device_id.strip()
    if not candidate.device_id:
        candidate.device_id = secrets.token_hex(16)
    if not candidate.jwt and not candidate.merchant_token:
        raise RaybetAuthError("Không tìm thấy userToken hoặc JWT trong dữ liệu đã nhập.")

    mgr = RaybetAuthManager(data_dir=data_dir, proxy_url=proxy_url, session=candidate)
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(proxy=proxy_url or None, timeout=15.0, headers=_HTTP_HEADERS)
    try:
        profile = await mgr.ensure_authenticated(client)
    finally:
        if owns_client:
            await client.aclose()

    persist_session_to_disk(mgr.session, profile, data_dir=data_dir)
    return {
        "ok": True,
        "username": profile.username,
        "balance_k": profile.balance_k,
        "currency": "VND_K",
        "session_valid": True,
        "token_expires_in_sec": _resolve_validated_token_ttl_sec(mgr.session),
        "user_token_expired": False,
        "captcha_required": False,
        "credential_source": "disk:localStorage.json",
        "last_synced_at": _iso_now(),
        "message": f"Đã cập nhật và lưu phiên Raybet cho {profile.username} ({profile.balance_k:.2f} K).",
    }
