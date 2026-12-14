use axum::extract::State;
use axum::Json;

use crate::db::queries::{
    build_response_meta, query_raybet_backtest_games, query_raybet_match_bundle,
};
use crate::error::{ApiError, ErrorEnvelope};
use crate::models::{
    ApiJson, ApiQuery, ApiResponse, RaybetBacktestGamesQuery, RaybetGameRecordDto,
    RaybetMatchBundleRequest, RaybetMatchBundleResponse,
};
use crate::routes::AppState;

#[utoipa::path(
    post,
    path = "/api/v1/raybet/match-bundle",
    tag = "Raybet Fast-Path",
    request_body = RaybetMatchBundleRequest,
    responses(
        (status = 200, description = "Single round-trip match context bundle for Raybet LolStatsService", body = ApiResponse<RaybetMatchBundleResponse>),
        (status = 400, description = "Invalid request body", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn post_raybet_match_bundle(
    State(state): State<AppState>,
    ApiJson(req): ApiJson<RaybetMatchBundleRequest>,
) -> Result<Json<ApiResponse<RaybetMatchBundleResponse>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let bundle = query_raybet_match_bundle(&state.db, &req, snap.data_as_of.clone()).await?;
    Ok(Json(ApiResponse::ok(
        bundle,
        build_response_meta(&snap, false, None),
    )))
}

#[utoipa::path(
    get,
    path = "/api/v1/raybet/backtest-games",
    tag = "Raybet Fast-Path",
    params(
        ("leagues" = Option<String>, Query, description = "Comma-separated or repeated league codes"),
        ("from" = Option<String>, Query, description = "Start date YYYY-MM-DD (inclusive)"),
        ("to" = Option<String>, Query, description = "End date YYYY-MM-DD (inclusive)"),
        ("complete_only" = Option<bool>, Query, description = "Restrict to datacompleteness='complete'"),
        ("include_players" = Option<bool>, Query, description = "Include 10 player rows (default false)"),
        ("limit" = Option<usize>, Query, description = "Batch size (default 500, cap 2000)"),
        ("cursor_date" = Option<String>, Query, description = "Cursor date_utc from previous page meta.pagination.next_cursor_date"),
        ("cursor_game_id" = Option<String>, Query, description = "Cursor game_id from previous page meta.pagination.next_cursor_game_id")
    ),
    responses(
        (status = 200, description = "Cursor-paginated RaybetGameRecordDto stream for backtesting", body = ApiResponse<Vec<RaybetGameRecordDto>>),
        (status = 400, description = "Invalid query or cursor parameter", body = ErrorEnvelope),
        (status = 503, description = "Database warming up", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_raybet_backtest_games(
    State(state): State<AppState>,
    ApiQuery(query): ApiQuery<RaybetBacktestGamesQuery>,
) -> Result<Json<ApiResponse<Vec<RaybetGameRecordDto>>>, ApiError> {
    let snap = state.db.ensure_ready()?;
    let complete_only = query.complete_only.unwrap_or(false);
    let (games, pagination) = query_raybet_backtest_games(&state.db, &query).await?;
    Ok(Json(ApiResponse::ok(
        games,
        build_response_meta(&snap, complete_only, Some(pagination)),
    )))
}
