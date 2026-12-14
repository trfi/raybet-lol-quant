from __future__ import annotations

import asyncio
from collections import Counter
import csv
from datetime import timedelta
from pathlib import Path
import re
import time
from typing import Any

import httpx

from ..cache import RateLimitedHttpClient
from ..entity_resolver import is_showmatch_tournament, normalize_name
from ..models import GameRecord, PlayerGameStat, RoleType, SideType, TeamRatingSummary
from ..tournament_meta import parse_utc, patch_prefix, resolve_tournament_patch


DEFAULT_OE_DIR = Path(__file__).resolve().parents[4] / "data" / "oracles_elixir"
OE_DOWNLOADS_URL = "https://oracleselixir.com/tools/downloads"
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


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(round(float(val))) if val not in (None, "", "NA") else default
    except (TypeError, ValueError):
        return default


def _to_opt_int(val: Any) -> int | None:
    try:
        return int(round(float(val))) if val not in (None, "", "NA") else None
    except (TypeError, ValueError):
        return None


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val) if val not in (None, "", "NA") else default
    except (TypeError, ValueError):
        return default


def _to_opt_float(val: Any) -> float | None:
    try:
        return float(val) if val not in (None, "", "NA") else None
    except (TypeError, ValueError):
        return None


def _oe_role(pos: str) -> RoleType:
    mapping: dict[str, RoleType] = {
        "top": "TOP",
        "jng": "JUNGLE",
        "jungle": "JUNGLE",
        "mid": "MID",
        "middle": "MID",
        "bot": "BOT",
        "adc": "BOT",
        "sup": "SUPPORT",
        "support": "SUPPORT",
    }
    return mapping.get((pos or "").strip().lower(), "UNKNOWN")


def _extract_row_champs(row: dict[str, Any], prefix: str) -> list[str]:
    out: list[str] = []
    for idx in range(1, 6):
        raw = str(row.get(f"{prefix}{idx}") or "").strip()
        if raw and raw.lower() not in {"na", "none", "no ban", "null"}:
            out.append(raw)
    return out


def _first_side(blue_row: dict[str, Any], red_row: dict[str, Any], col: str) -> SideType:
    if _to_int(blue_row.get(col)) == 1:
        return "blue"
    if _to_int(red_row.get(col)) == 1:
        return "red"
    return "unknown"


