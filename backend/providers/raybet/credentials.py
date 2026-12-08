from __future__ import annotations

import base64
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.providers.raybet.models import RaybetAccountProfile

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[3] / "data"


@dataclass
class RaybetSessionState:
    device_id: str = ""
    merchant_token: str = ""
    jwt: str = ""
    socket_auth_token: str = ""
    username: str = ""
    user_id: int | None = None
    cached_balance_k: float = 0.0
    email: str = ""
    password: str = ""
    source: str = "unconfigured"

    @property
    def has_credentials(self) -> bool:
        return bool(self.jwt or self.merchant_token or (self.email and self.password))


def json_obj(val: Any) -> dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            if isinstance(parsed, str) and parsed.strip().startswith("{"):
                parsed = json.loads(parsed)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def decode_jwt_claims(token: str) -> dict[str, Any]:
    parts = (token or "").split(".")
    if len(parts) != 3:
        return {}
    payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload_b64.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def estimate_token_ttl_sec(session: RaybetSessionState, now_ts: float | None = None) -> int | None:
    now = now_ts if now_ts is not None else time.time()
    for tok in (session.jwt, session.socket_auth_token):
        claims = decode_jwt_claims(tok)
        exp = claims.get("exp")
        if isinstance(exp, (int, float)) and exp > 1_000_000_000:
            return max(0, int(exp - now))
    return None


def apply_localstorage_dict(state: RaybetSessionState, raw: dict[str, Any]) -> None:
    if raw.get("rb.deviceId"):
        state.device_id = str(raw["rb.deviceId"]).strip()
    if raw.get("socketCluster.authToken"):
        state.socket_auth_token = str(raw["socketCluster.authToken"]).strip()
    uinfo = json_obj(raw.get("userInfo"))
    if uinfo:
        state.username = str(uinfo.get("username") or uinfo.get("nickname") or state.username)
        if uinfo.get("id") is not None and str(uinfo["id"]).isdigit():
            state.user_id = int(uinfo["id"])
        if uinfo.get("balance") is not None:
            try:
                state.cached_balance_k = float(uinfo["balance"])
            except (TypeError, ValueError):
                pass
    raw_utok = raw.get("userToken")
    utok = json_obj(raw_utok)
    if utok:
        state.merchant_token = str(utok.get("token") or state.merchant_token).strip()
        state.jwt = str(utok.get("JWT") or state.jwt).strip()
        if not state.username and isinstance(utok.get("userInfo"), dict):
            state.username = str(utok["userInfo"].get("username") or "")
    elif isinstance(raw_utok, str) and raw_utok.strip():
        state.merchant_token = raw_utok.strip()
    if raw.get("token") and raw.get("JWT"):
        state.merchant_token = str(raw.get("token") or state.merchant_token).strip()
        state.jwt = str(raw.get("JWT") or state.jwt).strip()


def apply_user_token_value(state: RaybetSessionState, raw_user_token: str) -> None:
    cleaned = raw_user_token.strip()
    if not cleaned:
        return
    parsed = json_obj(cleaned)
    if parsed:
        if parsed.get("token"):
            state.merchant_token = str(parsed["token"]).strip()
        if parsed.get("JWT"):
            state.jwt = str(parsed["JWT"]).strip()
        if isinstance(parsed.get("userInfo"), dict) and parsed["userInfo"].get("username"):
            state.username = str(parsed["userInfo"]["username"]).strip()
    else:
        state.merchant_token = cleaned


def load_session_from_disk(
    data_dir: Path = DEFAULT_DATA_DIR,
    environ: dict[str, str] | None = None,
) -> RaybetSessionState:
    env = environ if environ is not None else dict(os.environ)
    state = RaybetSessionState()

    # 1. Baseline from Dokploy environment variables (fallback when localStorage.json is absent)
    env_ls = (env.get("RAYBET_LOCALSTORAGE_JSON") or "").strip()
    if env_ls:
        parsed_env = json_obj(env_ls)
        if parsed_env:
            apply_localstorage_dict(state, parsed_env)
            state.source = "env:RAYBET_LOCALSTORAGE_JSON"
    if env.get("RAYBET_USER_TOKEN"):
        apply_user_token_value(state, env["RAYBET_USER_TOKEN"])
        state.source = "env"
    if env.get("RAYBET_JWT"):
        state.jwt = env["RAYBET_JWT"].strip()
        state.source = "env"
    if env.get("RAYBET_DEVICE_ID"):
        state.device_id = env["RAYBET_DEVICE_ID"].strip()
    if env.get("RAYBET_SOCKET_AUTH_TOKEN"):
        state.socket_auth_token = env["RAYBET_SOCKET_AUTH_TOKEN"].strip()
    if env.get("RAYBET_EMAIL"):
        state.email = env["RAYBET_EMAIL"].strip()
    if env.get("RAYBET_PASSWORD"):
        state.password = env["RAYBET_PASSWORD"].strip()

    # 2. Authoritative override from persisted data/localStorage.json when present
    ls_path = data_dir / "localStorage.json"
    if ls_path.exists():
        raw_disk = json_obj(ls_path.read_text(encoding="utf-8", errors="ignore"))
        if raw_disk:
            apply_localstorage_dict(state, raw_disk)
            if state.jwt or state.merchant_token:
                state.source = "disk:localStorage.json"

    login_path = data_dir / "account-login.txt"
    if login_path.exists():
        for line in login_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                key, val = parts[0].rstrip(":=").lower(), parts[1].strip()
                if key == "email" and not state.email:
                    state.email = val
                elif key == "password" and not state.password:
                    state.password = val

    if not state.device_id and (state.jwt or state.merchant_token):
        state.device_id = secrets.token_hex(16)
    return state


def persist_session_to_disk(
    session: RaybetSessionState,
    profile: RaybetAccountProfile,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    ls_path = data_dir / "localStorage.json"
    existing = json_obj(ls_path.read_text(encoding="utf-8", errors="ignore")) if ls_path.exists() else {}
    prev_utok = json_obj(existing.get("userToken"))
    prev_inner_uinfo = prev_utok.get("userInfo") if isinstance(prev_utok.get("userInfo"), dict) else {}

    user_info_obj = {
        "id": profile.user_id,
        "nickname": profile.nickname or profile.username,
        "username": profile.username,
        "currency": profile.currency or "VND(K)",
        "balance": f"{profile.balance_k:.2f}",
        "status": profile.status,
        "max_stake": f"{profile.max_stake_pct:.2f}",
        "max_bonus": f"{profile.max_bonus_k:.2f}",
    }
    inner_uinfo = {
        **prev_inner_uinfo,
        "username": profile.username,
        "token": session.merchant_token,
    }
    user_token_obj = {
        "token": session.merchant_token,
        "userInfo": inner_uinfo,
        "JWT": session.jwt,
    }
    payload = {
        "rb.deviceId": session.device_id or secrets.token_hex(16),
        "socketCluster.authToken": session.socket_auth_token,
        "userInfo": json.dumps(user_info_obj, ensure_ascii=False, separators=(",", ":")),
        "userToken": json.dumps(user_token_obj, ensure_ascii=False, separators=(",", ":")),
    }
    tmp_path = data_dir / f".localStorage.{os.getpid()}.tmp"
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, ls_path)
    return ls_path
