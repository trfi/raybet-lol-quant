# Raybet (rbvn6.com) Reverse-Engineered API & Provider Architecture

## Dual-Service Architecture

Raybet's Vietnamese portal (https://www.rbvn6.com) separates account/wallet operations from the RB-Esports sportsbook engine across independent API clusters with built-in backup mirrors:

1. Merchant Portal Cluster (https://vncfapi.365raylines.com, failover https://vnimpvapi.vn365raylinks.com):
   - Handles authentication, wallet, CAPTCHA configuration (GET /register/info), profile (GET /user/userInfo), and sportsbook token minting (GET /user/gameUrl).
   - Appends platform=1, platformName=1, and deviceId=<rb.deviceId> with header Content-Language: vi-VN; returns result == 0 on success and result == 401 on expired sessions.

2. RB-Esports Sportsbook Engine (https://vncfgameinfo.365raylines.com/v2, failover https://vncfgameinfo.365raylinks.com/v2):
   - Serves game catalog (GET /v2/game), currency rates (GET /v2/currency), localized market dictionary (GET /v2/i18n?lang=vi_VN), match lists (GET /v2/match), full match odds (GET /v2/odds), user balance/limits (GET /v2/user), bet history (GET /v2/order, GET /v2/detail), and order submission (POST /v2/order).
   - Public endpoints require lang: vi_VN; authenticated endpoints add Authorization: Bearer <userToken.JWT> and Pragma: no-cache. Returns code == 200 with payload in result.

3. Opt-In Real-Time SocketCluster Push (wss://vncfsocket.365raylines.com:443/socketcluster/):
   - Public channels match.list and match.<match_id> stream odds deltas; private channel R.<user_id> pushes settlement notifications (guess.win, guess.refund).
   - Pre-match scanning uses scheduled HTTP polling plus pre-bet live /v2/odds verification backed by ProxyPoolManager multi-proxy failover. When socketcluster_enabled is True, RaybetSocketListener (backend/providers/raybet/socket_listener.py) triggers immediate settlement on R.<user_id> events.

## Authentication Lifecycle, Dokploy Env Fallback & Hot Token Updater

Fresh password login (POST /user/login) is gated behind Cloudflare Turnstile and GeeTest. backend/providers/raybet/auth.py never attempts to solve or bypass any CAPTCHA challenge.

- Credential Resolution Priority (backend/providers/raybet/credentials.py): Reads RAYBET_LOCALSTORAGE_JSON or individual RAYBET_USER_TOKEN / RAYBET_JWT / RAYBET_DEVICE_ID / RAYBET_SOCKET_AUTH_TOKEN env vars on fresh Dokploy startup, overridden whenever data/localStorage.json exists on /app/data.
- CAPTCHA-Free JWT Refresh & Hot Updater (backend/providers/raybet/auth.py): RaybetAuthManager.ensure_authenticated validates userToken.JWT via GET /v2/user and refreshes expired JWTs via GET /user/gameUrl using userToken.token without CAPTCHA. check_session_health surfaces session_valid=false / captcha_required immediately on expiry, and update_raybet_credentials verifies pasted tokens live before atomic write to data/localStorage.json.

## Pre-Match & Outright LOL Discovery & Market Normalization

### Game, Match Type & Outright Filtering (backend/providers/raybet/client.py)
- League of Legends uses game_id == 70 in GET /v2/game (distinct from LOL:WILD RIFT at 37360538). RaybetClient.get_matches filters game_id == 70 client-side.
- RaybetMatchListType tabs: PENDING_LIVE = 0, LIVE = 1, TODAY = 2, UPCOMING = 3, FINISHED = 4, and OUTRIGHT = 5.
- get_prematch_lol_matches (and fetch_prematch_lol_matches) takes include_outrights: bool = True (default True), unioning TODAY, PENDING_LIVE, paginated UPCOMING, and get_outright_lol_matches() (querying RaybetMatchListType.OUTRIGHT with game_id == 70, status == 1, gracefully ignoring empty/unsupported outright responses so standard 2-team scraping never fails).

### Normalization & Canonical Market Slugs (i18n_catalog.py, market_normalizer.py, scheduler/normalizer.py)
1. UTC+8 to UTC+7 Alignment: parse_raybet_time converts raw UTC+8 start_time strings to +07:00.
2. Authoritative pos Team Ordering: Assigns pos == 1 to team_a ($T1) and pos == 2 to team_b ($T2) for 2-way matches.
3. Outright Event Handling: When match_type == 5, tag in {"o.select", "o.mselect", "moutright"}, or len(teams) != 2, normalize_match_detail and map_stage_to_round assign bo_type = 0, bo_format = "OUTRIGHT", round_key = "outright", round_label = "Chung cuộc", and safe tournament/outright team labels. backend/scheduler/normalizer.py preserves bo_type = 0 (instead of defaulting 0 to 3) and passes through prop_reliability, tournament_meta, and champion_meta.
4. Active Status & Round/Multi-Line Partitioning: Retains status in {1, 2} and partitions markets by (match_stage, odds_group_id) plus multi-line ou / hdp splits into round-scoped market_id values (mkt_<round_key>_<odds_group_id> or mkt_<round_key>_<odds_group_id>_<line>) so identical odds_group_id templates across maps never collide in devig, Jev evaluation, or Auto-Bet anti-duplicate checks.
5. Objective, Champion, Exotic Non-Modelable & Outright Market Slugs (_PROP_MARKET_TYPES in i18n_catalog.py & market_normalizer.py; RaybetClient.get_i18n strips leading/trailing key whitespace):
   - Objective & Pace Slugs: first_dragon ("Slain the First Dragon"), total_dragons_ou ("Total Dragons Slain"), dragon_handicap ("Dragons Slain Handicap"), dragon_soul ("Obtain Dragon Soul"), first_herald ("Kill the First Rift Herald", modeled when both teams have OE first_herald_rate), first_baron ("Slain the First Baron"), total_barons_ou ("Total Barons Slain"), first_tower ("Destroy First Tower" / "Destroyed the First Tower" / "Destroyed the First Tower (Fight for Side)"), tower_handicap ("Tower Destroyed Handicap"), total_towers_ou ("Total Towers Destroyed"), first_inhibitor ("Destroyed the First Inhibitor" / "Destroy First Barrack"), total_inhibitors_ou ("Total Inhibitors Destroy"), game_duration_ou ("Duration (Minutes)"), and first_blood ("Draw First Blood"). For tag="ab" Blue Side / Red Side selections (e.g. Slain the First Dragon before draft), format_selection_label normalizes side to "blue"/"red" while stats_models.py keeps stat_prob=None unless side_confirmed is True.
   - Non-Modelable RNG & Exotic Prop Slugs: dragon_attribute_rng (1st/First/2nd/3rd Elemental Dragon Attribute), elemental_dragon_prop ("Elemental Dragon"), baron_form_rng (First Baron's Form, tag="select"), baron_buff_prop (Total Members to Gain Hand of Baron Buff / Nexus Destroyed within Baron Buff Duration), baron_stolen_prop ("Baron Nashor to Be Stolen" / upstream typo "Baron Nashor NashorNashorNashor to Be Stolen"), dragon_stolen_prop ("Drake to Be Stolen"), atakhan_form_rng ("Atakhan's Form"), atakhan_location_rng ("Atakhan Spawn Location"), atakhan_slain_time_prop ("Atakhan Slain Time (minutes)"), fastest_atakhan_map_prop ("Map With Fastest Atakhan Slain"), elder_dragon_prop ("Elder Dragon Spawned" stays is_modelable=False; "Elder Dragon To Be Slayed" is modelable), second_herald ("Kill the Second Rift Herald"), first_herald_location_prop ("First Rift Herald Summoned Location"), first_dragon_time_prop ("First Dragon Slain Time (Minutes)" / "First dragon Slain time (minute)"), first_tower_location_prop ("First Tower Destroy Location" / "First Tower Destroyed Location"), first_tower_time_prop ("First Tower Destroyed Time (Minutes)" / "First Tower Destroyed Within 13 Minutes"), first_high_ground_tower_location_prop ("First High Ground Tower Destroy Location" / "First High GRound Tower Destroy Location" / "First Tier 3 Tower Destroy Location"), first_inhibitor_location_prop ("First Inhibitor Destroy Location"), first_scuttler_location_prop ("First Voidborn Scuttler Spawn Location"), inhibitor_respawn_prop ("Inhibitor Respawn Occur"), last_killed_role_prop ("Last Killed Champion Role"), last_killed_role_baron_prop ("Last Killed Champion Role upon Slaying the First Baron"), group_winner_prop ("Group Alpha Winner" / "Group Omega Winner"), summoner_spells_prop ("Blue Side Support Role Brought Summoner Skills"), role_champion_used_prop ("$T1/$T2 <Role> Role Champion Used" matched via is_mapped_i18n_template), both_teams_first_2_towers ("Both Team Destroyed First 2 Tower"), both_teams_first_2_dragons ("Both Team Killed First 2 Dragon"), both_teams_rift_herald ("Both Team Kills the Rift Herald"), first_blood_role_prop (Which Role to Draw First Blood / Which Role Will be Killed First), first_blood_assists_prop (First Blood Total Assists), and triple_kill_occur (TRIPLE KILL! Occur). diagnostics_meta.py excludes AoV ("storm dragon") and Wild Rift ("within 5 minutes 30 seconds") strings from unmapped_i18n_lol_templates.
   - Champion & Tournament Special Slugs: most_picked_champion, most_banned_champion, champion_pick_ou, champion_ban_ou, unique_champions_ou, and outright_winner.

## Stake Limits, Bet Placement, Auto-Bet Locks & Steam Classification

### Exact Stake Limit Formula (34 K to 3333 K)
Raybet stores bet_limit in RMB/CNY units while VND(K) uses exrate = 0.30. calc_stake_limits_k computes min_stake_k = ceil(bet_limit[0] / exrate) = 34 K and base_max_k = floor(bet_limit[1] / exrate) = 3333 K (6666 K for [10, 2000]), bounded further by high-odds and account limits.

### POST /v2/order Wire Schema & 1-Click Guardrails (backend/providers/raybet/bettor.py)
RaybetBettor.place_bet enforces dry_run = True and allow_live_execution = False by default, raising LiveExecutionDisabledError if live execution is locked, and re-verifying live /v2/odds suspension, integer stake bounds, and max_odds_drift_pct before submitting application/x-www-form-urlencoded POST /v2/order.

### Auto-Bet Outright & Split-Reliability Locks (backend/autobet/engine.py)
1. Outright Capital-Lock Prevention: Tournament outrights freeze capital for weeks or months, starving daily bankroll turnover and exposing Auto-Bet to long-horizon variance. Auto-Bet explicitly skips any signal where bo_format == "OUTRIGHT", round_label == "Chung cuộc", or market_type starts with "outright" (outcome="skipped", reason_vi="Bỏ qua kèo Chung cuộc/Đặc biệt giải đấu trong Auto-Bet để bảo toàn vòng quay vốn ngày").
2. Split Reliability Lock: Lock 3 evaluates min(match_rec.data_reliability, pred.data_reliability) when match_rec is present so early-tournament prop signals governed by prop_reliability cannot bypass reliability gates via high domestic match_rec.data_reliability.

### Sharp Steam vs Public Brand Drift (backend/scheduler/steam_detector.py)
Public fan money routinely drifts odds down on marquee brands (T1, G2, BLG, Gen.G, TES, HLE, DK, FNC, WBG, JDG, KC) close to match start, creating "Brand Tax" without sharp information. SteamAlert includes movement_classification ("sharp_steam" vs "public_brand_drift"):
- public_brand_drift: Gradual favorite probability drift (0 < delta_prob_pct < 6.5 over window_min >= 20) backing a marquee brand team; surfaced in SteamMarketSummary.user_context_tag with a Vietnamese Brand-Tax label so operators do not chase stale public money.
- sharp_steam: Rapid or large price jumps (>= 6.5%), underdog steam, or adverse movement against a marquee favorite.

### Read-Only Automatic Settlement Lookup (backend/providers/raybet/settlement.py, backend/providers/raybet/results.py)
fetch_bet_settlements resolves pending bets read-only via GET /v2/order (status 1/4, computing effective settled_odds for Asian .25/.75 half-wins) and finished/in-series GET /v2/odds with multi-day date-hinted match_type=4 fallback (fetch_raw_matches_with_finished_fallback, preserving pre-match executed_odds for Dry-Run bets). On Raybet /v2/odds, unplayed maps in a finished series (e.g., R4/R5 in a 3-0 BO5 or R3 in a 2-0 BO3) remain at status=4, win=-1 instead of transitioning to status=5/99 (while status=4 also marks closed lines during pre-match/live). resolve_selection_outcome and compute_played_rounds in backend/providers/raybet/results.py are the single authoritative mappers shared by result sync, match_result_service.apply_match_result (backfilling pruned unplayed map selections), and bet settlement: they only void an unsettled map selection when match.status == 3 (FINISHED) and the selection's map index strictly exceeds max(non-zero round_scores, home_score + away_score, max decided odds match_stage) (never voiding closed lines on pre-match/live, played maps, or explicit non-round stages).
