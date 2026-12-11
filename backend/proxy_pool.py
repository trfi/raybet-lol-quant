"""Multi-proxy normalization, credential masking, error detection, and failover pool."""
from __future__ import annotations

import math
import re
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

_MASK_URL_RE = re.compile(r"(://[^:/@\s]*:)(.+)(@[^@/\s]+(?:/[^\s]*)?)$")
_MASK_INLINE_RE = re.compile(r"(://[^:/@\s]*:)([^\s@]+)(@)")
_MASK_BOT_TOKEN_RE = re.compile(r"(/bot)([^/\s]+)(/)", re.IGNORECASE)
_MASK_BEARER_RE = re.compile(r"(Bearer\s+)([^\s,;]+)", re.IGNORECASE)
_SPLIT_PROXIES_RE = re.compile(r"[\r\n;]+")
_PROXY_EXC_TYPES = (
    httpx.ProxyError,
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.ReadTimeout,
    httpx.RemoteProtocolError,
    TimeoutError,
    OSError,
)


def _is_valid_port(token: str) -> bool:
    return token.isdigit() and 1 <= int(token) <= 65535


def normalize_proxy_entry(raw: str) -> str:
    s = (raw or "").strip()
    if not s or s.startswith("#"):
        return ""
    if "://" in s:
        return s

    parts = s.split(":", 3)
    if len(parts) == 4 and parts[0] and "@" not in parts[0] and " " not in parts[0] and _is_valid_port(parts[1]):
        host = parts[0].strip()
        port = int(parts[1])
        user = quote(parts[2], safe="")
        password = quote(parts[3], safe="")
        return f"http://{user}:{password}@{host}:{port}"

    if "@" in s:
        return f"http://{s}"

    if len(parts) == 2 and parts[0] and " " not in parts[0] and _is_valid_port(parts[1]):
        return f"http://{parts[0].strip()}:{int(parts[1])}"

    return s


def parse_proxy_list(raw: str | Sequence[str] | None) -> list[str]:
    if raw is None:
        return []
    chunks = _SPLIT_PROXIES_RE.split(raw) if isinstance(raw, str) else [
        piece for item in raw for piece in _SPLIT_PROXIES_RE.split(str(item or ""))
    ]
    out: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        norm = normalize_proxy_entry(chunk)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def mask_proxy_entry(raw: str) -> str:
    norm = normalize_proxy_entry(raw)
    if not norm:
        return ""
    return _MASK_URL_RE.sub(r"\1****\3", norm)


def _sanitize_error_reason(reason: str) -> str:
    cleaned = (reason or "").strip()
    cleaned = _MASK_INLINE_RE.sub(r"\1****\3", cleaned)
    cleaned = _MASK_BOT_TOKEN_RE.sub(r"\1****\3", cleaned)
    cleaned = _MASK_BEARER_RE.sub(r"\1****", cleaned)
    return cleaned[:200]


def is_proxy_error(exc: BaseException) -> bool:
    cur: BaseException | None = exc
    seen: set[int] = set()
    for _ in range(5):
        if cur is None or id(cur) in seen:
            break
        seen.add(id(cur))
        if isinstance(cur, _PROXY_EXC_TYPES):
            return True
        if isinstance(cur, httpx.HTTPStatusError):
            if cur.response is not None and cur.response.status_code == 407:
                return True
        if getattr(cur, "status_code", None) == 407:
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class _ProxyState:
    url: str
    failure_count: int = 0
    cooldown_until: float = 0.0
    last_error: str = ""
    last_error_at: str | None = None
    last_success_at: float | None = None
    last_test_ok: bool | None = None
    last_test_latency_ms: int | None = None
    last_test_exit_ip: str | None = None
    last_test_error: str = ""
    last_test_at: str | None = None


