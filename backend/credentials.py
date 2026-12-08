"""Safe credential loaders supporting local data/ files and Dokploy environment fallbacks."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"


@dataclass(frozen=True)
class RaybetCredentials:
    device_id: str = ""
    socket_auth_token: str = ""
    user_token: str = ""
    jwt: str = ""
    username: str = ""
    user_id: int | None = None
    currency: str = "VND_K"
    cached_balance_k: float = 0.0
    email: str = ""
    password: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.user_token or self.jwt or (self.email and self.password))


@dataclass(frozen=True)
class LlmCredentials:
    base_url: str = ""
    api_key: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key)


@dataclass(frozen=True)
class JevCredentials:
    api_key: str = ""
    base_url: str = "https://api.typesafe.ai"
    model: str = "jev-latest"

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)


def _parse_kv_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        for sep in ("=", ":"):
            if sep in s and " " not in s.split(sep, 1)[0]:
                k, v = s.split(sep, 1)
                out[k.strip()] = v.strip()
                break
        else:
            parts = s.split(None, 1)
            if len(parts) == 2:
                out[parts[0].strip()] = parts[1].strip()
    return out


def _loads_if_str(val: Any) -> dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _extract_from_localstorage_dict(raw: dict[str, Any]) -> tuple[str, str, str, str, str, int | None, float]:
    device_id = str(raw.get("rb.deviceId") or "")
    socket_token = str(raw.get("socketCluster.authToken") or "")
    user_token = jwt = username = ""
    user_id: int | None = None
    balance_k = 0.0
    uinfo = _loads_if_str(raw.get("userInfo"))
    if uinfo:
        username = str(uinfo.get("username") or uinfo.get("nickname") or "")
        user_id = int(uinfo["id"]) if uinfo.get("id") is not None else None
        try:
            balance_k = float(uinfo.get("balance") or 0.0)
        except (TypeError, ValueError):
            balance_k = 0.0
    tok = _loads_if_str(raw.get("userToken"))
    if tok:
        user_token = str(tok.get("token") or "")
        jwt = str(tok.get("JWT") or "")
        if not username and isinstance(tok.get("userInfo"), dict):
            username = str(tok["userInfo"].get("username") or "")
    return device_id, socket_token, user_token, jwt, username, user_id, balance_k


def load_raybet_credentials(data_dir: Path = DATA_DIR) -> RaybetCredentials:
    ls_path = data_dir / "localStorage.json"
    device_id = socket_token = user_token = jwt = username = ""
    user_id: int | None = None
    balance_k = 0.0

    # Priority 1: latest persisted data/localStorage.json (updated at runtime via UI)
    if ls_path.exists():
        try:
            raw = json.loads(ls_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                device_id, socket_token, user_token, jwt, username, user_id, balance_k = _extract_from_localstorage_dict(raw)
        except Exception:
            pass
    else:
        # Priority 2: Dokploy RAYBET_LOCALSTORAGE_JSON env var
        env_ls = os.getenv("RAYBET_LOCALSTORAGE_JSON", "").strip()
        if env_ls:
            raw = _loads_if_str(env_ls)
            if raw:
                device_id, socket_token, user_token, jwt, username, user_id, balance_k = _extract_from_localstorage_dict(raw)

    # Priority 3: individual Dokploy env var fallbacks
    device_id = device_id or os.getenv("RAYBET_DEVICE_ID", "").strip()
    user_token = user_token or os.getenv("RAYBET_USER_TOKEN", "").strip()
    jwt = jwt or os.getenv("RAYBET_JWT", "").strip()

    login_kv = _parse_kv_file(data_dir / "account-login.txt")
    return RaybetCredentials(
        device_id=device_id, socket_auth_token=socket_token, user_token=user_token,
        jwt=jwt, username=username, user_id=user_id, cached_balance_k=balance_k,
        email=login_kv.get("email", ""), password=login_kv.get("password", ""),
    )


def load_llm_credentials(data_dir: Path = DATA_DIR) -> LlmCredentials:
    kv = _parse_kv_file(data_dir / "llm-api.txt")
    base_url = kv.get("baseUrl", kv.get("base_url", "")) or os.getenv("LLM_BASE_URL", "").strip()
    api_key = kv.get("apiKey", kv.get("api_key", "")) or os.getenv("LLM_API_KEY", "").strip()
    return LlmCredentials(base_url=base_url, api_key=api_key)


def load_jev_credentials(data_dir: Path = DATA_DIR, settings: Any | None = None) -> JevCredentials:
    path = data_dir / "typesafe-api-key.txt"
    api_key = ""
    if path.exists():
        text = path.read_text(encoding="utf-8", errors="ignore").strip()
        if text:
            first = text.splitlines()[0].strip()
            parts = first.split(None, 1)
            api_key = parts[1].strip() if len(parts) == 2 and parts[0].lower() in {"key", "apikey", "api_key"} else first
    api_key = api_key or os.getenv("TYPESAFE_API_KEY", "").strip()
    base_url = getattr(settings, "jev_base_url", None) or os.getenv("JEV_BASE_URL", "https://api.typesafe.ai")
    model = getattr(settings, "jev_model", None) or os.getenv("JEV_MODEL", "jev-latest")
    return JevCredentials(api_key=api_key, base_url=base_url, model=model)
