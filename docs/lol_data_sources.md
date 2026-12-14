# LoL Esports Data Sources & Entity Resolution Design

## Purpose & Scope

Raybet offers pre-match markets across Tier-1 international/regional leagues (LCK, LPL, LEC, LTA, LCP, Worlds), Tier-2/Tier-3/showmatch tournaments, and tournament outrights, alongside deep per-map player, early-game, objective (Dragons, Dragon Soul, Barons, Towers, Inhibitors, Duration), and champion Pick/Ban props.

No single free public source covers every tier, locked tournament patch, and prop granularity simultaneously. The backend/providers/lol_stats/ subsystem fuses complementary sources with local SQLite WAL caching, polite per-host rate limiting, optional proxy_url routing, and split main/prop reliability scoring.

## Source Matrix & Coverage Trade-Offs

1. Leaguepedia MediaWiki Cargo API (lol.fandom.com/api.php?action=cargoquery)
   - Coverage: Tier 1, Tier 2 (ERL/Prime League/LDL), and Tier 3 / showmatch tournaments.
   - Fields ingested: ScoreboardGames (Tournament, DateTime_UTC, Team1, Team2, WinTeam, Team1Kills, Team2Kills, Team1Gold, Team2Gold, Dragons, Barons, Towers, Gamelength_Number, Patch, RiotPlatformGameId, plus Team1Picks, Team2Picks, Team1Bans, Team2Bans parsed onto GameRecord as blue_picks, red_picks, blue_bans, red_bans at zero extra request cost), ScoreboardPlayers (Champion, Role, Kills, Deaths, Assists, CS, Gold, DamageToChampions, Side, PlayerWin), TeamRedirects, and Teams.
   - Tournament-wide ingestion: fetch_tournament_games (2-hour cache TTL, stripping /BO3 suffixes and retrying &/and variants) retrieves all completed games in the current tournament so baseline pace, side bias, and champion Pick/Ban rates reflect the live tournament rather than stale domestic splits. When Raybet uses a full league title that differs from Leaguepedia's abbreviated tournament string (for example "Prime League 2nd Division Fall Playoffs" vs "PRM 2nd Division 26-27 Fall Playoffs"), LolStatsService.get_match_context runs infer_canonical_tournament against recent team lp_games (requiring token/acronym alignment and blocking international-vs-regional collisions such as Day-1 Worlds matching domestic splits) to recover the canonical Leaguepedia tournament name and populate tournament_meta, champion_meta, and in_tournament_games.
   - Trade-offs: Anonymous queries enforce strict rate limits; LeaguepediaClient enforces >= 2.2s spacing, maxlag=5, batched OR queries, exponential backoff on ratelimited, and SQLite caching in data/cache/lol_stats_cache.db (6h games/players, 12h tournament lists, 3d redirects). LolStatsService.check_health reuses recent healthy/cached state unless force_ping=True and surfaces explicit source error codes (for example ERR(403), ERR(ratelimited), ERR(timeout)).

2. Gol.gg (gol.gg/teams/list/ and gol.gg/teams/team-stats/)
   - Coverage: 300+ Tier-1 and Tier-2 teams per season without CAPTCHA/Cloudflare blocking.
   - Fields ingested: Win Rate, Average game duration, Kills/Deaths Per Game, First Blood %, First Tower %, GD@15, Win Rate ahead at 15 min, Dragons/Barons per game.
   - Dilution Guard: GolTeamSummary reflects full-season (tournament-ALL) averages across older patches. To prevent stale full-season metrics from diluting current-patch pace, aggregator.py blends Gol.gg only when a team has fewer than 8 Leaguepedia/OE games.

3. Riot LoLEsports API & LiveStats Feed (esports-api.lolesports.com + feed.lolesports.com/livestats/v1/window/)
   - Coverage: Official Riot-operated Tier-1/global leagues using the public x-api-key.
   - Fields ingested: League/schedule metadata and exact 10-minute window frames (blueTeam.totalKills, redTeam.totalKills) by jumping +10 minutes from frame[0].rfc460Timestamp.