class OraclesElixirSource:
    """Dual-mode Oracle's Elixir client supporting direct internal oe-api and local CSV fallback."""

    def __init__(
        self,
        http: RateLimitedHttpClient,
        csv_dir: Path | str | None = None,
        *,
        oe_api_url: str = "",
        oe_api_key: str = "",
        oe_api_timeout_sec: float = 2.5,
    ) -> None:
        self.http = http
        self.csv_dir = Path(csv_dir) if csv_dir else DEFAULT_OE_DIR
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

        self._team_index: dict[str, list[GameRecord]] = {}
        self._games_by_id: dict[str, GameRecord] = {}
        self._loaded_files: list[str] = []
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
        if not self.oe_api_url:
            return None
        if self.is_circuit_open:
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
        clean_a = [a.strip() for a in dict.fromkeys(team_a_aliases or []) if a and normalize_name(a)][:32]
        clean_b = [b.strip() for b in dict.fromkeys(team_b_aliases or []) if b and normalize_name(b)][:32]
        clean_leagues = [c.strip() for c in dict.fromkeys(league_codes or []) if c and c.strip()]

        if self.oe_api_url:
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
            if payload is not None and isinstance(payload.get("data"), dict):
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

        return self._local_match_bundle(
            team_a_aliases=clean_a,
            team_b_aliases=clean_b,
            league_codes=clean_leagues,
            patch=patch,
            tournament_lookback_days=tournament_lookback_days,
            limit_per_team=limit_per_team,
            tournament_limit=tournament_limit,
            include_players=include_players,
            include_tournament_games=include_tournament_games,
            include_patch_priors=include_patch_priors,
        )

    def _local_match_bundle(
        self,
        *,
        team_a_aliases: list[str],
        team_b_aliases: list[str],
        league_codes: list[str],
        patch: str | None,
        tournament_lookback_days: int,
        limit_per_team: int,
        tournament_limit: int,
        include_players: bool,
        include_tournament_games: bool,
        include_patch_priors: bool,
    ) -> dict[str, Any]:
        if not self._loaded_files:
            self.load_local_csvs()
        if not self._games_by_id:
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

        def _strip_if_needed(records: list[GameRecord], keep_players: bool) -> list[GameRecord]:
            if keep_players:
                return records
            return [g.model_copy(update={"players": []}) if g.players else g for g in records]

        team_a_games = _strip_if_needed(self.get_games_for_aliases(team_a_aliases)[:limit_per_team], include_players)
        team_b_games = _strip_if_needed(self.get_games_for_aliases(team_b_aliases)[:limit_per_team], include_players)

        all_sorted = sorted(self._games_by_id.values(), key=lambda g: (g.date_utc, g.game_id), reverse=True)
        tourn_games: list[GameRecord] = []
        if include_tournament_games and league_codes:
            lg_norms = {normalize_name(c) for c in league_codes if normalize_name(c)}
            anchor_dt = next((dt for g in all_sorted if (dt := parse_utc(g.date_utc)) is not None), None)
            cutoff_dt = (anchor_dt - timedelta(days=max(1, tournament_lookback_days))) if anchor_dt else None
            for g in all_sorted:
                if normalize_name(g.league) not in lg_norms:
                    continue
                if cutoff_dt is not None and (dt := parse_utc(g.date_utc)) is not None and dt < cutoff_dt:
                    continue
                tourn_games.append(g.model_copy(update={"players": []}) if g.players else g)
                if len(tourn_games) >= tournament_limit:
                    break

        target_patch = patch_prefix(patch or "")
        if not target_patch:
            target_patch, _ = resolve_tournament_patch(tourn_games, team_a_games + team_b_games)
        if not target_patch:
            target_patch = next((patch_prefix(g.patch) for g in all_sorted if patch_prefix(g.patch)), "")

        priors: dict[str, Any] | None = None
        if include_patch_priors and target_patch:
            priors = self._compute_local_patch_priors(target_patch)

        local_as_of = all_sorted[0].date_utc if all_sorted else ""
        return {
            "available": True,
            "source": "local_csv",
            "team_a_games": team_a_games,
            "team_b_games": team_b_games,
            "tournament_games": tourn_games,
            "resolved_patch": target_patch,
            "patch_champion_priors": priors,
            "team_a_rating": None,
            "team_b_rating": None,
            "data_as_of": local_as_of,
            "sync_meta": {"data_as_of": local_as_of, "sync_version": None},
        }

    def _compute_local_patch_priors(self, target_patch: str) -> dict[str, Any] | None:
        pick_games = 0
        ban_games = 0
        picks: Counter[str] = Counter()
        bans: Counter[str] = Counter()
        wins: Counter[str] = Counter()
        labels: dict[str, str] = {}

        for g in self._games_by_id.values():
            if patch_prefix(g.patch) != target_patch:
                continue
            g_picks: set[tuple[str, bool]] = set()
            for ch in g.blue_picks:
                if k := normalize_name(ch):
                    labels.setdefault(k, ch)
                    g_picks.add((k, g.winner_side == "blue"))
            for ch in g.red_picks:
                if k := normalize_name(ch):
                    labels.setdefault(k, ch)
                    g_picks.add((k, g.winner_side == "red"))
            if g_picks:
                pick_games += 1
                for k, won in g_picks:
                    picks[k] += 1
                    if won:
                        wins[k] += 1

            g_bans = {k for ch in (*g.blue_bans, *g.red_bans) if (k := normalize_name(ch))}
            for ch in (*g.blue_bans, *g.red_bans):
                if k := normalize_name(ch):
                    labels.setdefault(k, ch)
            if g_bans:
                ban_games += 1
                for k in g_bans:
                    bans[k] += 1

        if pick_games == 0 and ban_games == 0:
            return None
        champions = [
            {
                "champion": labels[k],
                "picks": picks[k],
                "bans": bans[k],
                "wins": wins[k],
            }
            for k in sorted(labels, key=lambda key: (-(picks[key] + bans[key]), labels[key]))
        ]
        return {
            "patch": target_patch,
            "total_pick_games": pick_games,
            "total_ban_games": ban_games,
            "champions": champions,
        }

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
        target_limit = max(1, int(limit))
        clean_leagues = [c.strip() for c in dict.fromkeys(leagues or []) if c and c.strip()]

        if self.oe_api_url and not self.is_circuit_open:
            collected: list[GameRecord] = []
            seen_ids: set[str] = set()
            cursor_date: str | None = None
            cursor_game_id: str | None = None
            api_failed = False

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
                    api_failed = True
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

            if not api_failed or collected:
                return collected[:target_limit]

        if not self._loaded_files:
            self.load_local_csvs()
        lg_norms = {normalize_name(c) for c in clean_leagues if normalize_name(c)}
        records = list(self._games_by_id.values())
        if lg_norms:
            records = [g for g in records if normalize_name(g.league) in lg_norms]
        if from_date:
            records = [g for g in records if g.date_utc >= f"{from_date[:10]} 00:00:00" or g.date_utc[:10] >= from_date[:10]]
        if to_date:
            records = [g for g in records if g.date_utc[:10] <= to_date[:10]]
        if complete_only:
            records = [g for g in records if g.kills_at_10_blue is not None]
        records.sort(key=lambda g: (g.date_utc, g.game_id), reverse=True)
        sliced = records[:target_limit]
        if not include_players:
            sliced = [g.model_copy(update={"players": []}) if g.players else g for g in sliced]
        return sliced

    async def check_api_health(self) -> dict[str, Any]:
        if self.oe_api_url:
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

        self.load_local_csvs()
        if self._loaded_files:
            self.last_status = "local_csv"
            return {"ok": True, "configured": False, "status": "local_csv", "label": "local_csv", "ready": True, "games_total": len(self._games_by_id)}
        return {"ok": False, "configured": False, "status": self.last_status, "label": self.last_status, "ready": False, "games_total": 0}

    def load_local_csvs(self, max_rows_per_file: int | None = None) -> int:
        if not self.csv_dir.exists():
            if not self.oe_api_url:
                self.last_status = "no_local_csv_dir"
            return 0
        csv_files = sorted(self.csv_dir.glob("*.csv"))
        if not csv_files:
            if not self.oe_api_url:
                self.last_status = "no_local_csv"
            return 0

        loaded_games = 0
        for path in csv_files:
            if str(path) in self._loaded_files:
                continue
            loaded_games += self._index_csv_file(path, max_rows=max_rows_per_file)
            self._loaded_files.append(str(path))
        if not self.oe_api_url:
            self.last_status = "local_csv"
        return loaded_games

    def _index_csv_file(self, path: Path, max_rows: int | None = None) -> int:
        by_game: dict[str, dict[str, Any]] = {}
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for idx, row in enumerate(reader):
                if max_rows is not None and idx >= max_rows:
                    break
                gid = (row.get("gameid") or "").strip()
                if not gid:
                    continue
                bucket = by_game.setdefault(gid, {"teams": {}, "players": []})
                pos = (row.get("position") or "").strip().lower()
                if pos == "team":
                    side = (row.get("side") or "").strip().lower()
                    bucket["teams"][side] = row
                else:
                    bucket["players"].append(row)

        count = 0
        for gid, data in by_game.items():
            blue = data["teams"].get("blue")
            red = data["teams"].get("red")
            if not blue or not red:
                continue

            blue_name = (blue.get("teamname") or "").strip()
            red_name = (red.get("teamname") or "").strip()
            blue_won = _to_int(blue.get("result")) == 1
            red_won = _to_int(red.get("result")) == 1
            winner_side: SideType = "blue" if blue_won else ("red" if red_won else "unknown")

            players: list[PlayerGameStat] = []
            for p in data["players"]:
                pside_raw = (p.get("side") or "").strip().lower()
                pside: SideType = "blue" if pside_raw == "blue" else ("red" if pside_raw == "red" else "unknown")
                players.append(
                    PlayerGameStat(
                        game_id=gid,
                        player_name=(p.get("playername") or "").strip(),
                        team=(p.get("teamname") or "").strip(),
                        role=_oe_role(p.get("position") or ""),
                        side=pside,
                        champion=(p.get("champion") or "").strip(),
                        kills=_to_int(p.get("kills")),
                        deaths=_to_int(p.get("deaths")),
                        assists=_to_int(p.get("assists")),
                        cs=_to_int(p.get("total cs")),
                        gold=_to_int(p.get("totalgold")),
                        damage=_to_int(p.get("damagetochampions")),
                        won=_to_int(p.get("result")) == 1,
                        dpm=_to_opt_float(p.get("dpm")),
                        damage_share=_to_opt_float(p.get("damageshare")),
                        cspm=_to_opt_float(p.get("cspm")),
                        vision_score=_to_opt_float(p.get("visionscore")),
                        kills_at_10=_to_opt_int(p.get("killsat10")),
                        gold_diff_at_15=_to_opt_int(p.get("golddiffat15")),
                    )
                )

            blue_picks = _extract_row_champs(blue, "pick") or [p.champion for p in players if p.side == "blue" and p.champion]
            red_picks = _extract_row_champs(red, "pick") or [p.champion for p in players if p.side == "red" and p.champion]
            blue_bans = _extract_row_champs(blue, "ban")
            red_bans = _extract_row_champs(red, "ban")

            league = (blue.get("league") or "").strip()
            year = (blue.get("year") or "").strip()
            split = (blue.get("split") or "").strip()
            playoffs_lbl = "Playoffs" if _to_int(blue.get("playoffs")) == 1 else ""
            tournament = " ".join(part for part in (league, year, split, playoffs_lbl) if part)
            raw_patch = (blue.get("patch") or "").strip()
            canon_patch = patch_prefix(raw_patch) or raw_patch
            raw_len = _to_float(blue.get("gamelength"))

            rec = GameRecord(
                game_id=gid,
                source="oracles_elixir",
                tournament=tournament,
                league=league,
                tier=classify_oe_tier(league, tournament),
                date_utc=(blue.get("date") or "").strip(),
                patch=canon_patch,
                blue_team=blue_name,
                red_team=red_name,
                winner_side=winner_side,
                blue_kills=_to_int(blue.get("teamkills") or blue.get("kills")),
                red_kills=_to_int(red.get("teamkills") or red.get("kills")),
                duration_min=(raw_len / 60.0) if raw_len > 120 else raw_len,
                blue_gold=_to_int(blue.get("totalgold")),
                red_gold=_to_int(red.get("totalgold")),
                blue_dragons=_to_int(blue.get("dragons")),
                red_dragons=_to_int(red.get("dragons")),
                blue_barons=_to_int(blue.get("barons")),
                red_barons=_to_int(red.get("barons")),
                blue_towers=_to_int(blue.get("towers")),
                red_towers=_to_int(red.get("towers")),
                blue_inhibitors=_to_opt_int(blue.get("inhibitors")),
                red_inhibitors=_to_opt_int(red.get("inhibitors")),
                blue_elemental_drakes=_to_opt_int(blue.get("elementaldrakes")),
                red_elemental_drakes=_to_opt_int(red.get("elementaldrakes")),
                blue_elders=_to_opt_int(blue.get("elders")),
                red_elders=_to_opt_int(red.get("elders")),
                blue_heralds=_to_opt_int(blue.get("heralds")),
                red_heralds=_to_opt_int(red.get("heralds")),
                blue_void_grubs=_to_opt_int(blue.get("void_grubs")),
                red_void_grubs=_to_opt_int(red.get("void_grubs")),
                blue_turret_plates=_to_opt_int(blue.get("turretplates")),
                red_turret_plates=_to_opt_int(red.get("turretplates")),
                kills_at_10_blue=_to_opt_int(blue.get("killsat10")),
                kills_at_10_red=_to_opt_int(red.get("killsat10")),
                deaths_at_10_blue=_to_opt_int(blue.get("deathsat10")),
                deaths_at_10_red=_to_opt_int(red.get("deathsat10")),
                gold_diff_at_10_blue=_to_opt_int(blue.get("golddiffat10")),
                kills_at_15_blue=_to_opt_int(blue.get("killsat15")),
                kills_at_15_red=_to_opt_int(red.get("killsat15")),
                deaths_at_15_blue=_to_opt_int(blue.get("deathsat15")),
                deaths_at_15_red=_to_opt_int(red.get("deathsat15")),
                gold_diff_at_15_blue=_to_opt_int(blue.get("golddiffat15")),
                xp_diff_at_15_blue=_to_opt_int(blue.get("xpdiffat15")),
                cs_diff_at_15_blue=_to_opt_int(blue.get("csdiffat15")),
                first_blood_side=_first_side(blue, red, "firstblood"),
                first_tower_side=_first_side(blue, red, "firsttower"),
                first_dragon_side=_first_side(blue, red, "firstdragon"),
                first_baron_side=_first_side(blue, red, "firstbaron"),
                first_herald_side=_first_side(blue, red, "firstherald"),
                first_midtower_side=_first_side(blue, red, "firstmidtower"),
                first_to_three_towers_side=_first_side(blue, red, "firsttothreetowers"),
                blue_picks=blue_picks,
                red_picks=red_picks,
                blue_bans=blue_bans,
                red_bans=red_bans,
                riot_platform_game_id=gid if _RIOT_PLATFORM_ID_RE.match(gid) else None,
                players=players,
            )
            self._games_by_id[gid] = rec
            for tkey in {normalize_name(blue_name), normalize_name(red_name)}:
                if tkey:
                    self._team_index.setdefault(tkey, []).append(rec)
            count += 1
        return count

    def get_games_for_team(self, team_name: str) -> list[GameRecord]:
        if not self._loaded_files:
            self.load_local_csvs()
        tkey = normalize_name(team_name)
        if not tkey:
            return []
        return sorted(self._team_index.get(tkey, []), key=lambda g: (g.date_utc, g.game_id), reverse=True)

    def get_games_for_aliases(self, aliases: list[str]) -> list[GameRecord]:
        if not self._loaded_files:
            self.load_local_csvs()
        by_id: dict[str, GameRecord] = {}
        for alias in aliases:
            tkey = normalize_name(alias)
            if not tkey:
                continue
            for g in self._team_index.get(tkey, []):
                by_id[g.game_id] = g
        return sorted(by_id.values(), key=lambda g: (g.date_utc, g.game_id), reverse=True)

    def list_known_teams(self) -> list[str]:
        if not self._loaded_files and self.csv_dir.exists():
            self.load_local_csvs()
        seen: dict[str, str] = {}
        for name in self._api_known_teams:
            if name:
                seen[normalize_name(name) or name.lower()] = name
        for g in self._games_by_id.values():
            if g.blue_team:
                seen.setdefault(normalize_name(g.blue_team) or g.blue_team.lower(), g.blue_team)
            if g.red_team:
                seen.setdefault(normalize_name(g.red_team) or g.red_team.lower(), g.red_team)
        return sorted(seen.values())

    async def probe_remote_downloads(self) -> str:
        """Check whether oracleselixir.com is accessible without Cloudflare challenge."""
        try:
            html = await self.http.get_text(
                OE_DOWNLOADS_URL,
                host_key="oracleselixir.com",
                min_interval_sec=2.0,
                headers={"User-Agent": "Mozilla/5.0"},
                cache_namespace="oe_probe",
                ttl_sec=3600,
                max_retries=1,
            )
            low = html.lower()
            if "cdn-cgi/content" in low or "turnstile" in low or "just a moment" in low:
                self.last_status = "cloudflare_blocked"
                return "cloudflare_blocked"
            self.last_status = "accessible"
            return "accessible"
        except Exception as exc:
            self.last_status = f"error:{type(exc).__name__}"
            return self.last_status
