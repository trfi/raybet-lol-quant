use axum::extract::{Path, State};
use axum::Json;

use crate::db::queries::{
    build_response_meta, query_champions_meta, query_game_by_id, query_games, query_leagues,
    query_patches, query_player_champion_pool, query_player_form, query_search, query_team_games,
    query_team_h2h, query_team_summary, query_teams_directory,
};
use crate::error::{ApiError, ErrorEnvelope};
use crate::models::{
    ApiQuery, ApiResponse, ChampionsMetaQuery, ChampionsMetaResponseDto, GameDetailDto,
    GamesFilterQuery, LeagueSummaryDto, PatchSummaryDto, PlayerChampionPoolDto,
    PlayerChampionPoolQuery, PlayerFormDto, PlayerFormQuery, SearchHitDto, SearchQuery,
    TeamDirectoryEntryDto, TeamGamesQuery, TeamH2hDto, TeamH2hQuery, TeamSummaryDto,
    TeamSummaryQuery, TeamsListQuery,
};
use crate::routes::AppState;

#[utoipa::path(
    get,
    path = "/api/v1/lol/search",
    tag = "Discovery",
    params(
        ("q" = String, Query, description = "Search string (name or acronym)"),
        ("type" = Option<String>, Query, description = "Comma-separated or repeated entity types: team,player,league,champion"),
        ("limit" = Option<usize>, Query, description = "Maximum hits (default 15, cap 100)")
    ),
    responses(
        (status = 200, description = "Ranked entity matches", body = ApiResponse<Vec<SearchHitDto>>),
        (status = 400, description = "Invalid query", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn search_entities(
    State(state): State<AppState>,
    ApiQuery(query): ApiQuery<SearchQuery>,
) -> Result<Json<ApiResponse<Vec<SearchHitDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let hits = query_search(&state.db, &query).await?;
    Ok(Json(ApiResponse::ok(
        hits,
        build_response_meta(&snap, false, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/leagues",
    tag = "Discovery",
    responses(
        (status = 200, description = "Leagues with years, splits, and completeness ratio", body = ApiResponse<Vec<LeagueSummaryDto>>),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn list_leagues(
    State(state): State<AppState>,
) -> Result<Json<ApiResponse<Vec<LeagueSummaryDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let leagues = query_leagues(&state.db).await?;
    Ok(Json(ApiResponse::ok(
        leagues,
        build_response_meta(&snap, false, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/patches",
    tag = "Discovery",
    responses(
        (status = 200, description = "Canonical patches with game counts and date range", body = ApiResponse<Vec<PatchSummaryDto>>),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn list_patches(
    State(state): State<AppState>,
) -> Result<Json<ApiResponse<Vec<PatchSummaryDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let patches = query_patches(&state.db).await?;
    Ok(Json(ApiResponse::ok(
        patches,
        build_response_meta(&snap, false, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/games",
    tag = "Games",
    params(
        ("league" = Option<String>, Query, description = "League filter (comma-separated allowed)"),
        ("year" = Option<i32>, Query, description = "Season year (CSV year column)"),
        ("source_year" = Option<i32>, Query, description = "Source CSV file year"),
        ("split" = Option<String>, Query, description = "Split name (case-insensitive)"),
        ("playoffs" = Option<bool>, Query, description = "Filter playoff games (true/false/1/0)"),
        ("patch" = Option<String>, Query, description = "Patch filter (accepts 16.04, 26.4, 25.S1.2)"),
        ("team" = Option<String>, Query, description = "Primary team name"),
        ("aliases" = Option<String>, Query, description = "Comma-separated or repeated team aliases (max 32)"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD (inclusive)"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD (inclusive)"),
        ("complete_only" = Option<bool>, Query, description = "Restrict to datacompleteness='complete'"),
        ("include_players" = Option<bool>, Query, description = "Attach 10 player boxscore rows (cap 200 if true, 1000 if false)"),
        ("limit" = Option<usize>, Query, description = "Page size (default 50)"),
        ("offset" = Option<usize>, Query, description = "Offset (default 0)")
    ),
    responses(
        (status = 200, description = "Paginated games list", body = ApiResponse<Vec<GameDetailDto>>),
        (status = 400, description = "Invalid query parameter", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn list_games(
    State(state): State<AppState>,
    ApiQuery(query): ApiQuery<GamesFilterQuery>,
) -> Result<Json<ApiResponse<Vec<GameDetailDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let (games, pagination) = query_games(&state.db, &query).await?;
    Ok(Json(ApiResponse::ok(
        games,
        build_response_meta(&snap, complete_only, Some(pagination)),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/games/{game_id}",
    tag = "Games",
    params(
        ("game_id" = String, Path, description = "Oracle's Elixir gameid")
    ),
    responses(
        (status = 200, description = "Full single-game boxscore with 10 players", body = ApiResponse<GameDetailDto>),
        (status = 404, description = "Game not found", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_game_detail(
    State(state): State<AppState>,
    Path(game_id): Path<String>,
) -> Result<Json<ApiResponse<GameDetailDto>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let game = query_game_by_id(&state.db, &game_id).await?;
    Ok(Json(ApiResponse::ok(
        game,
        build_response_meta(&snap, false, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/teams",
    tag = "Teams",
    params(
        ("league" = Option<String>, Query, description = "Filter by league code"),
        ("q" = Option<String>, Query, description = "Filter by name or acronym"),
        ("limit" = Option<usize>, Query, description = "Page size (default 500, cap 5000)"),
        ("offset" = Option<usize>, Query, description = "Offset (default 0)")
    ),
    responses(
        (status = 200, description = "Teams from entity_directory", body = ApiResponse<Vec<TeamDirectoryEntryDto>>),
        (status = 400, description = "Invalid query parameter", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn list_teams(
    State(state): State<AppState>,
    ApiQuery(query): ApiQuery<TeamsListQuery>,
) -> Result<Json<ApiResponse<Vec<TeamDirectoryEntryDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let (teams, pagination) = query_teams_directory(&state.db, &query).await?;
    Ok(Json(ApiResponse::ok(
        teams,
        build_response_meta(&snap, false, Some(pagination)),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/teams/{team}/games",
    tag = "Teams",
    params(
        ("team" = String, Path, description = "Team name"),
        ("aliases" = Option<String>, Query, description = "Comma-separated or repeated additional aliases (max 32 total)"),
        ("league" = Option<String>, Query, description = "League filter"),
        ("year" = Option<i32>, Query, description = "Season year"),
        ("source_year" = Option<i32>, Query, description = "Source CSV year"),
        ("split" = Option<String>, Query, description = "Split filter"),
        ("playoffs" = Option<bool>, Query, description = "Playoffs filter"),
        ("patch" = Option<String>, Query, description = "Patch filter"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD"),
        ("complete_only" = Option<bool>, Query, description = "Only complete rows"),
        ("include_players" = Option<bool>, Query, description = "Include 10 player rows (cap 200 if true, 1000 if false)"),
        ("limit" = Option<usize>, Query, description = "Page size (default 50)"),
        ("offset" = Option<usize>, Query, description = "Offset (default 0)")
    ),
    responses(
        (status = 200, description = "Games played by team", body = ApiResponse<Vec<GameDetailDto>>),
        (status = 400, description = "Invalid parameter", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_team_games(
    State(state): State<AppState>,
    Path(team): Path<String>,
    ApiQuery(query): ApiQuery<TeamGamesQuery>,
) -> Result<Json<ApiResponse<Vec<GameDetailDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let (games, pagination) = query_team_games(&state.db, &team, &query).await?;
    Ok(Json(ApiResponse::ok(
        games,
        build_response_meta(&snap, complete_only, Some(pagination)),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/teams/{team}/summary",
    tag = "Teams",
    params(
        ("team" = String, Path, description = "Team name"),
        ("aliases" = Option<String>, Query, description = "Comma-separated or repeated aliases"),
        ("league" = Option<String>, Query, description = "League filter"),
        ("year" = Option<i32>, Query, description = "Season year"),
        ("source_year" = Option<i32>, Query, description = "Source CSV year"),
        ("split" = Option<String>, Query, description = "Split filter"),
        ("playoffs" = Option<bool>, Query, description = "Playoffs filter"),
        ("patch" = Option<String>, Query, description = "Patch filter"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD"),
        ("complete_only" = Option<bool>, Query, description = "Only complete rows"),
        ("last" = Option<usize>, Query, description = "Limit aggregation to most recent N matching games (cap 500)")
    ),
    responses(
        (status = 200, description = "Unweighted SQL team summary (null if team exists but 0 games match filters)", body = ApiResponse<Option<TeamSummaryDto>>),
        (status = 404, description = "Unknown team entity", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_team_summary(
    State(state): State<AppState>,
    Path(team): Path<String>,
    ApiQuery(query): ApiQuery<TeamSummaryQuery>,
) -> Result<Json<ApiResponse<Option<TeamSummaryDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let summary = query_team_summary(&state.db, &team, &query).await?;
    Ok(Json(ApiResponse::ok(
        summary,
        build_response_meta(&snap, complete_only, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/teams/{team}/h2h/{opponent}",
    tag = "Teams",
    params(
        ("team" = String, Path, description = "Primary team name"),
        ("opponent" = String, Path, description = "Opponent team name"),
        ("team_aliases" = Option<String>, Query, description = "Comma-separated or repeated primary team aliases"),
        ("opponent_aliases" = Option<String>, Query, description = "Comma-separated or repeated opponent aliases"),
        ("league" = Option<String>, Query, description = "League filter"),
        ("year" = Option<i32>, Query, description = "Season year"),
        ("patch" = Option<String>, Query, description = "Patch filter"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD"),
        ("complete_only" = Option<bool>, Query, description = "Only complete rows"),
        ("limit" = Option<usize>, Query, description = "Max H2H games (default 30, cap 200)")
    ),
    responses(
        (status = 200, description = "Head-to-head matchup history", body = ApiResponse<TeamH2hDto>),
        (status = 400, description = "Invalid query parameter", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_team_h2h(
    State(state): State<AppState>,
    Path((team, opponent)): Path<(String, String)>,
    ApiQuery(query): ApiQuery<TeamH2hQuery>,
) -> Result<Json<ApiResponse<TeamH2hDto>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let h2h = query_team_h2h(&state.db, &team, &opponent, &query).await?;
    Ok(Json(ApiResponse::ok(
        h2h,
        build_response_meta(&snap, complete_only, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/players/{player}/form",
    tag = "Players",
    params(
        ("player" = String, Path, description = "Player name"),
        ("aliases" = Option<String>, Query, description = "Comma-separated or repeated aliases"),
        ("windows" = Option<String>, Query, description = "Comma-separated or repeated window sizes <= 50 (default 10,20,50)"),
        ("league" = Option<String>, Query, description = "League filter"),
        ("patch" = Option<String>, Query, description = "Patch filter"),
        ("position" = Option<String>, Query, description = "Role filter (TOP/JUNGLE/MID/BOT/SUPPORT)"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD"),
        ("complete_only" = Option<bool>, Query, description = "Only complete rows")
    ),
    responses(
        (status = 200, description = "Player rolling form windows with avg and std", body = ApiResponse<PlayerFormDto>),
        (status = 404, description = "Unknown player entity", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_player_form(
    State(state): State<AppState>,
    Path(player): Path<String>,
    ApiQuery(query): ApiQuery<PlayerFormQuery>,
) -> Result<Json<ApiResponse<PlayerFormDto>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let form = query_player_form(&state.db, &player, &query).await?;
    Ok(Json(ApiResponse::ok(
        form,
        build_response_meta(&snap, complete_only, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/players/{player}/champion-pool",
    tag = "Players",
    params(
        ("player" = String, Path, description = "Player name"),
        ("aliases" = Option<String>, Query, description = "Comma-separated or repeated aliases"),
        ("last" = Option<usize>, Query, description = "Recent games sample (default 30, cap 200)"),
        ("league" = Option<String>, Query, description = "League filter"),
        ("patch" = Option<String>, Query, description = "Patch filter"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD"),
        ("complete_only" = Option<bool>, Query, description = "Only complete rows")
    ),
    responses(
        (status = 200, description = "Player champion pool breakdown", body = ApiResponse<PlayerChampionPoolDto>),
        (status = 404, description = "Unknown player entity", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_player_champion_pool(
    State(state): State<AppState>,
    Path(player): Path<String>,
    ApiQuery(query): ApiQuery<PlayerChampionPoolQuery>,
) -> Result<Json<ApiResponse<PlayerChampionPoolDto>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let pool = query_player_champion_pool(&state.db, &player, &query).await?;
    Ok(Json(ApiResponse::ok(
        pool,
        build_response_meta(&snap, complete_only, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/lol/champions/meta",
    tag = "Champions",
    params(
        ("patch" = Option<String>, Query, description = "Patch filter (accepts 16.04, 26.4, 25.S1.2)"),
        ("league" = Option<String>, Query, description = "League filter (comma-separated allowed)"),
        ("split" = Option<String>, Query, description = "Split filter"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD"),
        ("complete_only" = Option<bool>, Query, description = "Only complete games"),
        ("min_games" = Option<usize>, Query, description = "Minimum presence games (default 3)"),
        ("limit" = Option<usize>, Query, description = "Max champions returned (default 50, cap 300)")
    ),
    responses(
        (status = 200, description = "Champion pick/ban/presence/win rates and role breakdown", body = ApiResponse<ChampionsMetaResponseDto>),
        (status = 400, description = "Invalid query parameter", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_champions_meta(
    State(state): State<AppState>,
    ApiQuery(query): ApiQuery<ChampionsMetaQuery>,
) -> Result<Json<ApiResponse<ChampionsMetaResponseDto>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let meta = query_champions_meta(&state.db, &query).await?;
    Ok(Json(ApiResponse::ok(
        meta,
        build_response_meta(&snap, complete_only, None),
    )))
}
