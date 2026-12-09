from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

from backend.config import get_config_store
from backend.proxy_pool import get_proxy_pool, is_proxy_error

_UNSET = object()


DEFAULT_CACHE_PATH = Path(__file__).resolve().parents[3] / "data" / "cache" / "lol_stats_cache.db"


class DiskCache:
    """Lightweight SQLite WAL key-value cache with per-entry TTL."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_CACHE_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS http_cache (
                    cache_key TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    fetched_at REAL NOT NULL,
                    ttl_sec INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_http_cache_ns ON http_cache(namespace)"
            )

    @staticmethod
    def make_key(namespace: str, raw: str) -> str:
        digest = hashlib.sha256(f"{namespace}:{raw}".encode("utf-8")).hexdigest()
        return f"{namespace}:{digest}"

    def get(self, namespace: str, raw: str, allow_stale: bool = False) -> Any | None:
        key = self.make_key(namespace, raw)
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload, fetched_at, ttl_sec FROM http_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        payload_str, fetched_at, ttl_sec = row
        if not allow_stale and ttl_sec > 0 and (now - fetched_at) > ttl_sec:
            return None
        try:
            return json.loads(payload_str)
        except json.JSONDecodeError:
            return None

    def set(self, namespace: str, raw: str, value: Any, ttl_sec: int = 3600) -> None:
        key = self.make_key(namespace, raw)
        payload_str = json.dumps(value, ensure_ascii=False)
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO http_cache (cache_key, namespace, payload, fetched_at, ttl_sec)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload = excluded.payload,
                    fetched_at = excluded.fetched_at,
                    ttl_sec = excluded.ttl_sec
                """,
                (key, namespace, payload_str, now, ttl_sec),
            )

    def has_valid_entry(self, namespace: str) -> bool:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM http_cache
                WHERE namespace = ? AND (ttl_sec <= 0 OR (? - fetched_at) <= ttl_sec)
                LIMIT 1
                """,
                (namespace, now),
            ).fetchone()
        return row is not None


class RateLimitedHttpClient:
    """Async HTTP client with per-host spacing, exponential backoff, and proxy_url support."""

    def __init__(
        self,
        cache: DiskCache | None = None,
        proxy_url: str | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.cache = cache or DiskCache()
        self.proxy_url = proxy_url or None
        self.timeout = timeout
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_request_ts: dict[str, float] = {}

    def _get_lock(self, host: str) -> asyncio.Lock:
        if host not in self._locks:
            self._locks[host] = asyncio.Lock()
        return self._locks[host]

    def _resolve_proxy_candidates(self) -> list[str | None]:
        store = get_config_store()
        pool = get_proxy_pool()
        if self.proxy_url:
            ordered = pool.get_ordered_proxies()
            if not ordered and store.settings.proxy_enabled:
                ordered = store.effective_proxies()
            if self.proxy_url in ordered:
                return list(ordered)
            return [self.proxy_url, *(p for p in ordered if p != self.proxy_url)]
        if store.settings.proxy_enabled:
            ordered = store.effective_proxies()
            if ordered:
                return list(ordered)
        return [None]

    def build_client(self, proxy_url: Any = _UNSET) -> httpx.AsyncClient:
        effective = self.proxy_url if proxy_url is _UNSET else (proxy_url or None)
        kwargs: dict[str, Any] = {
            "timeout": self.timeout,
            "follow_redirects": True,
            "headers": {"User-Agent": "RaybetLoLIntel/1.0 (esports-analytics)"},
        }
        if effective:
            kwargs["proxy"] = effective
        return httpx.AsyncClient(**kwargs)

    async def get_text(
        self,
        url: str,
        *,
        host_key: str,
        min_interval_sec: float = 1.0,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        cache_namespace: str | None = None,
        cache_key_raw: str | None = None,
        ttl_sec: int = 3600,
        max_retries: int = 3,
        force_refresh: bool = False,
    ) -> str:
        cache_raw = cache_key_raw or (f"{url}?{json.dumps(params or {}, sort_keys=True)}")
        if cache_namespace and not force_refresh:
            cached = self.cache.get(cache_namespace, cache_raw)
            if isinstance(cached, str):
                return cached

        lock = self._get_lock(host_key)
        pool = get_proxy_pool()
        last_err: Exception | None = None

        async with lock:
            if cache_namespace and not force_refresh:
                cached = self.cache.get(cache_namespace, cache_raw)
                if isinstance(cached, str):
                    return cached

            for attempt in range(max_retries):
                elapsed = time.monotonic() - self._last_request_ts.get(host_key, 0.0)
                if elapsed < min_interval_sec:
                    await asyncio.sleep(min_interval_sec - elapsed)

                proxies = self._resolve_proxy_candidates()
                should_backoff = False
                for p_idx, current_proxy in enumerate(proxies):
                    try:
                        async with self.build_client(current_proxy) as client:
                            self._last_request_ts[host_key] = time.monotonic()
                            resp = await client.get(url, headers=headers, params=params)
                        if resp.status_code == 407:
                            raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
                        if current_proxy:
                            pool.report_success(current_proxy)
                            self.proxy_url = current_proxy
                        if resp.status_code in (429, 502, 503, 504):
                            wait = min(30.0, (2.0 ** attempt) * max(1.5, min_interval_sec))
                            await asyncio.sleep(wait)
                            break
                        resp.raise_for_status()
                        text = resp.text
                        if cache_namespace:
                            self.cache.set(cache_namespace, cache_raw, text, ttl_sec=ttl_sec)
                        return text
                    except Exception as exc:
                        last_err = exc
                        if current_proxy and is_proxy_error(exc):
                            pool.report_failure(current_proxy, str(exc))
                            if p_idx + 1 < len(proxies):
                                continue
                        if isinstance(exc, httpx.HTTPError) or is_proxy_error(exc):
                            should_backoff = True
                            break
                        raise

                if should_backoff and attempt < max_retries - 1:
                    await asyncio.sleep((2.0 ** attempt) * 1.5)

        if cache_namespace:
            stale = self.cache.get(cache_namespace, cache_raw, allow_stale=True)
            if isinstance(stale, str):
                return stale
        safe_err = re.sub(r"(://[^:/@\s]*:)([^\s@]+)(@)", r"\1****\3", str(last_err or ""))
        raise RuntimeError(f"HTTP fetch failed for {url}: {safe_err}")

    async def get_json(
        self,
        url: str,
        *,
        host_key: str,
        min_interval_sec: float = 1.0,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        cache_namespace: str | None = None,
        cache_key_raw: str | None = None,
        ttl_sec: int = 3600,
        max_retries: int = 3,
        force_refresh: bool = False,
    ) -> Any:
        text = await self.get_text(
            url,
            host_key=host_key,
            min_interval_sec=min_interval_sec,
            headers=headers,
            params=params,
            cache_namespace=cache_namespace,
            cache_key_raw=cache_key_raw,
            ttl_sec=ttl_sec,
            max_retries=max_retries,
            force_refresh=force_refresh,
        )
        return json.loads(text)
