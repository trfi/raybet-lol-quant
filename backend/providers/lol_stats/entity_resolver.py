from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from .models import EntityResolutionResult

if TYPE_CHECKING:
    from .sources.golgg import GolGGClient
    from .sources.leaguepedia import LeaguepediaClient
    from .sources.liquipedia import LiquipediaClient
    from .sources.oracles_elixir import OraclesElixirSource


LLMDisambiguator = Callable[[str, str, list[str]], Awaitable[str | None]]

_INTL_OR_SHOWMATCH_RE = re.compile(
    r"(worlds|world championship|\bmsi\b|mid[- ]season|first stand|\bewc\b|esports world cup|international|showmatch|caster|all[- ]star|\bhost\b|creator|streamer)",
    re.I,
)
_MACRO_REGION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("KR", re.compile(r"\b(?:lck|kr|korea|kespa)\b", re.I)),
    ("CN", re.compile(r"\b(?:lpl|ldl|cn|china|demacia)\b", re.I)),
    ("AMERICAS", re.compile(r"\b(?:lta|lcs|nacl|cblol|lla|na|br|latam|americas|north america|brazil|latin america|lan|las)\b", re.I)),
    ("APAC", re.compile(r"(?:tw/hk/mo|\b(?:lcp|pcs|vcs|ljl|lco|lms|oce|sea|apac|vietnam|taiwan|japan|oceania|hong kong|macau|southeast asia|asia pacific)\b)", re.I)),
    ("EMEA", re.compile(r"(?:prime league|emea masters|eu masters|road of legends|arabian league|2nd division|division 2|\b(?:lec|erl|prm|lfl|nlc|tcl|lcl|ultraliga|superliga|hitpoint|lit|lplol|elc|emea|europe|eu|dach|germany|france|spain|uk|poland|nordics|italy|portugal|turkey|cis|mena)\b)", re.I)),
)
_ORG_SUFFIXES = frozenset({"gaming", "esports", "e", "sports", "team", "club", "academy", "prime", "aka"})
_AKA_TOKEN_RE = re.compile(r"\baka\b", re.I)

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
    "navi": "Natus Vincere",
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
    "sll winter",
    "soop lol",
    "giao hữu",
    "解说",
    "主播",
)
_SHOWMATCH_BOUNDARY_RE = re.compile(r"\b(?:sll|soop\s+lol)\b", re.I)


def normalize_name(name: str) -> str:
    raw = (name or "").strip().lower()
    if not raw:
        return ""
    nfd = unicodedata.normalize("NFD", raw).replace("đ", "d")
    text = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    text = re.sub(r"\([^)]*\)", " ", text)
    ascii_norm = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()
    if ascii_norm:
        return ascii_norm
    nfkc = re.sub(r"\([^)]*\)", " ", unicodedata.normalize("NFKC", raw))
    non_latin = "".join(ch if unicodedata.category(ch)[0] in ("L", "N") else " " for ch in nfkc)
    return re.sub(r"\s+", " ", non_latin).strip()


def _merge_aliases(*names: str | None) -> list[str]:
    return [n for n in dict.fromkeys((x or "").strip() for x in names) if n]


def strip_org_suffixes(norm_name: str) -> str:
    tokens = [t for t in norm_name.split() if t not in _ORG_SUFFIXES]
    return " ".join(tokens) or norm_name


def _infer_macro_region(text: str) -> str | None:
    clean = (text or "").strip()
    if not clean or _INTL_OR_SHOWMATCH_RE.search(clean):
        return None
    for code, pat in _MACRO_REGION_PATTERNS:
        if pat.search(clean):
            return code
    return None


def _is_short_tag(raw_name: str) -> bool:
    clean = (raw_name or "").strip()
    compact = normalize_name(clean).replace(" ", "")
    return bool(compact) and (len(clean) <= 4 or len(compact) <= 4)


def _is_disbanded_flag(meta: dict[str, Any]) -> bool:
    return str(meta.get("IsDisbanded") or "").strip().lower() in {"1", "yes", "true"}


