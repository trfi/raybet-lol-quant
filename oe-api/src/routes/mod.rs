pub mod lol;
pub mod raybet;
pub mod system;

use std::sync::Arc;

use axum::extract::DefaultBodyLimit;
use axum::http::{Method, StatusCode, Uri};
use axum::middleware;
use axum::routing::{get, post};
use axum::{Json, Router};
use tower_http::compression::CompressionLayer;
use tower_http::cors::CorsLayer;
use tower_http::trace::TraceLayer;
use utoipa::openapi::security::{ApiKey, ApiKeyValue, SecurityScheme};
use utoipa::{Modify, OpenApi};
use utoipa_scalar::{Scalar, Servable};

use crate::auth::standard_api_auth_middleware;
use crate::config::Config;
use crate::db::Db;
use crate::error::{ApiError, ErrorDetail, ErrorEnvelope, ErrorKind};
use crate::models::{
    AiEndpointSpec, AiEndpointsManifest, AiParamSpec, AiSemanticsDoc, ApiResponse,
    ChampionMetaEntryDto, ChampionRoleBreakdownDto, ChampionsMetaResponseDto, GameDetailDto,
    H2hGameEntryDto, HealthResponse, ImportSyncResponseDto, LeagueSummaryDto, MetricStatsDto,
    PaginationMeta, PatchChampionPriorEntryDto, PatchChampionPriorsDto, PatchSummaryDto,
    PlayerChampionEntryDto, PlayerChampionPoolDto, PlayerFormDto, PlayerFormWindowDto,
    PlayerGameStatDto, RaybetGameRecordDto, RaybetMatchBundleRequest, RaybetMatchBundleResponse,
    RaybetPlayerStatDto, ResponseMeta, SearchHitDto, SyncFileRecordDto, SyncRunRecordDto,
    SyncStatusDto, TeamDirectoryEntryDto, TeamH2hDto, TeamRatingSummaryDto, TeamSummaryDto,
    TriggerSyncRequest, TriggerSyncResponseDto,
};
use crate::sync::SyncController;

pub const DEFAULT_JSON_BODY_LIMIT_BYTES: usize = 64 * 1024;
pub const MAX_IMPORT_BODY_LIMIT_BYTES: usize = 250 * 1024 * 1024;

#[derive(Clone)]
pub struct AppState {
    pub config: Arc<Config>,
    pub db: Db,
    pub sync: Arc<SyncController>,
}

struct SecurityAddon;

impl Modify for SecurityAddon {
    fn modify(&self, openapi: &mut utoipa::openapi::OpenApi) {
        let components = openapi.components.get_or_insert_with(Default::default);
        components.add_security_scheme(
            "api_key",
            SecurityScheme::ApiKey(ApiKey::Header(ApiKeyValue::new("X-API-Key"))),
        );
        components.add_security_scheme(
            "admin_api_key",
            SecurityScheme::ApiKey(ApiKey::Header(ApiKeyValue::new("X-API-Key"))),
        );
    }
}

