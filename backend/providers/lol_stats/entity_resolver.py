from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Awaitable, Callable

from .models import EntityResolutionResult
from .sources.golgg import GolGGClient
from .sources.leaguepedia import LeaguepediaClient
from .sources.liquipedia import LiquipediaClient
from .sources.oracles_elixir import OraclesElixirSource


LLMDisambiguator = Callable[[str, str, list[str]], Awaitable[str | None]]

# Curated tournament-aware and global Raybet -> canonical Leaguepedia aliases
CURATED_ALIASES: dict[str, str] = {
    "weg": "WE Gold",
    "we gold": "WE Gold",
    "oig": "OIG (LCC Team)",
    "pig": "PIG (LCC Team)",
    "gbs": "Gaozi Black Sword",
    "wrb": "WR Boys",
    "the bandits prime": "The Bandits Prime",
    "tbp": "The Bandits Prime",
    "babos gaming": "Babos Gaming",
    "babo": "Babos Gaming",
    "t1": "T1",
    "gen": "Gen.G",
    "gen.g": "Gen.G",
    "hle": "Hanwha Life Esports",
    "dk": "Dplus KIA",
    "kt": "KT Rolster",
    "blg": "Bilibili Gaming",
    "tes": "Top Esports",
    "jdg": "JD Gaming",
    "al": "Anyone's Legend",
    "wbg": "Weibo Gaming",
    "ig": "Invictus Gaming",
    "g2": "G2 Esports",
    "fnc": "Fnatic",
    "kc": "Karmine Corp",
    "mdk": "MAD Lions KOI",
    "mkoi": "Movistar KOI",
    "fly": "FlyQuest",
    "tl": "Team Liquid",
    "c9": "Cloud9",
    "cfo": "CTBC Flying Oyster",
    "gam": "GAM Esports",
    "tsw": "Team Secret Whales",
    "vke": "Vikings Esports",
}

SHOWMATCH_KEYWORDS = (
    "caster",
    "host",
    "streamer",
    "showmatch",
    "show match",
    "creator",
    "all-star",
    "influencer",
    "amateur",
    "giao hữu",
    "解说",
    "主播",
)


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "").strip().lower()
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def strip_org_suffixes(norm_name: str) -> str:
    tokens = [
        t
        for t in norm_name.split()
        if t not in {"gaming", "esports", "e", "sports", "team", "club", "academy", "prime"}
    ]
    return " ".join(tokens) or norm_name


def make_acronym(name: str) -> str:
    clean = re.sub(r"\([^)]*\)", " ", name or "")
    words = re.findall(r"[A-Za-z0-9]+", clean)
    if not words:
        return ""
    # Handle uppercase prefix like "WE Gold" -> "WEG"
    letters: list[str] = []
    for w in words:
        if w.isupper() and 2 <= len(w) <= 3 and len(words) >= 2:
            letters.append(w)
        else:
            letters.append(w[0].upper())
    return "".join(letters)


def _trigrams(text: str) -> set[str]:
    padded = f"  {text}  "
    if len(padded) < 3:
        return {padded}
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


