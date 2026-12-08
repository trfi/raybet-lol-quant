from __future__ import annotations

import datetime
from typing import Any

from ..cache import RateLimitedHttpClient
from ..models import GameRecord


ESPORTS_API = "https://esports-api.lolesports.com/persisted/gw"
FEED_API = "https://feed.lolesports.com/livestats/v1"
PUBLIC_API_KEY = "0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z"


class LoLEsportsClient:
    """Client for Riot LoLEsports API + live-stats historical window frames."""

    def __init__(self, http: RateLimitedHttpClient, api_key: str = PUBLIC_API_KEY) -> None:
        self.http = http
        self.api_key = api_key

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key, "User-Agent": "RaybetLoLIntel/1.0"}

    async def get_leagues(self) -> list[dict[str, Any]]:
        data = await self.http.get_json(
            f"{ESPORTS_API}/getLeagues",
            host_key="esports-api.lolesports.com",
            min_interval_sec=0.5,
            headers=self._headers(),
            params={"hl": "en-US"},
            cache_namespace="lolesports",
            ttl_sec=86400,
        )
        return data.get("data", {}).get("leagues", [])

    async def get_schedule(self, league_id: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"hl": "en-US"}
        if league_id:
            params["leagueId"] = league_id
        data = await self.http.get_json(
            f"{ESPORTS_API}/getSchedule",
            host_key="esports-api.lolesports.com",
            min_interval_sec=0.5,
            headers=self._headers(),
            params=params,
            cache_namespace="lolesports",
            ttl_sec=1800,
        )
        return data.get("data", {}).get("schedule", {}).get("events", [])

    async def get_completed_games_with_10m(self, max_events: int = 8) -> list[GameRecord]:
        events = [e for e in await self.get_schedule() if e.get("state") == "completed"]
        records: list[GameRecord] = []
        for ev in events[:max_events]:
            match = ev.get("match") or {}
            match_id = match.get("id")
            if not match_id:
                continue
            try:
                details = await self.http.get_json(
                    f"{ESPORTS_API}/getEventDetails",
                    host_key="esports-api.lolesports.com",
                    min_interval_sec=0.3,
                    headers=self._headers(),
                    params={"hl": "en-US", "id": match_id},
                    cache_namespace="lolesports",
                    ttl_sec=86400,
                )
            except Exception:
                continue

            event_obj = details.get("data", {}).get("event", {})
            league_name = (event_obj.get("league") or {}).get("name", "")
            teams = (event_obj.get("match") or {}).get("teams", [])
            games = (event_obj.get("match") or {}).get("games", [])
            team_by_id = {t.get("id"): t for t in teams if t.get("id")}

            for g in games:
                if g.get("state") != "completed":
                    continue
                gid = g.get("id")
                if not gid:
                    continue
                k10_blue, k10_red = await self.fetch_kills_at_minute(gid, minute=10)
                side_teams = {t.get("side"): team_by_id.get(t.get("id"), {}) for t in g.get("teams", [])}
                blue_info = side_teams.get("blue", {})
                red_info = side_teams.get("red", {})
                records.append(
                    GameRecord(
                        game_id=f"riot_{gid}",
                        source="lolesports",
                        tournament=league_name,
                        league=league_name,
                        tier=1,
                        date_utc=ev.get("startTime", ""),
                        blue_team=blue_info.get("name", blue_info.get("code", "Blue")),
                        red_team=red_info.get("name", red_info.get("code", "Red")),
                        kills_at_10_blue=k10_blue,
                        kills_at_10_red=k10_red,
                    )
                )
        return records

    async def fetch_kills_at_minute(self, game_id: str, minute: int = 10) -> tuple[int | None, int | None]:
        try:
            w0 = await self.http.get_json(
                f"{FEED_API}/window/{game_id}",
                host_key="feed.lolesports.com",
                min_interval_sec=0.3,
                cache_namespace="lolesports_feed",
                ttl_sec=86400 * 7,
            )
            frames = w0.get("frames") or []
            if not frames:
                return None, None
            ts0 = frames[0].get("rfc460Timestamp")
            if not ts0:
                return None, None
            t0 = datetime.datetime.fromisoformat(ts0.replace("Z", "+00:00"))
            target = (t0 + datetime.timedelta(minutes=minute)).replace(microsecond=0)
            target = target.replace(second=(target.second // 10) * 10)
            starting_time = target.isoformat().replace("+00:00", "Z")
            wt = await self.http.get_json(
                f"{FEED_API}/window/{game_id}",
                host_key="feed.lolesports.com",
                min_interval_sec=0.3,
                params={"startingTime": starting_time},
                cache_namespace="lolesports_feed",
                ttl_sec=86400 * 7,
            )
            tframes = wt.get("frames") or []
            if not tframes:
                return None, None
            f_last = tframes[-1]
            return (
                int((f_last.get("blueTeam") or {}).get("totalKills", 0)),
                int((f_last.get("redTeam") or {}).get("totalKills", 0)),
            )
        except Exception:
            return None, None