#[derive(OpenApi)]
#[openapi(
    info(
        title = "Oracle's Elixir Fast API (oe-api)",
        version = "0.1.0",
        description = "High-performance Rust + SQLite WAL API for Oracle's Elixir League of Legends esports data, Raybet Fast-Path match bundles, and REST analytics."
    ),
    modifiers(&SecurityAddon),
    paths(
        system::get_health,
        system::get_sync_status,
        system::post_sync_trigger,
        system::post_sync_import,
        lol::search_entities,
        lol::list_leagues,
        lol::list_patches,
        lol::list_games,
        lol::get_game_detail,
        lol::list_teams,
        lol::get_team_games,
        lol::get_team_summary,
        lol::get_team_h2h,
        lol::get_player_form,
        lol::get_player_champion_pool,
        lol::get_champions_meta,
        raybet::post_raybet_match_bundle,
        raybet::get_raybet_backtest_games,
    ),
    components(schemas(
        ErrorKind,
        ErrorDetail,
        ErrorEnvelope,
        PaginationMeta,
        ResponseMeta,
        HealthResponse,
        SyncFileRecordDto,
        SyncRunRecordDto,
        SyncStatusDto,
        TriggerSyncRequest,
        TriggerSyncResponseDto,
        ImportSyncResponseDto,
        AiParamSpec,
        AiEndpointSpec,
        AiSemanticsDoc,
        AiEndpointsManifest,
        SearchHitDto,
        LeagueSummaryDto,
        PatchSummaryDto,
        PlayerGameStatDto,
        GameDetailDto,
        TeamDirectoryEntryDto,
        TeamSummaryDto,
        H2hGameEntryDto,
        TeamH2hDto,
        MetricStatsDto,
        PlayerFormWindowDto,
        PlayerFormDto,
        PlayerChampionEntryDto,
        PlayerChampionPoolDto,
        ChampionRoleBreakdownDto,
        ChampionMetaEntryDto,
        ChampionsMetaResponseDto,
        RaybetPlayerStatDto,
        RaybetGameRecordDto,
        TeamRatingSummaryDto,
        PatchChampionPriorEntryDto,
        PatchChampionPriorsDto,
        RaybetMatchBundleRequest,
        RaybetMatchBundleResponse,
        ApiResponse<SyncStatusDto>,
        ApiResponse<TriggerSyncResponseDto>,
        ApiResponse<ImportSyncResponseDto>,
        ApiResponse<Vec<SearchHitDto>>,
        ApiResponse<Vec<LeagueSummaryDto>>,
        ApiResponse<Vec<PatchSummaryDto>>,
        ApiResponse<Vec<GameDetailDto>>,
        ApiResponse<GameDetailDto>,
        ApiResponse<Vec<TeamDirectoryEntryDto>>,
        ApiResponse<Option<TeamSummaryDto>>,
        ApiResponse<TeamH2hDto>,
        ApiResponse<PlayerFormDto>,
        ApiResponse<PlayerChampionPoolDto>,
        ApiResponse<ChampionsMetaResponseDto>,
        ApiResponse<RaybetMatchBundleResponse>,
        ApiResponse<Vec<RaybetGameRecordDto>>,
    )),
    tags(
        (name = "System & Sync", description = "Health snapshot, sync status, manual trigger, and CSV/gzip import"),
        (name = "Discovery", description = "Entity search, leagues, and canonical patches"),
        (name = "Games", description = "Filtered games list and single-game full boxscore"),
        (name = "Teams", description = "Team directory, games, unweighted SQL summary, and H2H history"),
        (name = "Players", description = "Rolling player form (avg + std) and champion pool"),
        (name = "Champions", description = "Draft pick/ban/presence/win rates and role breakdown"),
        (name = "Raybet Fast-Path", description = "1-round-trip match bundle and cursor-paginated backtest stream"),
    )
)]
pub struct ApiDoc;

