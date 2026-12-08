from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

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

_VN_TZ = timezone(timedelta(hours=7))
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
        self._mirror_idx = 0
        self._i18n_cache: dict[str, str] | None = None
        self._vnd_exrate: float | None = None

    async def __aenter__(self) -> RaybetClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                proxy=self.proxy_url,
                timeout=self.timeout,
                headers=_DEFAULT_HEADERS,
            )
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._client is not None and not self._external_client:
            await self._client.aclose()
            self._client = None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                proxy=self.proxy_url,
                timeout=self.timeout,
                headers=_DEFAULT_HEADERS,
            )
        return self._client

    async def _get_game_api(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        authenticated: bool = False,
    ) -> dict[str, Any]:
        client = self._ensure_client()
        if authenticated:
            await self.auth.ensure_authenticated(client)
            headers = self.auth.auth_headers(self.lang)
        else:
            headers = {"lang": self.lang}

        last_err: Exception | None = None
        for offset in range(len(GAME_API_MIRRORS)):
            idx = (self._mirror_idx + offset) % len(GAME_API_MIRRORS)
            base = GAME_API_MIRRORS[idx]
            try:
                resp = await client.get(f"{base}{path}", params=params, headers=headers)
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
            except Exception as exc:
                last_err = exc
        raise RaybetError(f"All Raybet mirrors failed for {path}: {last_err}")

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
            mapping = {str(k): str(v) for k, v in res.items()} if isinstance(res, dict) else {}
        except Exception:
            mapping = {}
        if target_lang == self.lang:
            self._i18n_cache = mapping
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

    async def get_prematch_lol_matches(self, include_props: bool = True) -> list[RaybetMatchDetail]:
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

        dedup_ids: list[int] = []
        seen: set[int] = set()
        for m in [*today_list, *pending_live, *upcoming_lol]:
            mid = int(m.get("id") or 0)
            st = int(m.get("status") or 0)
            teams = m.get("team") or []
            if mid and mid not in seen and st == int(RaybetMatchStatus.PRE_MATCH) and len(teams) == 2:
                seen.add(mid)
                dedup_ids.append(mid)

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
        return await self.auth.ensure_authenticated(self._ensure_client())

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
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> list[RaybetMatchDetail]:
    async with RaybetClient(proxy_url=proxy_url, data_dir=data_dir) as client:
        return await client.get_prematch_lol_matches(include_props=include_props)
