from __future__ import annotations

import json
import re
from lxml import html as lhtml

from ..cache import RateLimitedHttpClient
from ..models import GolTeamSummary


GOL_BASE = "https://gol.gg"
HOST_KEY = "gol.gg"


def _parse_float(text: str, default: float = 0.0) -> float:
    m = re.search(r"[-+]?\d+(?:\.\d+)?", text.replace(",", ""))
    return float(m.group(0)) if m else default


def _parse_duration_min(text: str, default: float = 31.0) -> float:
    m = re.search(r"(\d+):(\d+)", text)
    if not m:
        return default
    return int(m.group(1)) + int(m.group(2)) / 60.0


class GolGGClient:
    """Async scraper for Gol.gg S16 team metrics (no CAPTCHA)."""

    def __init__(self, http: RateLimitedHttpClient) -> None:
        self.http = http

    async def list_teams(self, season: str = "S16", split: str = "ALL") -> list[dict[str, str]]:
        url = f"{GOL_BASE}/teams/list/season-{season}/split-{split}/tournament-ALL/"
        cache_raw = f"teams_list:{season}:{split}"
        cached = self.http.cache.get("golgg", cache_raw)
        if isinstance(cached, list):
            return cached

        html_text = await self.http.get_text(
            url,
            host_key=HOST_KEY,
            min_interval_sec=0.8,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            cache_namespace="golgg_html",
            ttl_sec=43200,
        )
        pairs = re.findall(
            r'<a[^>]+href=["\']([^"\']*team-stats/(\d+)/[^"\']*)["\'][^>]*>(.*?)</a>',
            html_text,
            re.I | re.S,
        )
        seen: set[str] = set()
        teams: list[dict[str, str]] = []
        for href, team_id, label in pairs:
            name = re.sub(r"\s+", " ", label).strip()
            if name and team_id not in seen:
                seen.add(team_id)
                teams.append({"gol_team_id": team_id, "name": name, "href": href})
        self.http.cache.set("golgg", cache_raw, teams, ttl_sec=43200)
        return teams

    async def fetch_team_summary(
        self,
        gol_team_id: str,
        team_name: str = "",
        season: str = "S16",
        split: str = "ALL",
    ) -> GolTeamSummary | None:
        cache_raw = f"team_summary:{gol_team_id}:{season}:{split}"
        cached = self.http.cache.get("golgg", cache_raw)
        if isinstance(cached, dict):
            return GolTeamSummary(**cached)

        url = f"{GOL_BASE}/teams/team-stats/{gol_team_id}/split-{split}/tournament-ALL/"
        html_text = await self.http.get_text(
            url,
            host_key=HOST_KEY,
            min_interval_sec=0.8,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            cache_namespace="golgg_html",
            ttl_sec=14400,
        )
        if "cloudflare" in html_text.lower() and "turnstile" in html_text.lower():
            return None

        doc = lhtml.fromstring(html_text)
        kv: dict[str, str] = {}
        for tr in doc.xpath("//table//tr"):
            cells = [
                re.sub(r"\s+", " ", "".join(c.itertext())).strip()
                for c in tr.xpath("./th|./td")
            ]
            if len(cells) >= 2 and cells[0]:
                kv[cells[0].rstrip(":").strip().lower()] = cells[1]

        games_played = 0
        win_rate = 0.5
        wr_text = kv.get("win rate", "")
        m_wl = re.search(r"(\d+)\s*W\s*-\s*(\d+)\s*L", wr_text, re.I)
        if m_wl:
            wins, losses = int(m_wl.group(1)), int(m_wl.group(2))
            games_played = wins + losses
            if games_played > 0:
                win_rate = wins / games_played

        summary = GolTeamSummary(
            team_name=team_name or f"Team#{gol_team_id}",
            gol_team_id=gol_team_id,
            season=season,
            games_played=games_played,
            win_rate=win_rate,
            avg_duration_min=_parse_duration_min(kv.get("average game duration", ""), 31.0),
            kills_per_game=_parse_float(kv.get("kills per game", ""), 13.0),
            deaths_per_game=_parse_float(kv.get("deaths per game", ""), 13.0),
            first_blood_rate=(
                _parse_float(kv["first blood"], 50.0) / 100.0
                if "first blood" in kv
                else None
            ),
            first_tower_rate=(
                _parse_float(kv["first tower"], 50.0) / 100.0
                if "first tower" in kv
                else None
            ),
            gold_diff_at_15=(
                _parse_float(kv["gold differential at 15 min"], 0.0)
                if "gold differential at 15 min" in kv
                else None
            ),
            win_rate_ahead_15=(
                _parse_float(kv["win rate when ahead at 15 min"], 50.0) / 100.0
                if "win rate when ahead at 15 min" in kv
                else None
            ),
            dragons_per_game=(
                _parse_float(kv["dragons / game"], 2.0)
                if "dragons / game" in kv
                else None
            ),
            barons_per_game=(
                _parse_float(kv["barons / game"], 0.6)
                if "barons / game" in kv
                else None
            ),
        )
        self.http.cache.set("golgg", cache_raw, json.loads(summary.model_dump_json()), ttl_sec=14400)
        return summary
