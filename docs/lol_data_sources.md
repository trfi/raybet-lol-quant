# LoL Esports Data Sources & Entity Resolution Design

## Purpose & Scope

Raybet offers pre-match markets across both Tier-1 international/regional leagues (LCK, LPL, LEC, LCS/LTA, Worlds) and Tier-2/Tier-3/showmatch tournaments (for example Prime League 2nd Division and LoL Caster and Host Championship), alongside deep per-map player and early-game props (Total Kills, Team Kills, Kill Handicap, Pre-10:00 Kills, Race to 5/10 Kills, Max Individual Player Kills/Deaths, Support Total Kills, and Surviving Champions at Nexus Destruction).

No single free public source covers all tiers and all prop granularity simultaneously. The backend/providers/lol_stats/ subsystem therefore fuses complementary sources with local SQLite WAL caching, polite per-host rate limiting, optional proxy_url routing, and explicit data-completeness scoring.

## Source Matrix & Coverage Trade-Offs

1. Leaguepedia MediaWiki Cargo API (lol.fandom.com/api.php?action=cargoquery)
   - Coverage: Tier 1, Tier 2 (ERL/Prime League/LDL), and Tier 3 / showmatch tournaments (including LoL Caster and Host Championship 2026 and PRM 2nd Division 26-27 Fall Playoffs).
   - Fields ingested: ScoreboardGames (Tournament, DateTime_UTC, Team1, Team2, WinTeam, Team1Kills, Team2Kills, Team1Gold, Team2Gold, Dragons, Barons, Towers, Gamelength_Number, Patch, RiotPlatformGameId), ScoreboardPlayers (Role, Kills, Deaths, Assists, CS, Gold, DamageToChampions, Side, PlayerWin), TeamRedirects, and Teams.
   - Trade-offs: Unauthenticated anonymous requests enforce strict rate limits (returning ratelimited on rapid bursts). LeaguepediaClient enforces >= 2.2s spacing between network calls, maxlag=5, batched OR queries across both teams in a matchup, exponential backoff on ratelimited, and tuned TTL caching in data/cache/lol_stats_cache.db (6 hours for ScoreboardGames/ScoreboardPlayers, 12 hours for tournament team lists, 3 days for TeamRedirects/Teams). LolStatsService.check_health reuses OK status when Leaguepedia succeeded recently or has valid cached entries (probing live only on force_ping=True) and surfaces specific source error codes (for example ERR(403), ERR(ratelimited), ERR(timeout)) in the health message. Does not expose 10-minute timeline snapshots directly.

2. Gol.gg (gol.gg/teams/list/ and gol.gg/teams/team-stats/)
   - Coverage: 300+ Tier-1 and Tier-2 teams per season without CAPTCHA/Cloudflare blocking.
   - Fields ingested: Win Rate, Average game duration, Kills Per Game, Deaths Per Game, First Blood %, First Tower %, Gold Differential at 15 min, Win Rate when ahead at 15 min, Dragons/Barons per game.
   - Trade-offs: HTML scraping via lxml; lacks Tier-3 showmatch/caster cups and per-game player kill/death distributions, so it acts as an early-aggression and pace complement to Leaguepedia.

3. Riot LoLEsports API & LiveStats Feed (esports-api.lolesports.com + feed.lolesports.com/livestats/v1/window/)
   - Coverage: Official Riot-operated Tier-1/global leagues using the public x-api-key.
   - Fields ingested: League/schedule metadata and exact 10-minute window frames (blueTeam.totalKills, redTeam.totalKills) by jumping +10 minutes from frame[0].rfc460Timestamp.
   - Trade-offs: Does not cover Tier-2 ERLs or independent showmatch tournaments.

4. Oracle's Elixir CSV Indexer (oracleselixir.com / data/oracles_elixir/*.csv)
   - Coverage: Rich match + player CSV rows containing exact killsat10, golddiffat15, firstblood, firsttower, firstdragon, firstherald, and player positions.
   - Trade-offs: Automated fetching from oracleselixir.com/tools/downloads currently encounters a Cloudflare challenge (cdn-cgi/content). OraclesElixirSource never attempts to bypass anti-bot challenges; instead it reports cloudflare_blocked via probe_remote_downloads and indexes any user-supplied CSV files placed in data/oracles_elixir/.

