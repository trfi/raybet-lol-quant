from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx

from ..entity_resolver import CURATED_ALIASES, is_showmatch_tournament, normalize_name
from ..models import GameRecord, TeamRatingSummary
from ..tournament_meta import patch_prefix


CIRCUIT_BREAKER_SEC = 30.0
_RIOT_PLATFORM_ID_RE = re.compile(r"^(?:LOLTMNT|ESPORTSTMNT)", re.I)

OE_TIER1_LEAGUES: frozenset[str] = frozenset({
    "lck",
    "lpl",
    "lec",
    "lcs",
    "cblol",
    "lta",
    "lta n",
    "lta s",
    "lcp",
    "wlds",
    "worlds",
    "msi",
    "fst",
    "ewc",
})


def classify_oe_tier(league: str, tournament: str = "") -> int:
    lg = (league or "").strip().lower()
    if lg in OE_TIER1_LEAGUES:
        return 1
    if is_showmatch_tournament(f"{league} {tournament}"):
        return 3
    return 2


def _empty_bundle() -> dict[str, Any]:
    return {
        "available": False,
        "source": "unavailable",
        "team_a_games": [],
        "team_b_games": [],
        "tournament_games": [],
        "resolved_patch": "",
        "patch_champion_priors": None,
        "team_a_rating": None,
        "team_b_rating": None,
        "data_as_of": "",
        "last_synced_at": "",
        "sync_meta": {"data_as_of": "", "last_synced_at": "", "sync_version": None},
    }