pub fn build_router(state: AppState) -> Router {
    let openapi = ApiDoc::openapi();
    let openapi_json = Arc::new(
        serde_json::to_value(&openapi).expect("OpenAPI spec serialization should never fail"),
    );

    let standard_api_routes = Router::new()
        .route("/api/v1/sync/status", get(system::get_sync_status))
        .route("/api/v1/lol/search", get(lol::search_entities))
        .route("/api/v1/lol/leagues", get(lol::list_leagues))
        .route("/api/v1/lol/patches", get(lol::list_patches))
        .route("/api/v1/lol/games", get(lol::list_games))
        .route("/api/v1/lol/games/{game_id}", get(lol::get_game_detail))
        .route("/api/v1/lol/teams", get(lol::list_teams))
        .route("/api/v1/lol/teams/{team}/games", get(lol::get_team_games))
        .route(
            "/api/v1/lol/teams/{team}/summary",
            get(lol::get_team_summary),
        )
        .route(
            "/api/v1/lol/teams/{team}/h2h/{opponent}",
            get(lol::get_team_h2h),
        )
        .route(
            "/api/v1/lol/players/{player}/form",
            get(lol::get_player_form),
        )
        .route(
            "/api/v1/lol/players/{player}/champion-pool",
            get(lol::get_player_champion_pool),
        )
        .route("/api/v1/lol/champions/meta", get(lol::get_champions_meta))
        .route(
            "/api/v1/raybet/match-bundle",
            post(raybet::post_raybet_match_bundle),
        )
        .route(
            "/api/v1/raybet/backtest-games",
            get(raybet::get_raybet_backtest_games),
        )
        .layer(DefaultBodyLimit::max(DEFAULT_JSON_BODY_LIMIT_BYTES))
        .layer(middleware::from_fn_with_state(
            Arc::clone(&state.config),
            standard_api_auth_middleware,
        ));

    let admin_trigger_route = Router::new()
        .route("/api/v1/sync/trigger", post(system::post_sync_trigger))
        .layer(DefaultBodyLimit::max(DEFAULT_JSON_BODY_LIMIT_BYTES));

    let admin_import_route = Router::new()
        .route("/api/v1/sync/import", post(system::post_sync_import))
        .layer(DefaultBodyLimit::max(MAX_IMPORT_BODY_LIMIT_BYTES));

    let openapi_route = Router::new().route(
        "/openapi.json",
        get({
            let spec = Arc::clone(&openapi_json);
            move || {
                let spec = Arc::clone(&spec);
                async move { Json((*spec).clone()) }
            }
        }),
    );

    Router::new()
        .route("/health", get(system::get_health))
        .route("/ai/endpoints.json", get(get_ai_endpoints_manifest))
        .merge(openapi_route)
        .merge(Scalar::with_url("/docs", openapi))
        .merge(standard_api_routes)
        .merge(admin_trigger_route)
        .merge(admin_import_route)
        .fallback(fallback_not_found)
        .method_not_allowed_fallback(fallback_method_not_allowed)
        .with_state(state)
        .layer(CompressionLayer::new())
        .layer(CorsLayer::permissive())
        .layer(TraceLayer::new_for_http())
}

async fn fallback_not_found(uri: Uri) -> ApiError {
    ApiError::not_found(
        "ROUTE_NOT_FOUND",
        format!("No route matched '{}'.", uri.path()),
    )
}

async fn fallback_method_not_allowed(method: Method, uri: Uri) -> ApiError {
    ApiError::new(
        StatusCode::METHOD_NOT_ALLOWED,
        ErrorKind::BadRequest,
        "METHOD_NOT_ALLOWED",
        format!("HTTP method {method} is not allowed for '{}'.", uri.path()),
    )
}

async fn get_ai_endpoints_manifest() -> Json<AiEndpointsManifest> {
    Json(build_ai_manifest())
}

fn p(name: &str, location: &str, required: bool, param_type: &str, description: &str) -> AiParamSpec {
    AiParamSpec {
        name: name.to_string(),
        location: location.to_string(),
        required,
        param_type: param_type.to_string(),
        description: description.to_string(),
    }
}