class ProxyPoolManager:
    """Thread-safe ordered proxy failover pool with per-proxy cooldown tracking."""

    def __init__(self, default_cooldown_sec: float = 300.0) -> None:
        self.default_cooldown_sec = float(default_cooldown_sec)
        self._proxies: list[str] = []
        self._states: dict[str, _ProxyState] = {}
        self.active_index: int = 0
        self._lock = threading.RLock()

    def sync_proxies(self, proxies: Sequence[str]) -> list[str]:
        normalized = parse_proxy_list(proxies)
        with self._lock:
            if normalized == self._proxies:
                if self._proxies and self.active_index >= len(self._proxies):
                    self.active_index = 0
                return list(self._proxies)

            prev_active = self._proxies[self.active_index] if (self._proxies and self.active_index < len(self._proxies)) else None
            new_states: dict[str, _ProxyState] = {}
            for proxy_url in normalized:
                new_states[proxy_url] = self._states.get(proxy_url) or _ProxyState(url=proxy_url)

            self._proxies = normalized
            self._states = new_states
            if not self._proxies:
                self.active_index = 0
            elif prev_active in self._proxies:
                self.active_index = self._proxies.index(prev_active)
            else:
                self.active_index = 0
            return list(self._proxies)

    def get_ordered_proxies(self) -> list[str]:
        with self._lock:
            if not self._proxies:
                return []
            idx = self.active_index % len(self._proxies)
            rotated = self._proxies[idx:] + self._proxies[:idx]
            now = time.monotonic()
            healthy = [p for p in rotated if self._states[p].cooldown_until <= now]
            cooled = [p for p in rotated if self._states[p].cooldown_until > now]
            return healthy + cooled

    def get_active_proxy(self) -> str | None:
        ordered = self.get_ordered_proxies()
        return ordered[0] if ordered else None

    def report_failure(
        self,
        proxy_url: str,
        reason: str = "",
        cooldown_sec: float | None = None,
    ) -> str | None:
        norm = normalize_proxy_entry(proxy_url)
        with self._lock:
            if not norm or norm not in self._states:
                return self.get_active_proxy()
            now = time.monotonic()
            st = self._states[norm]
            st.failure_count += 1
            cd = self.default_cooldown_sec if cooldown_sec is None else max(0.0, float(cooldown_sec))
            st.cooldown_until = now + cd
            st.last_error = _sanitize_error_reason(reason)
            st.last_error_at = _utc_now_iso()

            n = len(self._proxies)
            failed_idx = self._proxies.index(norm)
            for offset in range(1, n):
                cand_idx = (failed_idx + offset) % n
                cand_url = self._proxies[cand_idx]
                if self._states[cand_url].cooldown_until <= now:
                    self.active_index = cand_idx
                    return cand_url

            if n > 1:
                self.active_index = (failed_idx + 1) % n
            return None

    def report_success(self, proxy_url: str) -> None:
        norm = normalize_proxy_entry(proxy_url)
        with self._lock:
            st = self._states.get(norm)
            if st is None:
                return
            st.failure_count = 0
            st.cooldown_until = 0.0
            st.last_error = ""
            st.last_error_at = None
            st.last_success_at = time.time()
            if norm in self._proxies:
                self.active_index = self._proxies.index(norm)

    def get_proxy_by_index(self, index: int) -> str:
        with self._lock:
            if index < 0 or index >= len(self._proxies):
                raise IndexError(f"Proxy index {index} out of range")
            return self._proxies[index]

    def select_active_index(self, index: int) -> list[dict[str, Any]]:
        with self._lock:
            if index < 0 or index >= len(self._proxies):
                raise IndexError(f"Proxy index {index} out of range")
            proxy_url = self._proxies[index]
            st = self._states[proxy_url]
            st.failure_count = 0
            st.cooldown_until = 0.0
            st.last_error = ""
            st.last_error_at = None
            self.active_index = index
            return self.status_payload()

    def record_test_result(
        self,
        proxy_url: str,
        *,
        ok: bool,
        reason: str = "",
        cooldown_sec: float | None = None,
        latency_ms: int | None = None,
        exit_ip: str | None = None,
        tested_at: str | None = None,
    ) -> list[dict[str, Any]]:
        norm = normalize_proxy_entry(proxy_url)
        with self._lock:
            st = self._states.get(norm)
            if st is None:
                return self.status_payload()
            st.last_test_ok = bool(ok)
            st.last_test_latency_ms = int(latency_ms) if latency_ms is not None else None
            st.last_test_exit_ip = (str(exit_ip).strip() or None) if ok and exit_ip else None
            st.last_test_error = "" if ok else _sanitize_error_reason(reason)
            st.last_test_at = tested_at
            if ok:
                st.failure_count = 0
                st.cooldown_until = 0.0
                st.last_error = ""
                st.last_error_at = None
                st.last_success_at = time.time()
                return self.status_payload()

            now = time.monotonic()
            st.failure_count += 1
            cd = self.default_cooldown_sec if cooldown_sec is None else max(0.0, float(cooldown_sec))
            st.cooldown_until = now + cd
            st.last_error = _sanitize_error_reason(reason)
            st.last_error_at = tested_at or _utc_now_iso()

            failed_idx = self._proxies.index(norm)
            if failed_idx == (self.active_index % len(self._proxies)):
                n = len(self._proxies)
                for offset in range(1, n):
                    cand_idx = (failed_idx + offset) % n
                    cand_url = self._proxies[cand_idx]
                    if self._states[cand_url].cooldown_until <= now:
                        self.active_index = cand_idx
                        break
            return self.status_payload()

    def export_test_results(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            out: dict[str, dict[str, Any]] = {}
            for proxy_url in self._proxies:
                st = self._states.get(proxy_url)
                if st is None or st.last_test_ok is None:
                    continue
                masked = mask_proxy_entry(proxy_url)
                if not masked:
                    continue
                out[masked] = {
                    "ok": st.last_test_ok,
                    "latency_ms": st.last_test_latency_ms,
                    "exit_ip": st.last_test_exit_ip,
                    "error": st.last_test_error,
                    "tested_at": st.last_test_at,
                }
            return out

    def load_test_results(self, cached: dict[str, Any] | None) -> None:
        if not isinstance(cached, dict):
            return
        with self._lock:
            by_masked = {mask_proxy_entry(url): url for url in self._proxies}
            for masked, entry in cached.items():
                if not isinstance(entry, dict) or entry.get("ok") is None:
                    continue
                url = by_masked.get(str(masked))
                if not url or url not in self._states:
                    continue
                st = self._states[url]
                st.last_test_ok = bool(entry.get("ok"))
                raw_ms = entry.get("latency_ms")
                st.last_test_latency_ms = int(raw_ms) if isinstance(raw_ms, (int, float)) else None
                raw_ip = entry.get("exit_ip")
                st.last_test_exit_ip = str(raw_ip).strip() or None if (st.last_test_ok and raw_ip) else None
                st.last_test_error = "" if st.last_test_ok else _sanitize_error_reason(str(entry.get("error") or ""))
                raw_at = entry.get("tested_at")
                st.last_test_at = str(raw_at) if raw_at else None

    def reset(self) -> list[dict[str, Any]]:
        with self._lock:
            for st in self._states.values():
                st.failure_count = 0
                st.cooldown_until = 0.0
                st.last_error = ""
                st.last_error_at = None
            self.active_index = 0
            return self.status_payload()

    def status_payload(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self._proxies:
                return []
            now = time.monotonic()
            active_url = self.get_active_proxy()
            rows: list[dict[str, Any]] = []
            for i, proxy_url in enumerate(self._proxies):
                st = self._states[proxy_url]
                rem = max(0.0, st.cooldown_until - now)
                rows.append({
                    "index": i,
                    "proxy": mask_proxy_entry(proxy_url),
                    "is_active": proxy_url == active_url,
                    "healthy": rem <= 0.0,
                    "failure_count": st.failure_count,
                    "cooldown_remaining_sec": int(math.ceil(rem)) if rem > 0.0 else 0,
                    "last_error": st.last_error,
                    "last_error_at": st.last_error_at,
                    "last_test": (
                        {
                            "ok": st.last_test_ok,
                            "latency_ms": st.last_test_latency_ms,
                            "exit_ip": st.last_test_exit_ip,
                            "error": st.last_test_error,
                            "tested_at": st.last_test_at,
                        }
                        if st.last_test_ok is not None
                        else None
                    ),
                })
            return rows


_proxy_pool: ProxyPoolManager | None = None


def get_proxy_pool() -> ProxyPoolManager:
    global _proxy_pool
    if _proxy_pool is None:
        _proxy_pool = ProxyPoolManager()
    return _proxy_pool