def trigram_similarity(a: str, b: str) -> float:
    ta, tb = _trigrams(a), _trigrams(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def score_candidate(raw_name: str, candidate: str, tournament: str = "") -> float:
    raw_norm = normalize_name(raw_name)
    cand_norm = normalize_name(candidate)
    if not raw_norm or not cand_norm:
        return 0.0
    if raw_norm == cand_norm:
        return 1.0

    raw_stripped = strip_org_suffixes(raw_norm)
    cand_stripped = strip_org_suffixes(cand_norm)
    if raw_stripped == cand_stripped:
        base = 0.92
    else:
        tri = trigram_similarity(raw_norm, cand_norm)
        seq = SequenceMatcher(None, raw_norm, cand_norm).ratio()
        tri_s = trigram_similarity(raw_stripped, cand_stripped)
        base = 0.45 * tri + 0.35 * seq + 0.20 * tri_s

    # Acronym boost (e.g. GBS -> Gaozi Black Sword, WEG -> WE Gold)
    acr = make_acronym(candidate).lower()
    if raw_norm == acr and len(raw_norm) >= 2:
        base = max(base, 0.90)
    elif raw_norm.replace(" ", "") == cand_norm.replace(" ", ""):
        base = max(base, 0.94)

    # League/tournament context boost
    t_low = (tournament or "").lower()
    c_low = candidate.lower()
    if "caster" in t_low and "(lcc team)" in c_low:
        base = min(1.0, base + 0.12)
    if "prime league" in t_low and ("prime" in c_low or "babos" in c_low):
        base = min(1.0, base + 0.08)

    return round(base, 4)


def is_showmatch_tournament(tournament: str) -> bool:
    t = (tournament or "").lower()
    return any(k in t for k in SHOWMATCH_KEYWORDS)


class TeamEntityResolver:
    """Resolves Raybet team names/tags to Leaguepedia, Gol.gg, and OE canonical identities."""

    def __init__(
        self,
        leaguepedia: LeaguepediaClient,
        golgg: GolGGClient,
        oe_source: OraclesElixirSource,
        liquipedia: LiquipediaClient | None = None,
        llm_disambiguator: LLMDisambiguator | None = None,
    ) -> None:
        self.leaguepedia = leaguepedia
        self.golgg = golgg
        self.oe_source = oe_source
        self.liquipedia = liquipedia
        self.llm_disambiguator = llm_disambiguator

    async def resolve_team(
        self,
        raw_name: str,
        *,
        tournament: str = "",
        tournament_teams_hint: list[str] | None = None,
    ) -> EntityResolutionResult:
        raw_clean = (raw_name or "").strip()
        raw_key = raw_clean.lower()
        showmatch = is_showmatch_tournament(tournament)

        gol_teams = await self._safe_gol_teams()
        gol_match = self._match_gol_team(raw_clean, gol_teams, tournament)

        # 1. Exact curated alias table (with tournament-aware check for LCC tags)
        if raw_key in CURATED_ALIASES:
            canonical = CURATED_ALIASES[raw_key]
            if raw_key in {"oig", "pig"} and tournament and "caster" not in tournament.lower():
                canonical = raw_clean
            else:
                gol_match = gol_match or self._match_gol_team(canonical, gol_teams, tournament)
                return EntityResolutionResult(
                    raw_name=raw_clean,
                    canonical_name=canonical,
                    leaguepedia_page=canonical,
                    leaguepedia_aliases=[canonical, raw_clean],
                    gol_team_id=gol_match["gol_team_id"] if gol_match else None,
                    gol_team_name=gol_match["name"] if gol_match else None,
                    confidence=0.98,
                    method="exact_alias",
                    is_low_data=showmatch,
                    is_showmatch_or_amateur=showmatch,
                    candidates=[canonical],
                    notes="Matched curated Raybet alias table",
                )

        # 2. Gather candidate names from tournament hint, Leaguepedia redirects/teams, OE, Gol.gg
        candidates: list[str] = list(tournament_teams_hint or [])
        aliases: list[str] = []

        try:
            redirects = await self.leaguepedia.search_team_redirects([raw_clean])
            for r in redirects:
                for col in ("PageName", "AllName", "OtherName"):
                    val = (r.get(col) or "").strip()
                    if val:
                        candidates.append(val)
                        if normalize_name(val) == normalize_name(raw_clean) and r.get("PageName"):
                            aliases.append(r["PageName"])
                            return EntityResolutionResult(
                                raw_name=raw_clean,
                                canonical_name=r["PageName"],
                                leaguepedia_page=r["PageName"],
                                leaguepedia_aliases=sorted({r["PageName"], raw_clean, val}),
                                gol_team_id=gol_match["gol_team_id"] if gol_match else None,
                                gol_team_name=gol_match["name"] if gol_match else None,
                                confidence=0.95,
                                method="leaguepedia_redirect",
                                is_low_data=showmatch,
                                is_showmatch_or_amateur=showmatch,
                                candidates=sorted(set(candidates))[:8],
                                notes="Matched Leaguepedia TeamRedirects",
                            )
        except Exception:
            pass

        try:
            dir_rows = await self.leaguepedia.search_teams_directory([raw_clean])
            for row in dir_rows:
                for col in ("OverviewPage", "Name"):
                    val = (row.get(col) or "").strip()
                    if val:
                        candidates.append(val)
                if (row.get("Short") or "").strip().lower() == raw_key and row.get("OverviewPage"):
                    candidates.insert(0, row["OverviewPage"])
        except Exception:
            pass

        candidates.extend(self.oe_source.list_known_teams())
        candidates.extend(t["name"] for t in gol_teams)

        unique_cands = list(dict.fromkeys(c for c in candidates if c))
        scored = sorted(
            ((c, score_candidate(raw_clean, c, tournament)) for c in unique_cands),
            key=lambda x: x[1],
            reverse=True,
        )
        top_cands = [c for c, _ in scored[:8]]

        if scored and scored[0][1] >= 0.78:
            best, best_score = scored[0]
            gm = gol_match or self._match_gol_team(best, gol_teams, tournament)
            return EntityResolutionResult(
                raw_name=raw_clean,
                canonical_name=best,
                leaguepedia_page=best,
                leaguepedia_aliases=sorted({best, raw_clean}),
                gol_team_id=gm["gol_team_id"] if gm else None,
                gol_team_name=gm["name"] if gm else None,
                confidence=best_score,
                method="fuzzy_trigram",
                is_low_data=showmatch or best_score < 0.85,
                is_showmatch_or_amateur=showmatch,
                candidates=top_cands,
                notes=f"Fuzzy trigram+acronym match ({best_score:.2f})",
            )

        # 3. Optional LLM disambiguation fallback for ambiguous candidates
        if self.llm_disambiguator and top_cands and scored and scored[0][1] >= 0.42:
            try:
                picked = await self.llm_disambiguator(raw_clean, tournament, top_cands[:6])
                if picked and picked in unique_cands:
                    gm = gol_match or self._match_gol_team(picked, gol_teams, tournament)
                    return EntityResolutionResult(
                        raw_name=raw_clean,
                        canonical_name=picked,
                        leaguepedia_page=picked,
                        leaguepedia_aliases=sorted({picked, raw_clean}),
                        gol_team_id=gm["gol_team_id"] if gm else None,
                        gol_team_name=gm["name"] if gm else None,
                        confidence=0.80,
                        method="llm_disambiguated",
                        is_low_data=showmatch,
                        is_showmatch_or_amateur=showmatch,
                        candidates=top_cands,
                        notes="Disambiguated via LLM callback",
                    )
            except Exception:
                pass

        # 4. Liquipedia fallback before returning unresolved
        if self.liquipedia and (not scored or scored[0][1] < 0.65):
            lp_hits = await self.liquipedia.search_team(raw_clean)
            if lp_hits:
                top_cands = list(dict.fromkeys([h["title"] for h in lp_hits] + top_cands))[:8]

        if scored and scored[0][1] >= 0.62:
            best, best_score = scored[0]
            gm = gol_match or self._match_gol_team(best, gol_teams, tournament)
            return EntityResolutionResult(
                raw_name=raw_clean,
                canonical_name=best,
                leaguepedia_page=best,
                leaguepedia_aliases=sorted({best, raw_clean}),
                gol_team_id=gm["gol_team_id"] if gm else None,
                gol_team_name=gm["name"] if gm else None,
                confidence=best_score,
                method="fuzzy_trigram",
                is_low_data=True,
                is_showmatch_or_amateur=showmatch,
                candidates=top_cands,
                notes=f"Moderate fuzzy match ({best_score:.2f}); verify roster",
            )

        return EntityResolutionResult(
            raw_name=raw_clean,
            canonical_name=raw_clean,
            leaguepedia_page=None,
            leaguepedia_aliases=[raw_clean],
            gol_team_id=gol_match["gol_team_id"] if gol_match else None,
            gol_team_name=gol_match["name"] if gol_match else None,
            confidence=scored[0][1] if scored else 0.0,
            method="unresolved",
            is_low_data=True,
            is_showmatch_or_amateur=showmatch,
            candidates=top_cands,
            notes="No confident historical match found; shrink toward market prior",
        )

    async def _safe_gol_teams(self) -> list[dict[str, str]]:
        try:
            return await self.golgg.list_teams()
        except Exception:
            return []

    @staticmethod
    def _match_gol_team(
        name: str,
        gol_teams: list[dict[str, str]],
        tournament: str = "",
    ) -> dict[str, str] | None:
        if not gol_teams:
            return None
        best_item: dict[str, str] | None = None
        best_score = 0.0
        for item in gol_teams:
            sc = score_candidate(name, item["name"], tournament)
            if sc > best_score:
                best_score = sc
                best_item = item
        return best_item if best_score >= 0.72 else None