4. Oracle's Elixir CSV Indexer (oracleselixir.com / data/oracles_elixir/*.csv)
   - Coverage: Rich match + player CSV rows containing exact killsat10, golddiffat15, firstblood, firsttower, firstdragon, firstherald, and player positions.
   - Trade-offs: Automated downloads currently hit a Cloudflare challenge; OraclesElixirSource reports cloudflare_blocked via probe_remote_downloads without bypassing anti-bot gates and indexes user-supplied CSV files in data/oracles_elixir/.

5. Liquipedia API (liquipedia.net/leagueoflegends/api.php)
   - Coverage: Secondary opensearch fallback when Leaguepedia and Gol.gg fail to resolve a team name; requires Accept-Encoding: gzip and a descriptive User-Agent.

## Entity Resolution Design (backend/providers/lol_stats/entity_resolver.py)

Raybet frequently uses abbreviated tags or tournament-specific names (WEG, OIG, PIG, GBS, Kanji Esports AKA). TeamEntityResolver runs four stages:
1. Curated Alias Table (CURATED_ALIASES) with tournament-context awareness.
2. Leaguepedia TeamRedirects & Teams Directory plus active teams in the matching tournament. For short tags (<= 4 characters such as PvB or BvP), TeamEntityResolver.resolve_team prioritizes exact redirect matches when fetching Teams metadata and refuses to short-circuit or match TeamRedirects / Teams candidates that are absent from tournament_teams_hint and either marked IsDisbanded=1 or belong to a mismatched macro-region (for example ERL/Prime League vs VCS/LCP or CN). LolStatsService.get_match_context also falls back from Prime League to PRM / PRM 2nd Division when querying tournament team hints.
3. Normalized NFD Trigram + Sequence + Acronym Scoring (score_candidate) stripping generic org suffixes including aka (strip_org_suffixes) and querying stripped team cores when longer than 3 characters.
4. LLM Disambiguation Hook (llm_disambiguator via LlmClient.disambiguate_team_name) and Liquipedia fallback for ambiguous confidence in [0.42, 0.78).

Teams with < 5 games, unresolved entity status, or showmatch/caster keywords (is_showmatch_tournament) receive is_low_data=True / is_showmatch_or_amateur=True so downstream models anchor heavily to de-vigged market odds.

## Tournament Meta, Patch Lag & Stage Discounting (backend/providers/lol_stats/tournament_meta.py)

- Locked Tournament Patch Detection: Major pro events lock onto a tournament patch 1-2 patches behind live SoloQ. Guessing from live patches or old team splits corrupts tempo and champion priors. resolve_tournament_patch derives the locked patch directly from tournament_games and falls back to Tier-1 recent_pro / team_games only within a 180-day recency window (max_age_days=180.0 relative to now, never retail/SoloQ or multi-year-old historical series).
- Stage Classification & Fearless Draft: classify_tournament_stage classifies events into play_in, early_swiss_group, mid_late_swiss_group, or knockout_playoffs and sets is_fearless_draft (True for pro Tier-1/Tier-2 Bo3/Bo5, False for Bo1 or showmatch).
- Play-Ins 0.35x Discounting (Play-Ins Trap): Play-In matches pit mismatched minor regions against major seeds, inflating kill pace and side/objective skews. build_tournament_meta_snapshot weights Play-In games at 0.35x once the match reaches Main Event (early_swiss_group / mid_late_swiss_group / knockout_playoffs) and computes meta_maturity in [0.42, 1.0] from effective stage games and team patch counts.
- Smooth Patch-Distance Decay (compute_patch_decay_weight): Form decays continuously with patch distance rather than a hard cliff: 0 diff uses 45-day half-life * 1.0; 1 minor patch diff scales by 0.82; 2 diff by 0.62; >= 3 diff or cross-season major diff uses 18-day half-life * 0.38.

## Champion Meta & Fearless Pool Depth (backend/providers/lol_stats/champion_meta.py)

