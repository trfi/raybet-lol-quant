from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.config import get_config_store
from backend.providers.raybet.auth import DEFAULT_DATA_DIR, RaybetAuthManager
from backend.providers.raybet.market_normalizer import normalize_match_detail
from backend.providers.raybet.models import (
    DEFAULT_VND_K_EXRATE,
    GAME_API_MIRRORS,
    LOL_GAME_ID,
    RaybetAccountProfile,
    RaybetBlockedError,
    RaybetError,
    RaybetMatchDetail,
    RaybetMatchListType,
    RaybetMatchStatus,
)
from backend.proxy_pool import get_proxy_pool, is_proxy_error

_VN_TZ = timezone(timedelta(hours=7))
_LAST_I18N_VI: dict[str, str] = {}


def get_cached_i18n_vi() -> dict[str, str]:
    return dict(_LAST_I18N_VI)
_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.rbvn6.com",
    "Referer": "https://www.rbvn6.com/",
}


class RaybetClient:
    def __init__(
        self,
        proxy_url: str | None = None,
        data_dir: Path = DEFAULT_DATA_DIR,
        timeout: float = 20.0,
        lang: str = "vi_VN",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.proxy_url = proxy_url or None
        self.data_dir = data_dir
        self.timeout = timeout
        self.lang = lang
        self.auth = RaybetAuthManager(data_dir=data_dir, proxy_url=self.proxy_url)
        self._external_client = http_client is not None
        self._client = http_client
        self._proxy_clients: dict[str | None, httpx.AsyncClient] = {}
        self._mirror_idx = 0
        self._i18n_cache: dict[str, str] | None = None
        self._vnd_exrate: float | None = None

    async def __aenter__(self) -> RaybetClient:
        if not self._external_client:
            self._client_for_proxy(self._resolve_proxy_candidates()[0])
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if not self._external_client:
            closed_ids: set[int] = set()
            for client in list(self._proxy_clients.values()):
                if id(client) not in closed_ids:
                    closed_ids.add(id(client))
                    await client.aclose()
            self._proxy_clients.clear()
            if self._client is not None and id(self._client) not in closed_ids:
                await self._client.aclose()
            self._client = None

    def _resolve_proxy_candidates(self) -> list[str | None]:
        if self._external_client:
            return [None]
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

    def _client_for_proxy(self, proxy: str | None) -> httpx.AsyncClient:
        if self._external_client and self._client is not None:
            return self._client
        existing = self._proxy_clients.get(proxy)
        if existing is not None:
            self._client = existing
            return existing
        client = httpx.AsyncClient(
            proxy=proxy,
            timeout=self.timeout,
            headers=_DEFAULT_HEADERS,
        )
        self._proxy_clients[proxy] = client
        self._client = client
        return client

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._external_client and self._client is not None:
            return self._client
        target_proxy = self._resolve_proxy_candidates()[0]
        return self._client_for_proxy(target_proxy)

    async def _get_game_api(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        authenticated: bool = False,
    ) -> dict[str, Any]:
        pool = get_proxy_pool()
        proxies = self._resolve_proxy_candidates()
        last_err: Exception | None = None

        for p_idx, current_proxy in enumerate(proxies):
            client = self._client_for_proxy(current_proxy)
            if authenticated:
                try:
                    await self.auth.ensure_authenticated(client)
                    headers = self.auth.auth_headers(self.lang)
                except Exception as exc:
                    last_err = exc
                    if current_proxy and is_proxy_error(exc):
                        pool.report_failure(current_proxy, str(exc))
                        if p_idx + 1 < len(proxies):
                            continue
                    raise
            else:
                headers = {"lang": self.lang}

            proxy_failed_all_mirrors = False
            saw_proxy_error = False
            for offset in range(len(GAME_API_MIRRORS)):
                idx = (self._mirror_idx + offset) % len(GAME_API_MIRRORS)
                base = GAME_API_MIRRORS[idx]
                try:
                    resp = await client.get(f"{base}{path}", params=params, headers=headers)
                    if resp.status_code == 407:
                        raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
                    if current_proxy:
                        pool.report_success(current_proxy)
                        self.proxy_url = current_proxy
                        self.auth.proxy_url = current_proxy
                    if resp.status_code == 403 or "cf-chl-bypass" in resp.text or "challenge-platform" in resp.text:
                        raise RaybetBlockedError(f"HTTP 403 / Cloudflare block on {base}{path}")
                    resp.raise_for_status()
                    body = resp.json()
                    if isinstance(body, dict) and body.get("code") == 200:
                        self._mirror_idx = idx
                        return body
                    raise RaybetError(f"Raybet API error on {path}: code={body.get('code')} desc={body.get('desc')}")
                except RaybetBlockedError:
                    raise
                except httpx.ProxyError as exc:
                    last_err = exc
                    saw_proxy_error = True
                    proxy_failed_all_mirrors = True
                    break
                except Exception as exc:
                    last_err = exc
                    if current_proxy and is_proxy_error(exc):
                        saw_proxy_error = True

            if current_proxy and (proxy_failed_all_mirrors or saw_proxy_error):
                pool.report_failure(current_proxy, str(last_err or "proxy_error"))
                if p_idx + 1 < len(proxies):
                    continue
            break

        safe_err = re.sub(r"(://[^:/@\s]*:)([^\s@]+)(@)", r"\1****\3", str(last_err or ""))
        raise RaybetError(f"All Raybet mirrors failed for {path}: {safe_err}")

    async def get_games(self) -> list[dict[str, Any]]:
        body = await self._get_game_api("/game")
        res = body.get("result")
        return list(res) if isinstance(res, list) else []

    async def get_currencies(self) -> dict[str, dict[str, Any]]:
        body = await self._get_game_api("/currency")
        res = body.get("result")
        return dict(res) if isinstance(res, dict) else {}

    async def get_vnd_exrate(self) -> float:
        if self._vnd_exrate is not None:
            return self._vnd_exrate
        try:
            currencies = await self.get_currencies()
            vnd = currencies.get("VND(K)") or {}
            self._vnd_exrate = float(vnd.get("exrate") or DEFAULT_VND_K_EXRATE)
        except Exception:
            self._vnd_exrate = DEFAULT_VND_K_EXRATE
        return self._vnd_exrate

    async def get_i18n(self, lang: str | None = None) -> dict[str, str]:
        if self._i18n_cache is not None and (lang is None or lang == self.lang):
            return self._i18n_cache
        target_lang = lang or self.lang
        try:
            body = await self._get_game_api("/i18n", params={"lang": target_lang})
            res = body.get("result")
            mapping = {str(k).strip(): str(v) for k, v in res.items() if str(k).strip()} if isinstance(res, dict) else {}
        except Exception:
            mapping = {}
        if target_lang == self.lang:
            self._i18n_cache = mapping
        if mapping and str(target_lang).lower().startswith("vi"):
            _LAST_I18N_VI.clear()
            _LAST_I18N_VI.update(mapping)
        return mapping

    async def get_matches(
        self,
        match_type: RaybetMatchListType = RaybetMatchListType.TODAY,
        date_str: str | None = None,
        page: int = 1,
        tz_minutes: int = 420,
        game_id: int | None = LOL_GAME_ID,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"match_type": int(match_type)}
        if match_type in (RaybetMatchListType.TODAY, RaybetMatchListType.FINISHED):
            params["date"] = date_str or datetime.now(_VN_TZ).strftime("%Y-%m-%d")
            params["tz"] = tz_minutes
        elif match_type in (RaybetMatchListType.LIVE, RaybetMatchListType.UPCOMING, RaybetMatchListType.PENDING_LIVE):
            params["page"] = page
        body = await self._get_game_api("/match", params=params)
        items = body.get("result") if isinstance(body.get("result"), list) else []
        if game_id is not None:
            items = [m for m in items if int(m.get("game_id") or 0) == game_id]
        return items

    async def get_raw_match_odds(self, match_id: str | int) -> dict[str, Any]:
        body = await self._get_game_api("/odds", params={"match_id": str(match_id)})
        res = body.get("result")
        if not isinstance(res, dict):
            raise RaybetError(f"Match {match_id} returned empty /odds result.")
        return res

    async def get_match_detail(
        self,
        match_id: str | int,
        include_props: bool = True,
        include_settled: bool = False,
    ) -> RaybetMatchDetail:
        raw_odds, i18n, exrate = await asyncio.gather(
            self.get_raw_match_odds(match_id),
            self.get_i18n(),
            self.get_vnd_exrate(),
        )
        return normalize_match_detail(
            raw_odds, i18n_vi=i18n, exrate=exrate, include_props=include_props, include_settled=include_settled
        )

    async def get_outright_lol_matches(self) -> list[RaybetMatchDetail]:
        try:
            raw_list = await self.get_matches(RaybetMatchListType.OUTRIGHT, game_id=LOL_GAME_ID)
        except Exception:
            return []

        candidates: list[dict[str, Any]] = []
        seen: set[int] = set()
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            mid = int(item.get("id") or 0)
            st = int(item.get("status") if item.get("status") is not None else 0)
            if mid and mid not in seen and st == int(RaybetMatchStatus.PRE_MATCH):
                seen.add(mid)
                candidates.append(item)

        if not candidates:
            return []

        i18n, exrate = await asyncio.gather(self.get_i18n(), self.get_vnd_exrate())
        sem = asyncio.Semaphore(4)

        async def _fetch_one(summary_item: dict[str, Any]) -> RaybetMatchDetail | None:
            mid = int(summary_item.get("id") or 0)
            async with sem:
                try:
                    raw_odds = await self.get_raw_match_odds(mid)
                    merged = {**summary_item, **raw_odds, "match_type": int(RaybetMatchListType.OUTRIGHT)}
                    return normalize_match_detail(
                        merged, i18n_vi=i18n, exrate=exrate, include_props=True, include_settled=False
                    )
                except Exception:
                    if summary_item.get("odds"):
                        try:
                            fallback = {**summary_item, "match_type": int(RaybetMatchListType.OUTRIGHT)}
                            return normalize_match_detail(
                                fallback, i18n_vi=i18n, exrate=exrate, include_props=True, include_settled=False
                            )
                        except Exception:
                            return None
                    return None

        details = await asyncio.gather(*(_fetch_one(item) for item in candidates))
        valid = [
            d for d in details
            if d is not None and d.raw_status == int(RaybetMatchStatus.PRE_MATCH) and d.markets
        ]
        valid.sort(key=lambda x: x.start_time.timestamp() if x.start_time else float("inf"))
        return valid

    async def _collect_prematch_lol_raw_items(self) -> list[dict[str, Any]]:
        today_str = datetime.now(_VN_TZ).strftime("%Y-%m-%d")
        today_list, pending_live, upcoming_p1 = await asyncio.gather(
            self.get_matches(RaybetMatchListType.TODAY, date_str=today_str, game_id=LOL_GAME_ID),
            self.get_matches(RaybetMatchListType.PENDING_LIVE, page=1, game_id=LOL_GAME_ID),
            self.get_matches(RaybetMatchListType.UPCOMING, page=1, game_id=None),
        )
        upcoming_lol = [m for m in upcoming_p1 if int(m.get("game_id") or 0) == LOL_GAME_ID]
        page = 2
        prev_batch = upcoming_p1
        while len(prev_batch) >= 30 and page <= 10:
            prev_batch = await self.get_matches(RaybetMatchListType.UPCOMING, page=page, game_id=None)
            upcoming_lol.extend(m for m in prev_batch if int(m.get("game_id") or 0) == LOL_GAME_ID)
            page += 1

        items: list[dict[str, Any]] = []
        seen: set[int] = set()
        for m in [*today_list, *pending_live, *upcoming_lol]:
            if not isinstance(m, dict):
                continue
            mid = int(m.get("id") or 0)
            st = int(m.get("status") or 0)
            teams = m.get("team") or []
            if mid and mid not in seen and st == int(RaybetMatchStatus.PRE_MATCH) and len(teams) == 2:
                seen.add(mid)
                items.append(m)
        return items

    async def get_prematch_lol_match_summaries(self) -> list[RaybetMatchDetail]:
        """Lightweight discovery using only public /v2/match lists (no /v2/odds per-match calls)."""
        raw_items = await self._collect_prematch_lol_raw_items()
        details: list[RaybetMatchDetail] = []
        for raw in raw_items:
            try:
                detail = normalize_match_detail(
                    raw,
                    i18n_vi=_LAST_I18N_VI,
                    exrate=DEFAULT_VND_K_EXRATE,
                    include_props=False,
                    include_settled=False,
                )
            except Exception:
                continue
            if detail.match_id and detail.raw_status == int(RaybetMatchStatus.PRE_MATCH) and detail.bo_type != 0:
                details.append(detail)
        details.sort(key=lambda x: (x.start_time.timestamp() if x.start_time else float("inf"), x.match_id))
        return details

    async def get_prematch_lol_matches(
        self,
        include_props: bool = True,
        include_outrights: bool = True,
    ) -> list[RaybetMatchDetail]:
        raw_items = await self._collect_prematch_lol_raw_items()
        dedup_ids = [int(m.get("id") or 0) for m in raw_items if int(m.get("id") or 0)]

        await asyncio.gather(self.get_i18n(), self.get_vnd_exrate())
        sem = asyncio.Semaphore(6)

        async def _fetch_one(mid: int) -> RaybetMatchDetail | None:
            async with sem:
                try:
                    return await self.get_match_detail(mid, include_props=include_props)
                except Exception:
                    return None

        details = await asyncio.gather(*(_fetch_one(mid) for mid in dedup_ids))
        valid = [d for d in details if d is not None and d.raw_status == int(RaybetMatchStatus.PRE_MATCH)]
        valid.sort(key=lambda x: x.start_time.timestamp() if x.start_time else float("inf"))

        if include_outrights:
            outrights = await self.get_outright_lol_matches()
            existing_ids = {m.match_id for m in valid}
            valid.extend(o for o in outrights if o.match_id and o.match_id not in existing_ids)
        return valid

    list_prematch_lol_matches = get_prematch_lol_matches
    get_lol_matches = get_prematch_lol_matches

    async def get_finished_lol_matches(self, days: int = 2, include_odds: bool = False) -> list[RaybetMatchDetail]:
        now_vn = datetime.now(_VN_TZ)
        dates = [(now_vn - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(max(1, days))]
        batches = await asyncio.gather(
            *(self.get_matches(RaybetMatchListType.FINISHED, date_str=d, game_id=LOL_GAME_ID) for d in dates)
        )
        i18n, exrate = await asyncio.gather(self.get_i18n(), self.get_vnd_exrate())
        results: list[RaybetMatchDetail] = []
        seen: set[int] = set()
        for batch in batches:
            for item in batch:
                mid = int(item.get("id") or 0)
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                if include_odds:
                    results.append(await self.get_match_detail(mid, include_props=True, include_settled=True))
                else:
                    results.append(normalize_match_detail(item, i18n_vi=i18n, exrate=exrate, include_settled=True))
        return results

    async def get_account_profile(self) -> RaybetAccountProfile:
        pool = get_proxy_pool()
        proxies = self._resolve_proxy_candidates()
        last_err: Exception | None = None
        for p_idx, current_proxy in enumerate(proxies):
            client = self._client_for_proxy(current_proxy)
            try:
                profile = await self.auth.ensure_authenticated(client)
                if current_proxy:
                    pool.report_success(current_proxy)
                    self.proxy_url = current_proxy
                    self.auth.proxy_url = current_proxy
                return profile
            except Exception as exc:
                last_err = exc
                if current_proxy and is_proxy_error(exc):
                    pool.report_failure(current_proxy, str(exc))
                    if p_idx + 1 < len(proxies):
                        continue
                raise
        if last_err is not None:
            raise last_err
        raise RaybetError("Unable to authenticate Raybet account profile.")

    async def get_bet_history(self, status: int = 0, page: int = 1) -> list[dict[str, Any]]:
        body = await self._get_game_api("/order", params={"status": status, "page": page}, authenticated=True)
        res = body.get("result")
        return list(res) if isinstance(res, list) else []

    async def get_order_detail(self, order_id: str | int) -> dict[str, Any]:
        body = await self._get_game_api("/detail", params={"id": str(order_id)}, authenticated=True)
        res = body.get("result")
        return dict(res) if isinstance(res, dict) else {}


async def fetch_prematch_lol_matches(
    include_props: bool = True,
    include_outrights: bool = True,
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> list[RaybetMatchDetail]:
    async with RaybetClient(proxy_url=proxy_url, data_dir=data_dir) as client:
        return await client.get_prematch_lol_matches(
            include_props=include_props,
            include_outrights=include_outrights,
        )


async def fetch_prematch_lol_match_summaries(
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> list[RaybetMatchDetail]:
    async with RaybetClient(proxy_url=proxy_url, data_dir=data_dir) as client:
        return await client.get_prematch_lol_match_summaries()


async def fetch_outright_lol_matches(
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> list[RaybetMatchDetail]:
    async with RaybetClient(proxy_url=proxy_url, data_dir=data_dir) as client:
        return await client.get_outright_lol_matches()
