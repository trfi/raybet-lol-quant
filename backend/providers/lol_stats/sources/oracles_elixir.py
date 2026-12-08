from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from ..cache import RateLimitedHttpClient
from ..models import GameRecord, PlayerGameStat, RoleType, SideType


DEFAULT_OE_DIR = Path(__file__).resolve().parents[4] / "data" / "oracles_elixir"
OE_DOWNLOADS_URL = "https://oracleselixir.com/tools/downloads"


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val)) if val not in (None, "", "NA") else default
    except (TypeError, ValueError):
        return default


def _to_opt_int(val: Any) -> int | None:
    try:
        return int(float(val)) if val not in (None, "", "NA") else None
    except (TypeError, ValueError):
        return None


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val) if val not in (None, "", "NA") else default
    except (TypeError, ValueError):
        return default


def _oe_role(pos: str) -> RoleType:
    mapping: dict[str, RoleType] = {
        "top": "TOP",
        "jng": "JUNGLE",
        "jungle": "JUNGLE",
        "mid": "MID",
        "bot": "BOT",
        "sup": "SUPPORT",
        "support": "SUPPORT",
    }
    return mapping.get((pos or "").strip().lower(), "UNKNOWN")


class OraclesElixirSource:
    """Indexes local Oracle's Elixir CSVs (or direct mirror URLs), honoring Cloudflare blocks."""

    def __init__(self, http: RateLimitedHttpClient, csv_dir: Path | str | None = None) -> None:
        self.http = http
        self.csv_dir = Path(csv_dir) if csv_dir else DEFAULT_OE_DIR
        self._team_index: dict[str, list[GameRecord]] = {}
        self._loaded_files: list[str] = []
        self.last_status: str = "not_checked"

    def load_local_csvs(self, max_rows_per_file: int | None = None) -> int:
        if not self.csv_dir.exists():
            self.last_status = "no_local_csv_dir"
            return 0
        csv_files = sorted(self.csv_dir.glob("*.csv"))
        if not csv_files:
            self.last_status = "no_local_csv"
            return 0

        loaded_games = 0
        for path in csv_files:
            if str(path) in self._loaded_files:
                continue
            loaded_games += self._index_csv_file(path, max_rows=max_rows_per_file)
            self._loaded_files.append(str(path))
        self.last_status = f"local_csv_loaded:{len(self._loaded_files)}"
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

            fb_side: SideType = (
                "blue" if _to_int(blue.get("firstblood")) == 1
                else ("red" if _to_int(red.get("firstblood")) == 1 else "unknown")
            )
            ft_side: SideType = (
                "blue" if _to_int(blue.get("firsttower")) == 1
                else ("red" if _to_int(red.get("firsttower")) == 1 else "unknown")
            )
            fd_side: SideType = (
                "blue" if _to_int(blue.get("firstdragon")) == 1
                else ("red" if _to_int(red.get("firstdragon")) == 1 else "unknown")
            )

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
                    )
                )

            rec = GameRecord(
                game_id=gid,
                source="oracles_elixir",
                tournament=f"{blue.get('league', '')} {blue.get('split', '')}".strip(),
                league=(blue.get("league") or "").strip(),
                tier=1 if (blue.get("league") or "").upper() in ("LCK", "LPL", "LEC", "LCS", "LTA", "WLDs", "MSI") else 2,
                date_utc=(blue.get("date") or "").strip(),
                patch=(blue.get("patch") or "").strip(),
                blue_team=blue_name,
                red_team=red_name,
                winner_side=winner_side,
                blue_kills=_to_int(blue.get("teamkills") or blue.get("kills")),
                red_kills=_to_int(red.get("teamkills") or red.get("kills")),
                duration_min=_to_float(blue.get("gamelength")) / 60.0 if _to_float(blue.get("gamelength")) > 120 else _to_float(blue.get("gamelength")),
                blue_dragons=_to_int(blue.get("dragons")),
                red_dragons=_to_int(red.get("dragons")),
                blue_barons=_to_int(blue.get("barons")),
                red_barons=_to_int(red.get("barons")),
                blue_towers=_to_int(blue.get("towers")),
                red_towers=_to_int(red.get("towers")),
                kills_at_10_blue=_to_opt_int(blue.get("killsat10")),
                kills_at_10_red=_to_opt_int(red.get("killsat10")),
                gold_diff_at_15_blue=_to_opt_int(blue.get("golddiffat15")),
                first_blood_side=fb_side,
                first_tower_side=ft_side,
                first_dragon_side=fd_side,
                players=players,
            )
            for tkey in {blue_name.lower(), red_name.lower()}:
                if tkey:
                    self._team_index.setdefault(tkey, []).append(rec)
            count += 1
        return count

    def get_games_for_team(self, team_name: str) -> list[GameRecord]:
        if not self._loaded_files:
            self.load_local_csvs()
        return list(self._team_index.get(team_name.strip().lower(), []))

    def list_known_teams(self) -> list[str]:
        if not self._loaded_files:
            self.load_local_csvs()
        seen: dict[str, str] = {}
        for games in self._team_index.values():
            for g in games:
                seen[g.blue_team.lower()] = g.blue_team
                seen[g.red_team.lower()] = g.red_team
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