5. Liquipedia API (liquipedia.net/leagueoflegends/api.php)
   - Coverage: Secondary opensearch fallback when Leaguepedia and Gol.gg fail to resolve a team name; requires Accept-Encoding: gzip and a descriptive User-Agent.

## Entity Resolution Design (entity_resolver.py)

Raybet frequently lists abbreviated tags or tournament-specific team names (such as WEG, OIG, PIG, GBS, Babos Gaming, The Bandits Prime). TeamEntityResolver executes a four-stage resolution pipeline:

1. Curated Alias Table (CURATED_ALIASES): Maps known Raybet abbreviations with tournament-context awareness (for example WEG -> WE Gold, GBS -> Gaozi Black Sword, and OIG/PIG -> OIG (LCC Team) / PIG (LCC Team) when the tournament name indicates Caster/LCC).
2. Leaguepedia TeamRedirects & Teams Directory: Queries Leaguepedia aliases and Short tags, plus active teams already observed in the matching tournament on Leaguepedia.
3. Normalized Trigram + Sequence + Acronym Scoring (score_candidate): Strips parenthetical suffixes and generic org words (gaming, esports, prime), combines character trigram Jaccard similarity with SequenceMatcher ratio, detects acronym matches (make_acronym), and applies small tournament-context boosts.
4. LLM Disambiguation Hook (llm_disambiguator) & Liquipedia Fallback: When top fuzzy confidence falls in the ambiguous band [0.42, 0.78), backend/scheduler/adapters.py caches a singleton LolStatsService per proxy_url wired with LlmClient.disambiguate_team_name to resolve ambiguous team aliases cleanly.

Any team with fewer than 5 games, an unresolved entity status, or a tournament matching showmatch/caster keywords (is_showmatch_tournament) is flagged with is_low_data=True / is_showmatch_or_amateur=True so downstream prediction models shrink aggressively toward de-vigged market odds.

## Aggregation & Prop Proxies (aggregator.py)

build_match_historical_context produces a unified MatchHistoricalContext containing:
- Time-decayed team form (45-day half-life) with patch-shift awareness: games on older major.minor patches decay faster (20-day half-life with 0.65 multiplier), recording patch_version and patch_games_count on TeamAggregateStats.
- Empirical Bayes shrinkage toward 0.50 (n0=6), blue/red side winrates, Elo rating, Glicko RD, and analytical Bo3/Bo5 series winrates.
- Roster continuity guard: _compute_roster_continuity compares the latest starting 5 against earlier games within 45 days (roster_continuity in [0.2, 1.0]). When continuity drops below 0.70 (2+ starter changes), aggregate_team_stats inflates glicko_rd, build_match_historical_context applies a downward reliability multiplier, and emits a Vietnamese roster-instability warning.
- Combined expected total kills (mean, std) and discrete kill-bucket probabilities (<20, 20-24, 25-27, 28-32, >32).
- Early-game metrics: Uses direct Riot/OE 10-minute kill counts when available (early_stats_source = "direct" or "hybrid"); otherwise derives pace-adjusted pre_10m_kills, first_to_5_kills_rate, and first_to_10_kills_rate proxies calibrated from First Blood %, kill share, and average game duration.
- Role-level PlayerPropProfile entries and Empirical-Bayes shrunk role_kill_shares / role_death_shares ([TOP, JGL, MID, BOT, SUP]) computed from ScoreboardPlayers / OE player rows, powering Support Total Kills (support_avg_kills), Max Individual Player Kills (max_player_kills_avg), Max Individual Player Deaths (max_player_deaths_avg), team-specific order-statistic prop pricing in backend/engine/count_models.py, and winner-dominance surviving_champions_est.
- Head-to-head series and map averages (build_h2h_summary) plus a 0.0-1.0 data_reliability score and Vietnamese warning messages.