- Pick Rate vs Presence: High-ban OP champions carry high presence_rate (pick_rate + ban_rate) yet low pick_rate because they are rarely left open. ChampionMeta tracks picks, bans, wins, pick_rate, ban_rate, presence_rate, and Beta-Binomial posteriors (posterior_pick_prob, posterior_ban_prob) with 0.35x Play-In discounting in Main Event. Pick and ban effective denominators (n_eff_pick vs n_eff_ban, and prior total_picks vs total_bans) are tracked separately so leagues whose ScoreboardGames omit ban columns fall back cleanly to patch ban priors instead of diluting posterior_ban_prob toward zero.
- Team Champion Metrics: Computed from PlayerGameStat.champion over 45 days:
  - champion_pool_depth in [0.20, 0.98]: weighted toward high-leverage Fearless Draft roles (TOP 0.30, BOT 0.25, MID 0.20, JUNGLE 0.15, SUPPORT 0.10) using a smooth exponential saturation curve (1 - exp(-eff_champs / 6.5)) rather than a linear / 5.0 cap so rosters with 5 vs 12+ champions per role remain clearly separated in Fearless R3-R5 adjustments.
  - support_kill_aggression in [0.5, 1.8]: reflects engage/damage-heavy support tendencies for Support Kills props.
  - early_agency_score in [0.0, 1.0]: combines first_blood_rate, first_tower_rate, and pre_10m_kills to identify which team dictates early game pace and duration.
  - top_champions: up to 5 signature champions per team.

## Cross-Region Elo Priors & Schedule Fatigue (backend/providers/lol_stats/region_priors.py)

- Cross-Region Elo Trap: Assigning equal Tier-1 status to all major domestic leagues causes a 17-1 LEC team to match or outrank top LCK/LPL contenders. region_priors.py infers region_code (LCK, LPL, LEC, LTA, LCP, ERL_T2, MINOR_T3, SHOWMATCH) and applies hierarchical region_elo_offset (LCK/LPL +85, LEC/LTA +20, LCP -15, ERL_T2 -95, MINOR_T3 -130, SHOWMATCH -180), adjusted modestly by win quality (gold_diff_at_15 and kill-per-minute dominance).
- Fatigue & Public Brand Flags: Computes rest_hours since last series, maps_played_last_72h (flagging short rest < 36h after heavy series), and is_marquee_brand (T1, Gen.G, BLG, G2, TES, HLE, DK, FNC, WBG, JDG, KC).

## Aggregation & Contract Output (models.py, aggregator.py, service.py)

build_match_historical_context and to_api_historical_stats assemble MatchHistoricalContext with:
- Time- and patch-decayed TeamAggregateStats including patch_version, patch_games_count, in_tournament_games (counted strictly within a 180-day recency window so prior-year splits with matching tournament names do not inflate counts), effective_sample_size (sum of compute_patch_decay_weight weights), region_code, region_elo_offset, champion_pool_depth, support_kill_aggression, early_agency_score, objective averages (avg_dragons_for/against, first_dragon_rate, avg_barons_for/against, first_baron_rate, avg_towers_for/against, first_tower_rate), rest_hours, maps_played_last_72h, is_marquee_brand, and top_champions.
- Recency & staleness reliability guard in build_match_historical_context: sample_factor derives from min(effective_sample_size) rather than raw games_played, and teams inactive for rest_hours > 2160h (> 90 days) receive a hard reliability cap scaling smoothly from 0.38 at 90 days down to 0.20 at > 180 days (rest_hours > 4320h) alongside explicit Vietnamese low-data warnings.
- Roster continuity guard (_compute_roster_continuity in [0.2, 1.0]): inflates glicko_rd and shrinks reliability when continuity < 0.70.
- Early-game proxies (direct Riot/OE 10m frames or pace-calibrated proxies), role_kill_shares / role_death_shares, H2H summary, prop_reliability, tournament_meta, and champion_meta (sample_games, top_picks, top_bans, unique_champions_picked).
- Tournament-scoped OUTRIGHT events (bo_format == "OUTRIGHT"): get_match_context skips 2-team entity resolution and team/player/Gol queries (fetching only tournament games via fetch_tournament_games), and build_match_historical_context derives reliability from tournament effective_stage_games rather than penalizing missing 2-team samples.