class OraclesElixirSource:
    """Direct internal HTTP client for the standalone oe-api service (proxy-isolated, fail-soft)."""

    def __init__(
        self,
        *,
        oe_api_url: str = "",
        oe_api_key: str = "",
        oe_api_timeout_sec: float = 2.5,
    ) -> None:
        self.oe_api_url = (oe_api_url or "").strip().rstrip("/")
        self.oe_api_key = (oe_api_key or "").strip()
        self.oe_api_timeout_sec = max(0.2, float(oe_api_timeout_sec or 2.5))

        self._api_client: httpx.AsyncClient | None = None
        self._api_client_loop: asyncio.AbstractEventLoop | None = None
        self._circuit_open_until: float = 0.0
        self._last_api_error: str = ""
        self._known_sync_version: int | None = None
        self._api_known_teams: list[str] = []
        self._teams_cached_version: int | None = None
        self.last_status: str = "not_checked"

    @property
    def is_api_configured(self) -> bool:
        return bool(self.oe_api_url)

    @property
    def is_circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    @property
    def api_enabled(self) -> bool:
        return bool(self.oe_api_url) and not self.is_circuit_open

    def needs_teams_refresh(self) -> bool:
        if not self.oe_api_url or self.is_circuit_open:
            return False
        if not self._api_known_teams:
            return True
        return self._known_sync_version is not None and self._teams_cached_version != self._known_sync_version

    def configure_api(
        self,
        *,
        oe_api_url: str = "",
        oe_api_key: str = "",
        oe_api_timeout_sec: float = 2.5,
    ) -> None:
        new_url = (oe_api_url or "").strip().rstrip("/")
        new_key = (oe_api_key or "").strip()
        new_timeout = max(0.2, float(oe_api_timeout_sec or 2.5))
        if new_url != self.oe_api_url or new_timeout != self.oe_api_timeout_sec:
            self._api_client = None
            self._api_client_loop = None
            self._circuit_open_until = 0.0
            self._last_api_error = ""
            if new_url != self.oe_api_url:
                self._api_known_teams = []
                self._teams_cached_version = None
                self._known_sync_version = None
        self.oe_api_url = new_url
        self.oe_api_key = new_key
        self.oe_api_timeout_sec = new_timeout

    def _get_api_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._api_client is None or self._api_client.is_closed or self._api_client_loop is not loop:
            self._api_client = httpx.AsyncClient(
                proxy=None,
                trust_env=False,
                timeout=httpx.Timeout(self.oe_api_timeout_sec),
                follow_redirects=False,
                headers={"User-Agent": "RaybetLoLIntel/2.0 (oe-api-direct)"},
            )
            self._api_client_loop = loop
        return self._api_client

    async def aclose(self) -> None:
        if self._api_client is not None and not self._api_client.is_closed:
            await self._api_client.aclose()
        self._api_client = None
        self._api_client_loop = None

    def _api_headers(self) -> dict[str, str]:
        return {"X-API-Key": self.oe_api_key} if self.oe_api_key else {}

    def _trip_circuit(self, reason: str, status_label: str) -> None:
        self._circuit_open_until = time.monotonic() + CIRCUIT_BREAKER_SEC
        self._last_api_error = reason
        self.last_status = status_label

    async def _api_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not self.oe_api_url or self.is_circuit_open:
            return None

        url = f"{self.oe_api_url}{path}"
        client = self._get_api_client()
        try:
            resp = await client.request(
                method,
                url,
                headers=self._api_headers(),
                params=params,
                json=json_body,
            )
        except httpx.TimeoutException:
            self._trip_circuit("timeout", "api:degraded")
            return None
        except httpx.HTTPError as exc:
            self._trip_circuit(type(exc).__name__, "api:degraded")
            return None

        if resp.status_code == 503:
            code = ""
            try:
                err_obj = (resp.json() or {}).get("error") or {}
                code = str(err_obj.get("code") or "")
            except Exception:
                code = ""
            lbl = "api:warming_up" if code.upper() == "WARMING_UP" else "api:degraded"
            self._trip_circuit(code or "503", lbl)
            return None

        if resp.status_code >= 500:
            self._trip_circuit(str(resp.status_code), "api:degraded")
            return None

        if resp.status_code >= 400:
            self.last_status = f"api:error:{resp.status_code}"
            return None

        try:
            payload = resp.json()
        except ValueError:
            self._trip_circuit("invalid_json", "api:degraded")
            return None

        if not isinstance(payload, dict) or payload.get("success") is False:
            self.last_status = "api:error:envelope"
            return None

        self._circuit_open_until = 0.0
        self._last_api_error = ""
        meta = payload.get("meta")
        if isinstance(meta, dict):
            sync_ver = meta.get("sync_version")
            if isinstance(sync_ver, int):
                self._known_sync_version = sync_ver
            as_of = str(meta.get("data_as_of") or "")[:10]
            self.last_status = f"api:ok({as_of})" if as_of else "api:ok"
        else:
            self.last_status = "api:ok"
        return payload

    @staticmethod
    def _dto_to_game_record(raw: dict[str, Any]) -> GameRecord:
        rec = GameRecord.model_validate(raw)
        updates: dict[str, Any] = {}
        if rec.patch:
            canon_p = patch_prefix(rec.patch)
            if canon_p and canon_p != rec.patch:
                updates["patch"] = canon_p
        if "tier" not in raw:
            updates["tier"] = classify_oe_tier(rec.league, rec.tournament)
        if not rec.riot_platform_game_id and _RIOT_PLATFORM_ID_RE.match(rec.game_id):
            updates["riot_platform_game_id"] = rec.game_id
        return rec.model_copy(update=updates) if updates else rec

    async def refresh_known_teams_cache(self, *, force: bool = False) -> list[str]:
        if not self.oe_api_url:
            return []
        if (
            not force
            and self._api_known_teams
            and self._known_sync_version is not None
            and self._teams_cached_version == self._known_sync_version
        ):
            return list(self._api_known_teams)

        collected: dict[str, str] = {}
        offset = 0
        page_limit = 500
        for _ in range(6):
            payload = await self._api_request(
                "GET",
                "/api/v1/lol/teams",
                params={"limit": page_limit, "offset": offset},
            )
            if payload is None:
                return list(self._api_known_teams)
            data = payload.get("data")
            items = data if isinstance(data, list) else (data.get("teams") or data.get("items") or [] if isinstance(data, dict) else [])
            for item in items:
                if isinstance(item, dict):
                    name = str(item.get("display_name") or item.get("team_name") or item.get("name") or "").strip()
                else:
                    name = str(item or "").strip()
                if name:
                    collected[normalize_name(name) or name.lower()] = name
            meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
            pag = meta.get("pagination") if isinstance(meta, dict) and isinstance(meta.get("pagination"), dict) else {}
            if not pag.get("has_more") or len(items) < page_limit:
                break
            offset += len(items)

        if collected:
            self._api_known_teams = sorted(collected.values())
            self._teams_cached_version = self._known_sync_version
        return list(self._api_known_teams)

    def list_known_teams(self) -> list[str]:
        return list(self._api_known_teams)

    async def fetch_match_bundle(
        self,
        *,
        team_a_aliases: list[str] | None = None,
        team_b_aliases: list[str] | None = None,
        league_codes: list[str] | None = None,
        split: str | None = None,
        playoffs: bool | None = None,
        patch: str | None = None,
        tournament_lookback_days: int = 180,
        limit_per_team: int = 60,
        tournament_limit: int = 160,
        include_players: bool = True,
        include_tournament_games: bool = True,
        include_patch_priors: bool = True,
    ) -> dict[str, Any]:
        if not self.oe_api_url:
            return _empty_bundle()

        clean_a = [a.strip() for a in dict.fromkeys(team_a_aliases or []) if a and normalize_name(a)][:32]
        clean_b = [b.strip() for b in dict.fromkeys(team_b_aliases or []) if b and normalize_name(b)][:32]
        clean_leagues = [c.strip() for c in dict.fromkeys(league_codes or []) if c and c.strip()]

        prev_cached_ver = self._teams_cached_version
        body: dict[str, Any] = {
            "team_a_aliases": clean_a,
            "team_b_aliases": clean_b,
            "tournament_lookback_days": min(3650, max(1, int(tournament_lookback_days))),
            "limit_per_team": min(200, max(1, int(limit_per_team))),
            "tournament_limit": min(300, max(1, int(tournament_limit))),
            "include_players": bool(include_players),
            "include_tournament_games": bool(include_tournament_games),
            "include_patch_priors": bool(include_patch_priors),
        }
        if clean_leagues:
            body["league_codes"] = clean_leagues
        if split:
            body["split"] = split
        if playoffs is not None:
            body["playoffs"] = bool(playoffs)
        if patch:
            canon_patch = patch_prefix(patch)
            if canon_patch:
                body["patch"] = canon_patch

        payload = await self._api_request("POST", "/api/v1/raybet/match-bundle", json_body=body)
        if payload is None or not isinstance(payload.get("data"), dict):
            return _empty_bundle()

        data = payload["data"]
        if self._known_sync_version is not None and self._known_sync_version != prev_cached_ver:
            try:
                await self.refresh_known_teams_cache()
            except Exception:
                pass

        team_a_games = [self._dto_to_game_record(x) for x in (data.get("team_a_games") or []) if isinstance(x, dict)]
        team_b_games = [self._dto_to_game_record(x) for x in (data.get("team_b_games") or []) if isinstance(x, dict)]
        tourn_games = [self._dto_to_game_record(x) for x in (data.get("tournament_games") or []) if isinstance(x, dict)]
        priors = data.get("patch_champion_priors")
        resolved_patch = patch_prefix(str(data.get("resolved_patch") or ""))
        raw_rating_a = data.get("team_a_rating")
        raw_rating_b = data.get("team_b_rating")
        team_a_rating = TeamRatingSummary.model_validate(raw_rating_a) if isinstance(raw_rating_a, dict) else None
        team_b_rating = TeamRatingSummary.model_validate(raw_rating_b) if isinstance(raw_rating_b, dict) else None
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        data_sync_meta = data.get("sync_meta") if isinstance(data.get("sync_meta"), dict) else {}
        data_as_of = str(meta.get("data_as_of") or data_sync_meta.get("data_as_of") or "").strip()
        last_synced_at = str(
            meta.get("sync_updated_at")
            or data_sync_meta.get("last_synced_at")
            or data_sync_meta.get("sync_updated_at")
            or ""
        ).strip()
        sync_version = meta.get("sync_version") if isinstance(meta.get("sync_version"), int) else data_sync_meta.get("sync_version")
        return {
            "available": True,
            "source": "oe_api",
            "team_a_games": team_a_games,
            "team_b_games": team_b_games,
            "tournament_games": tourn_games,
            "resolved_patch": resolved_patch,
            "patch_champion_priors": priors if isinstance(priors, dict) else None,
            "team_a_rating": team_a_rating,
            "team_b_rating": team_b_rating,
            "data_as_of": data_as_of,
            "last_synced_at": last_synced_at,
            "sync_meta": {
                "data_as_of": data_as_of,
                "last_synced_at": last_synced_at,
                "sync_version": sync_version,
            },
        }

    async def fetch_team_ratings(self, team_names: list[str]) -> dict[str, float]:
        if not self.api_enabled:
            return {}
        clean = list(dict.fromkeys(t.strip() for t in team_names if t and t.strip()))
        if not clean:
            return {}

        def _aliases_for(raw_name: str) -> list[str]:
            canon = CURATED_ALIASES.get(raw_name.lower()) or CURATED_ALIASES.get(normalize_name(raw_name))
            return list(dict.fromkeys(a for a in (raw_name, canon) if a))

        pairs = [(clean[i], clean[i + 1] if i + 1 < len(clean) else None) for i in range(0, len(clean), 2)]
        sem = asyncio.Semaphore(4)

        async def _fetch_pair(name_a: str, name_b: str | None) -> list[tuple[str, TeamRatingSummary | None]]:
            async with sem:
                bundle = await self.fetch_match_bundle(
                    team_a_aliases=_aliases_for(name_a),
                    team_b_aliases=_aliases_for(name_b) if name_b else [],
                    include_players=False,
                    include_tournament_games=False,
                    include_patch_priors=False,
                    limit_per_team=1,
                    tournament_limit=1,
                )
            out: list[tuple[str, TeamRatingSummary | None]] = [(name_a, bundle.get("team_a_rating"))]
            if name_b:
                out.append((name_b, bundle.get("team_b_rating")))
            return out

        ratings: dict[str, float] = {}
        results = await asyncio.gather(*(_fetch_pair(a, b) for a, b in pairs), return_exceptions=True)
        for item in results:
            if isinstance(item, Exception):
                continue
            for raw_name, summary in item:
                if summary is not None and summary.games_rated > 0:
                    ratings[raw_name] = round(float(summary.global_elo), 1)
        return ratings

    async def iter_all_games(
        self,
        *,
        limit: int = 200,
        leagues: list[str] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        complete_only: bool = False,
        include_players: bool = False,
    ) -> list[GameRecord]:
        if not self.oe_api_url or self.is_circuit_open:
            return []

        target_limit = max(1, int(limit))
        clean_leagues = [c.strip() for c in dict.fromkeys(leagues or []) if c and c.strip()]
        collected: list[GameRecord] = []
        seen_ids: set[str] = set()
        cursor_date: str | None = None
        cursor_game_id: str | None = None

        while len(collected) < target_limit:
            page_limit = min(2000, target_limit - len(collected))
            params: dict[str, Any] = {
                "limit": page_limit,
                "include_players": "true" if include_players else "false",
            }
            if clean_leagues:
                params["leagues"] = ",".join(clean_leagues)
            if from_date:
                params["from"] = from_date
            if to_date:
                params["to"] = to_date
            if complete_only:
                params["complete_only"] = "true"
            if cursor_date and cursor_game_id:
                params["cursor_date"] = cursor_date
                params["cursor_game_id"] = cursor_game_id

            payload = await self._api_request("GET", "/api/v1/raybet/backtest-games", params=params)
            if payload is None:
                break

            data = payload.get("data")
            raw_items = data if isinstance(data, list) else (data.get("games") or data.get("items") or [] if isinstance(data, dict) else [])
            page_records: list[GameRecord] = []
            for item in raw_items:
                if isinstance(item, dict):
                    rec = self._dto_to_game_record(item)
                    if rec.game_id not in seen_ids:
                        seen_ids.add(rec.game_id)
                        collected.append(rec)
                    page_records.append(rec)

            if not page_records:
                break

            meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
            pag = meta.get("pagination") if isinstance(meta, dict) and isinstance(meta.get("pagination"), dict) else {}
            has_more = bool(pag.get("has_more"))
            next_cd = pag.get("next_cursor_date") or (page_records[-1].date_utc if has_more else None)
            next_cg = pag.get("next_cursor_game_id") or (page_records[-1].game_id if has_more else None)
            if not has_more or not next_cd or not next_cg or (next_cd == cursor_date and next_cg == cursor_game_id):
                break
            cursor_date = str(next_cd)
            cursor_game_id = str(next_cg)

        return collected[:target_limit]

    async def check_api_health(self) -> dict[str, Any]:
        if not self.oe_api_url:
            self.last_status = "unconfigured"
            return {"ok": False, "configured": False, "status": "unconfigured", "label": "unconfigured", "ready": False, "games_total": 0}

        client = self._get_api_client()
        try:
            resp = await client.get(f"{self.oe_api_url}/health", headers=self._api_headers())
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    raw_status = str(data.get("status") or "").strip().lower()
                    ready = bool(data.get("ready"))
                    games_total = int(data.get("games_total") or 0)
                    as_of = str(data.get("data_as_of") or "")[:10]
                    sync_ver = data.get("sync_version")
                    if isinstance(sync_ver, int):
                        self._known_sync_version = sync_ver
                    if raw_status == "ok" and ready:
                        self._circuit_open_until = 0.0
                        self._last_api_error = ""
                        detail = f"{as_of},{games_total}g" if as_of else f"{games_total}g"
                        label = f"api:ok({detail})"
                        self.last_status = label
                        return {"ok": True, "configured": True, "status": "ok", "label": label, "ready": True, "games_total": games_total}
                    if raw_status == "warming_up" or not ready:
                        self.last_status = "api:warming_up"
                        return {"ok": False, "configured": True, "status": "warming_up", "label": "api:warming_up", "ready": False, "games_total": games_total}
                    self.last_status = "api:degraded"
                    return {"ok": False, "configured": True, "status": "degraded", "label": "api:degraded", "ready": ready, "games_total": games_total}
        except Exception as exc:
            self._last_api_error = type(exc).__name__

        self.last_status = "api:degraded"
        return {"ok": False, "configured": True, "status": "degraded", "label": "api:degraded", "ready": False, "games_total": 0}