pub fn build_ai_manifest() -> AiEndpointsManifest {
    AiEndpointsManifest {
        service: "oe-api".to_string(),
        version: env!("CARGO_PKG_VERSION").to_string(),
        openapi_url: "/openapi.json".to_string(),
        docs_url: "/docs".to_string(),
        auth_header: "X-API-Key".to_string(),
        semantics: AiSemanticsDoc {
            datacompleteness: "Oracle's Elixir games are either 'complete' (full Riot API timeline including @10/@15 early stats) or 'partial' (scoreboard/draft present, early stats & some objectives NULL; e.g. LPL 2025). By default endpoints include both; pass complete_only=true to restrict to complete rows. SQL NULL is preserved on nullable objectives such as atakhans (removed mid-2026).".to_string(),
            unweighted_sql_averages: "Team summary (/api/v1/lol/teams/{team}/summary) computes unweighted game-level SQL AVG() over matching rows in team_game_stats (NULLs ignored per column; early_stats_sample_games reports non-null early checkpoint coverage). Time/patch decay weighting belongs to downstream consumers like Raybet.".to_string(),
            patch_normalization: "All stored patch_prefix values and incoming ?patch= filters normalize Season-Major 15..24 by adding +10 to Year-Major and stripping leading minor zeros (e.g. '16.04', '26.04', and '26.4' all resolve to '26.4'; '25.S1.2' resolves to '25.2').".to_string(),
            entity_normalization: "Names normalize via lowercase -> đ->d -> Unicode NFD mark stripping -> strip parenthesized tags -> ASCII alnum collapse, with NFKC Unicode fallback when ASCII result is empty (preserving CJK/Greek names). Multi-alias queries accept comma-separated or repeated query params (up to 32 aliases).".to_string(),
            warming_up_503: "During initial cold-start sync when games_total == 0, GET /health returns HTTP 200 { status: 'warming_up', ready: false }, while all /api/v1/lol/* and /api/v1/raybet/* data endpoints return HTTP 503 with error.code='WARMING_UP' and Retry-After: 15.".to_string(),
        },
        endpoints: vec![
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/health".to_string(),
                auth: "public".to_string(),
                summary: "Zero-DB-lock liveness and readiness snapshot from ArcSwap".to_string(),
                params: vec![],
                hard_caps: None,
                notes: Some("Returns flat JSON without envelope.".to_string()),
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/sync/status".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Per-source_year sync_files metadata, sync mode, and last 10 sync_runs".to_string(),
                params: vec![],
                hard_caps: None,
                notes: Some("Available even while ready == false (warming_up).".to_string()),
            },
            AiEndpointSpec {
                method: "POST".to_string(),
                path: "/api/v1/sync/trigger".to_string(),
                auth: "admin_fail_closed".to_string(),
                summary: "Trigger background Google Drive sync (202 Accepted)".to_string(),
                params: vec![
                    p("years", "body", false, "integer[]", "Optional explicit list of source years (2014..=2100)"),
                    p("force", "body", false, "boolean", "Bypass checksum/row-drop guard (requires OE_ADMIN_API_KEY)"),
                ],
                hard_caps: Some("64 KB body limit; single-flight 409; 60s manual cooldown 429 + Retry-After".to_string()),
                notes: Some("Fail-closed 403 ADMIN_DISABLED unless OE_ADMIN_API_KEY is set or OE_ALLOW_OPEN_ADMIN=true.".to_string()),
            },
            AiEndpointSpec {
                method: "POST".to_string(),
                path: "/api/v1/sync/import".to_string(),
                auth: "admin_fail_closed".to_string(),
                summary: "Stream upload an Oracle's Elixir CSV or gzip CSV for a source_year".to_string(),
                params: vec![
                    p("year", "query", true, "integer", "Source CSV year (2014..=2100)"),
                    p("force", "query", false, "boolean", "Bypass row-drop guard (requires OE_ADMIN_API_KEY)"),
                ],
                hard_caps: Some("250 MiB stream limit; HTML poisoning rejected unconditionally".to_string()),
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/search".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Ranked entity search across teams, players, leagues, and champions".to_string(),
                params: vec![
                    p("q", "query", true, "string", "Name or acronym query"),
                    p("type", "query", false, "string[]", "Comma-separated or repeated: team,player,league,champion"),
                    p("limit", "query", false, "integer", "Max results (default 15, cap 100)"),
                ],
                hard_caps: Some("limit <= 100".to_string()),
                notes: Some("Scores: exact 1.0 > acronym 0.92 > prefix 0.85 > substring 0.72.".to_string()),
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/leagues".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "List leagues with years, splits, games_count, latest_date_utc, complete_ratio".to_string(),
                params: vec![],
                hard_caps: None,
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/patches".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "List canonical patches with representative patch_raw, game counts, and date span".to_string(),
                params: vec![],
                hard_caps: None,
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/games".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Filtered paginated games list with optional 10-player boxscores".to_string(),
                params: vec![
                    p("league", "query", false, "string", "League code(s)"),
                    p("year", "query", false, "integer", "Season year"),
                    p("source_year", "query", false, "integer", "CSV source year"),
                    p("split", "query", false, "string", "Split name"),
                    p("playoffs", "query", false, "boolean", "Playoff flag"),
                    p("patch", "query", false, "string", "Patch (canonicalized)"),
                    p("team", "query", false, "string", "Primary team"),
                    p("aliases", "query", false, "string[]", "Comma-separated or repeated aliases"),
                    p("from", "query", false, "string", "YYYY-MM-DD inclusive"),
                    p("to", "query", false, "string", "YYYY-MM-DD inclusive"),
                    p("complete_only", "query", false, "boolean", "Only complete games"),
                    p("include_players", "query", false, "boolean", "Attach player stats (default false)"),
                    p("limit", "query", false, "integer", "Page size (default 50)"),
                    p("offset", "query", false, "integer", "Offset (default 0)"),
                ],
                hard_caps: Some("limit <= 200 when include_players=true, <= 1000 when false; aliases <= 32".to_string()),
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/games/{game_id}".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Single game full boxscore including draft, objectives, early @10/@15, and 10 players".to_string(),
                params: vec![p("game_id", "path", true, "string", "Oracle's Elixir gameid")],
                hard_caps: None,
                notes: Some("Preserves true SQL NULL on optional objectives such as atakhans and partial early stats.".to_string()),
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/teams".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "List known teams from entity_directory".to_string(),
                params: vec![
                    p("league", "query", false, "string", "League filter"),
                    p("q", "query", false, "string", "Name/acronym filter"),
                    p("limit", "query", false, "integer", "Page size (default 500, cap 5000)"),
                    p("offset", "query", false, "integer", "Offset"),
                ],
                hard_caps: Some("limit <= 5000".to_string()),
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/teams/{team}/games".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Recent games for a team and optional aliases".to_string(),
                params: vec![
                    p("team", "path", true, "string", "Team name"),
                    p("aliases", "query", false, "string[]", "Comma-separated or repeated aliases"),
                    p("include_players", "query", false, "boolean", "Include player stats"),
                    p("limit", "query", false, "integer", "Page size"),
                    p("offset", "query", false, "integer", "Offset"),
                ],
                hard_caps: Some("limit <= 200 when include_players=true, <= 1000 when false; aliases <= 32".to_string()),
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/teams/{team}/summary".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Unweighted SQL team summary across win rate, side splits, first objectives, objectives, early @10/@15, ahead@15/comeback@15, and Global Glicko-2 rating".to_string(),
                params: vec![
                    p("team", "path", true, "string", "Team name"),
                    p("aliases", "query", false, "string[]", "Comma-separated or repeated aliases"),
                    p("league", "query", false, "string", "League filter"),
                    p("patch", "query", false, "string", "Patch filter"),
                    p("from", "query", false, "string", "YYYY-MM-DD"),
                    p("to", "query", false, "string", "YYYY-MM-DD"),
                    p("complete_only", "query", false, "boolean", "Only complete games"),
                    p("last", "query", false, "integer", "Most recent N games (cap 500)"),
                ],
                hard_caps: Some("last <= 500; aliases <= 32".to_string()),
                notes: Some("Returns 404 unknown_entity if team is not in entity_directory; returns 200 data:null if team exists but 0 games match filters.".to_string()),
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/teams/{team}/h2h/{opponent}".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Head-to-head matchup history between two teams".to_string(),
                params: vec![
                    p("team", "path", true, "string", "Primary team"),
                    p("opponent", "path", true, "string", "Opponent team"),
                    p("team_aliases", "query", false, "string[]", "Primary team aliases"),
                    p("opponent_aliases", "query", false, "string[]", "Opponent aliases"),
                    p("limit", "query", false, "integer", "Max games (default 30, cap 200)"),
                ],
                hard_caps: Some("limit <= 200; aliases <= 32 per side".to_string()),
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/players/{player}/form".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Rolling player form metrics (avg + std) over windows <= 50".to_string(),
                params: vec![
                    p("player", "path", true, "string", "Player name"),
                    p("aliases", "query", false, "string[]", "Player aliases"),
                    p("windows", "query", false, "integer[]", "Comma-separated or repeated windows (default 10,20,50; max 50)"),
                    p("league", "query", false, "string", "League filter"),
                    p("patch", "query", false, "string", "Patch filter"),
                ],
                hard_caps: Some("max window <= 50".to_string()),
                notes: Some("Returns 404 unknown_entity if player is not in entity_directory.".to_string()),
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/players/{player}/champion-pool".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Player recent champion pool with WR, KDA, CS/m, DPM, GD@15".to_string(),
                params: vec![
                    p("player", "path", true, "string", "Player name"),
                    p("last", "query", false, "integer", "Recent games window (default 30, cap 200)"),
                    p("league", "query", false, "string", "League filter"),
                    p("patch", "query", false, "string", "Patch filter"),
                ],
                hard_caps: Some("last <= 200".to_string()),
                notes: None,
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/lol/champions/meta".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Draft pick/ban/presence/win rates and role breakdown using covering index game_drafts".to_string(),
                params: vec![
                    p("patch", "query", false, "string", "Canonical patch filter"),
                    p("league", "query", false, "string", "League filter"),
                    p("split", "query", false, "string", "Split filter"),
                    p("from", "query", false, "string", "YYYY-MM-DD"),
                    p("to", "query", false, "string", "YYYY-MM-DD"),
                    p("min_games", "query", false, "integer", "Minimum presence games (default 3)"),
                    p("limit", "query", false, "integer", "Max champions (default 50, cap 300)"),
                ],
                hard_caps: Some("limit <= 300".to_string()),
                notes: Some("Counts use COUNT(DISTINCT game_id) per action to prevent double-ban inflation.".to_string()),
            },
            AiEndpointSpec {
                method: "POST".to_string(),
                path: "/api/v1/raybet/match-bundle".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "1-round-trip Raybet match context bundle (team_a_games, team_b_games, tournament_games, resolved_patch, raw-count patch_champion_priors, and Global Glicko-2 team_a_rating/team_b_rating)".to_string(),
                params: vec![
                    p("team_a_aliases", "body", false, "string[]", "Team A aliases (empty allowed for OUTRIGHT)"),
                    p("team_b_aliases", "body", false, "string[]", "Team B aliases (empty allowed for OUTRIGHT)"),
                    p("league_codes", "body", false, "string[]", "Mapped OE league codes"),
                    p("tournament_lookback_days", "body", false, "integer", "Lookback window applied ONLY to tournament_games (default 180)"),
                    p("limit_per_team", "body", false, "integer", "Max games per team (default 60, cap 200)"),
                    p("tournament_limit", "body", false, "integer", "Max tournament games (default 160, cap 300)"),
                ],
                hard_caps: Some("limit_per_team <= 200; tournament_limit <= 300; aliases <= 32; 64 KB body".to_string()),
                notes: Some("players=[] on tournament_games; raw counts on patch_champion_priors keep Beta-Binomial math in Python.".to_string()),
            },
            AiEndpointSpec {
                method: "GET".to_string(),
                path: "/api/v1/raybet/backtest-games".to_string(),
                auth: "api_key_optional".to_string(),
                summary: "Cursor-paginated RaybetGameRecordDto stream (including extended objective and @10/@15 fields) for backtesting".to_string(),
                params: vec![
                    p("leagues", "query", false, "string[]", "Comma-separated or repeated league codes"),
                    p("from", "query", false, "string", "YYYY-MM-DD"),
                    p("to", "query", false, "string", "YYYY-MM-DD"),
                    p("complete_only", "query", false, "boolean", "Only complete games"),
                    p("include_players", "query", false, "boolean", "Include player stats (default false)"),
                    p("limit", "query", false, "integer", "Page size (default 500, cap 2000)"),
                    p("cursor_date", "query", false, "string", "Cursor date_utc"),
                    p("cursor_game_id", "query", false, "string", "Cursor game_id"),
                ],
                hard_caps: Some("limit <= 2000".to_string()),
                notes: Some("Uses tuple cursor (date_utc, game_id) descending via idx_games_date.".to_string()),
            },
        ],
    }
}