def _build_search_patterns(raw_clean: str, is_short_tag: bool) -> list[str]:
    patterns = [raw_clean]
    if is_short_tag:
        return patterns
    no_aka = re.sub(r"\s+", " ", _AKA_TOKEN_RE.sub(" ", raw_clean)).strip()
    if no_aka and len(no_aka) >= 4 and no_aka not in patterns:
        patterns.append(no_aka)
    stripped = strip_org_suffixes(normalize_name(raw_clean))
    if stripped and len(stripped) >= 4 and stripped != normalize_name(raw_clean):
        if stripped.lower() not in {p.lower() for p in patterns}:
            patterns.append(stripped)
    return patterns


def _build_team_meta_index(dir_rows: list[dict[str, Any]]) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    by_overview: dict[str, list[dict[str, Any]]] = {}
    by_name: dict[str, list[dict[str, Any]]] = {}
    for row in dir_rows:
        if ov_norm := normalize_name(str(row.get("OverviewPage") or "")):
            by_overview.setdefault(ov_norm, []).append(row)
        if nm_norm := normalize_name(str(row.get("Name") or "")):
            by_name.setdefault(nm_norm, []).append(row)
    return by_overview, by_name


def _meta_rows_for_candidate(
    cand_name: str,
    by_overview: dict[str, list[dict[str, Any]]],
    by_name: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    c_norm = normalize_name(cand_name)
    return by_overview.get(c_norm) or by_name.get(c_norm) or []


def _is_row_active_for_region(row: dict[str, Any], tourn_macro: str | None) -> bool:
    if _is_disbanded_flag(row):
        return False
    cand_macro = _infer_macro_region(str(row.get("Region") or ""))
    return not (tourn_macro and cand_macro and tourn_macro != cand_macro)


def _is_disqualified_short_tag(
    cand_name: str,
    *,
    is_short_tag: bool,
    hint_norms: set[str],
    tourn_macro: str | None,
    by_overview: dict[str, list[dict[str, Any]]],
    by_name: dict[str, list[dict[str, Any]]],
) -> bool:
    if not is_short_tag:
        return False
    c_norm = normalize_name(cand_name)
    if not c_norm or c_norm in hint_norms:
        return False
    rows = _meta_rows_for_candidate(cand_name, by_overview, by_name)
    if not rows:
        return False
    return not any(_is_row_active_for_region(r, tourn_macro) for r in rows)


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
    return any(k in t for k in SHOWMATCH_KEYWORDS) or bool(_SHOWMATCH_BOUNDARY_RE.search(t))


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
        oe_teams = self.oe_source.list_known_teams()

        # 1. Exact curated alias table (with tournament-aware check for LCC tags)
        if raw_key in CURATED_ALIASES:
            canonical = CURATED_ALIASES[raw_key]
            if raw_key in {"oig", "pig"} and tournament and "caster" not in tournament.lower():
                canonical = raw_clean
            else:
                gol_match = (
                    self._match_gol_team(raw_clean, gol_teams, tournament)
                    or self._match_gol_team(canonical, gol_teams, tournament)
                )
                gol_name = gol_match["name"] if gol_match else None
                oe_name = self._match_oe_team([canonical, gol_name, raw_clean], oe_teams, tournament)
                return EntityResolutionResult(
                    raw_name=raw_clean,
                    canonical_name=canonical,
                    leaguepedia_page=canonical,
                    leaguepedia_aliases=_merge_aliases(canonical, raw_clean, gol_name, oe_name),
                    gol_team_id=gol_match["gol_team_id"] if gol_match else None,
                    gol_team_name=gol_name,
                    confidence=0.98,
                    method="exact_alias",
                    is_low_data=showmatch,
                    is_showmatch_or_amateur=showmatch,
                    candidates=[canonical],
                    notes="Matched curated Raybet alias table",
                )

        # 2. Gather candidate names from tournament hint, Leaguepedia redirects/teams, OE, Gol.gg
        raw_norm = normalize_name(raw_clean)
        short_tag = _is_short_tag(raw_clean)
        hint_norms = {normalize_name(h) for h in (tournament_teams_hint or []) if h and normalize_name(h)}
        tourn_macro = _infer_macro_region(tournament)
        search_patterns = _build_search_patterns(raw_clean, short_tag)

        candidates: list[str] = list(tournament_teams_hint or [])
        disqualified_norms: set[str] = set()

        redirects: list[dict[str, Any]] = []
        try:
            redirects = await self.leaguepedia.search_team_redirects(search_patterns)
        except Exception:
            redirects = []

        exact_redirect_pages = [
            str(r.get("PageName") or "").strip()
            for r in redirects
            if str(r.get("PageName") or "").strip()
            and any(normalize_name(str(r.get(col) or "")) == raw_norm for col in ("PageName", "AllName", "OtherName"))
        ]
        other_redirect_pages = [str(r.get("PageName") or "").strip() for r in redirects if str(r.get("PageName") or "").strip()]
        dir_patterns = list(dict.fromkeys([*search_patterns, *exact_redirect_pages, *other_redirect_pages]))[:8]
        dir_rows: list[dict[str, Any]] = []
        try:
            dir_rows = await self.leaguepedia.search_teams_directory(dir_patterns)
        except Exception:
            dir_rows = []

        by_overview, by_name = _build_team_meta_index(dir_rows)

        redirect_hits: list[tuple[bool, str, str]] = []
        for r in redirects:
            page = (r.get("PageName") or "").strip()
            if page and _is_disqualified_short_tag(
                page,
                is_short_tag=short_tag,
                hint_norms=hint_norms,
                tourn_macro=tourn_macro,
                by_overview=by_overview,
                by_name=by_name,
            ):
                disqualified_norms.add(normalize_name(page))
                continue
            for col in ("PageName", "AllName", "OtherName"):
                val = (r.get(col) or "").strip()
                if val:
                    candidates.append(val)
                    if normalize_name(val) == raw_norm and page:
                        redirect_hits.append((normalize_name(page) in hint_norms, page, val))

        if redirect_hits:
            redirect_hits.sort(key=lambda item: item[0], reverse=True)
            _, matched_page, matched_val = redirect_hits[0]
            gm_hit = (
                self._match_gol_team(raw_clean, gol_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms)
                or self._match_gol_team(matched_page, gol_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms)
            )
            gol_name = gm_hit["name"] if gm_hit else None
            oe_name = self._match_oe_team(
                [matched_page, matched_val, gol_name, raw_clean],
                oe_teams,
                tournament,
                disqualified_norms=disqualified_norms,
                hint_norms=hint_norms,
            )
            return EntityResolutionResult(
                raw_name=raw_clean,
                canonical_name=matched_page,
                leaguepedia_page=matched_page,
                leaguepedia_aliases=_merge_aliases(matched_page, raw_clean, matched_val, gol_name, oe_name),
                gol_team_id=gm_hit["gol_team_id"] if gm_hit else None,
                gol_team_name=gol_name,
                confidence=0.95,
                method="leaguepedia_redirect",
                is_low_data=showmatch,
                is_showmatch_or_amateur=showmatch,
                candidates=sorted(set(candidates))[:8],
                notes="Matched Leaguepedia TeamRedirects",
            )

        for row in dir_rows:
            ov = (row.get("OverviewPage") or "").strip()
            nm = (row.get("Name") or "").strip()
            check_name = ov or nm
            if check_name and _is_disqualified_short_tag(
                check_name,
                is_short_tag=short_tag,
                hint_norms=hint_norms,
                tourn_macro=tourn_macro,
                by_overview=by_overview,
                by_name=by_name,
            ):
                if ov:
                    disqualified_norms.add(normalize_name(ov))
                if nm:
                    disqualified_norms.add(normalize_name(nm))
                continue
            for val in (ov, nm):
                if val:
                    candidates.append(val)
            if (row.get("Short") or "").strip().lower() == raw_key and ov:
                candidates.insert(0, ov)

        candidates.extend(oe_teams)
        candidates.extend(t["name"] for t in gol_teams)

        unique_cands = [
            c
            for c in dict.fromkeys(c for c in candidates if c)
            if (c_norm := normalize_name(c)) in hint_norms or c_norm not in disqualified_norms
        ]
        raw_tokens = set(raw_norm.split())

        def _rank_key(item: tuple[str, float]) -> tuple[float, int, int, int]:
            cand, sc = item
            cn = normalize_name(cand)
            rows = _meta_rows_for_candidate(cand, by_overview, by_name)
            active_ok = 1 if (not rows or any(_is_row_active_for_region(r, tourn_macro) for r in rows)) else 0
            return (sc, 1 if cn in hint_norms else 0, active_ok, len(raw_tokens & set(cn.split())))

        scored = sorted(
            ((c, score_candidate(raw_clean, c, tournament)) for c in unique_cands),
            key=_rank_key,
            reverse=True,
        )
        top_cands = [c for c, _ in scored[:8]]
        gol_match = self._match_gol_team(
            raw_clean, gol_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms
        )

        if scored and scored[0][1] >= 0.78:
            best, best_score = scored[0]
            gm = gol_match or self._match_gol_team(
                best, gol_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms
            )
            gol_name = gm["name"] if gm else None
            oe_name = self._match_oe_team(
                [best, gol_name, raw_clean], oe_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms
            )
            return EntityResolutionResult(
                raw_name=raw_clean,
                canonical_name=best,
                leaguepedia_page=best,
                leaguepedia_aliases=_merge_aliases(best, raw_clean, gol_name, oe_name),
                gol_team_id=gm["gol_team_id"] if gm else None,
                gol_team_name=gol_name,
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
                    gm = gol_match or self._match_gol_team(
                        picked, gol_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms
                    )
                    gol_name = gm["name"] if gm else None
                    oe_name = self._match_oe_team(
                        [picked, gol_name, raw_clean],
                        oe_teams,
                        tournament,
                        disqualified_norms=disqualified_norms,
                        hint_norms=hint_norms,
                    )
                    return EntityResolutionResult(
                        raw_name=raw_clean,
                        canonical_name=picked,
                        leaguepedia_page=picked,
                        leaguepedia_aliases=_merge_aliases(picked, raw_clean, gol_name, oe_name),
                        gol_team_id=gm["gol_team_id"] if gm else None,
                        gol_team_name=gol_name,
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
            gm = gol_match or self._match_gol_team(
                best, gol_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms
            )
            gol_name = gm["name"] if gm else None
            oe_name = self._match_oe_team(
                [best, gol_name, raw_clean], oe_teams, tournament, disqualified_norms=disqualified_norms, hint_norms=hint_norms
            )
            return EntityResolutionResult(
                raw_name=raw_clean,
                canonical_name=best,
                leaguepedia_page=best,
                leaguepedia_aliases=_merge_aliases(best, raw_clean, gol_name, oe_name),
                gol_team_id=gm["gol_team_id"] if gm else None,
                gol_team_name=gol_name,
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
        *,
        disqualified_norms: set[str] | None = None,
        hint_norms: set[str] | None = None,
    ) -> dict[str, str] | None:
        if not gol_teams:
            return None
        disq = disqualified_norms or set()
        hints = hint_norms or set()
        best_item: dict[str, str] | None = None
        best_score = 0.0
        for item in gol_teams:
            cn = normalize_name(item["name"])
            if cn in disq and cn not in hints:
                continue
            sc = score_candidate(name, item["name"], tournament)
            if sc > best_score:
                best_score = sc
                best_item = item
        return best_item if best_score >= 0.72 else None

    @staticmethod
    def _match_oe_team(
        names: list[str | None],
        oe_teams: list[str],
        tournament: str = "",
        *,
        disqualified_norms: set[str] | None = None,
        hint_norms: set[str] | None = None,
    ) -> str | None:
        if not oe_teams:
            return None
        disq = disqualified_norms or set()
        hints = hint_norms or set()
        best_name: str | None = None
        best_score = 0.0
        for q in names:
            if not q:
                continue
            q_norm = normalize_name(q)
            if not q_norm:
                continue
            q_short = len(q_norm.replace(" ", "")) <= 3
            q_stripped = strip_org_suffixes(q_norm)
            for item in oe_teams:
                cn = normalize_name(item)
                if not cn or (cn in disq and cn not in hints):
                    continue
                if q_short and cn != q_norm and strip_org_suffixes(cn) != q_stripped:
                    continue
                sc = score_candidate(q, item, tournament)
                if sc > best_score:
                    best_score = sc
                    best_name = item
        return best_name if best_score >= 0.88 else None
