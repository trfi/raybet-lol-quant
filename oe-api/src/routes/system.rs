use axum::body::Body;
use axum::extract::{FromRequestParts, State};
use axum::http::header::{CONTENT_ENCODING, CONTENT_TYPE};
use axum::http::request::Parts;
use axum::http::{HeaderMap, StatusCode};
use axum::Json;

use crate::auth::{verify_admin_access, AdminAuthOutcome};
use crate::db::queries::{build_response_meta, query_sync_files_and_runs};
use crate::error::{ApiError, ErrorEnvelope};
use crate::models::{
    ApiQuery, ApiResponse, HealthResponse, ImportSyncQuery, ImportSyncResponseDto,
    OptionalApiJson, SyncStatusDto, TriggerSyncRequest, TriggerSyncResponseDto,
};
use crate::routes::AppState;
use crate::sync::TriggerRequest;

pub struct AdminAuth(pub AdminAuthOutcome);

impl FromRequestParts<AppState> for AdminAuth {
    type Rejection = ApiError;

    async fn from_request_parts(
        parts: &mut Parts,
        state: &AppState,
    ) -> Result<Self, Self::Rejection> {
        let outcome = verify_admin_access(&state.config, &parts.headers)?;
        Ok(Self(outcome))
    }
}

#[utoipa::path(
    get,
    path = "/health",
    tag = "System & Sync",
    responses(
        (status = 200, description = "Zero-DB-lock health snapshot from ArcSwap", body = HealthResponse)
    )
)]
pub async fn get_health(State(state): State<AppState>) -> Json<HealthResponse> {
    let snap = state.db.health_snapshot();
    Json(HealthResponse {
        status: snap.status.clone(),
        ready: snap.ready,
        games_total: snap.games_total.max(0) as u64,
        data_as_of: snap.data_as_of.clone(),
        last_synced_at: snap.last_synced_at.clone(),
        sync_version: snap.sync_version,
        last_error: snap.last_error.clone(),
    })
}

#[utoipa::path(
    get,
    path = "/api/v1/sync/status",
    tag = "System & Sync",
    responses(
        (status = 200, description = "Per-year synced files and recent sync runs", body = ApiResponse<SyncStatusDto>),
        (status = 401, description = "Missing or invalid API key", body = ErrorEnvelope)
    ),
    security(("api_key" = []))
)]
pub async fn get_sync_status(
    State(state): State<AppState>,
) -> Result<Json<ApiResponse<SyncStatusDto>>, ApiError> {
    let snap = state.db.health_snapshot();
    let (files, recent_runs) = query_sync_files_and_runs(&state.db).await?;
    let dto = SyncStatusDto {
        ready: snap.ready,
        status: snap.status.clone(),
        sync_mode: state.sync.current_sync_mode().to_string(),
        sync_years_policy: state.config.sync_years.to_string(),
        poll_interval_sec: state.sync.effective_poll_interval().as_secs(),
        is_running: state.sync.is_running(),
        files,
        recent_runs,
    };
    Ok(Json(ApiResponse::ok(
        dto,
        build_response_meta(&snap, false, None),
    )))
}

#[utoipa::path(
    post,
    path = "/api/v1/sync/trigger",
    tag = "System & Sync",
    request_body = TriggerSyncRequest,
    responses(
        (status = 202, description = "Background sync triggered", body = ApiResponse<TriggerSyncResponseDto>),
        (status = 400, description = "Invalid body or years list", body = ErrorEnvelope),
        (status = 401, description = "Missing or invalid admin API key", body = ErrorEnvelope),
        (status = 403, description = "Admin disabled (fail-closed) or force requires admin key", body = ErrorEnvelope),
        (status = 409, description = "Sync already running (single-flight)", body = ErrorEnvelope),
        (status = 429, description = "Manual trigger cooldown active", body = ErrorEnvelope)
    ),
    security(("admin_api_key" = []))
)]
pub async fn post_sync_trigger(
    State(state): State<AppState>,
    AdminAuth(auth): AdminAuth,
    OptionalApiJson(body): OptionalApiJson<TriggerSyncRequest>,
) -> Result<(StatusCode, Json<ApiResponse<TriggerSyncResponseDto>>), ApiError> {
    auth.require_for_force(body.force)?;

    let accepted = state
        .sync
        .trigger_manual(TriggerRequest {
            years: body.years,
            force: body.force,
        })
        .await?;

    let snap = state.db.health_snapshot();
    let dto = TriggerSyncResponseDto {
        accepted: accepted.accepted,
        message: accepted.message,
        years: accepted.years,
        force: accepted.force,
    };
    Ok((
        StatusCode::ACCEPTED,
        Json(ApiResponse::ok(
            dto,
            build_response_meta(&snap, false, None),
        )),
    ))
}

#[utoipa::path(
    post,
    path = "/api/v1/sync/import",
    tag = "System & Sync",
    params(
        ("year" = i32, Query, description = "Source year (2014..=2100) for the uploaded Oracle's Elixir CSV/gzip"),
        ("force" = Option<bool>, Query, description = "Bypass row-drop safety guard (requires OE_ADMIN_API_KEY)")
    ),
    responses(
        (status = 200, description = "CSV/gzip stream imported into SQLite", body = ApiResponse<ImportSyncResponseDto>),
        (status = 400, description = "Missing/invalid year or CSV validation failure", body = ErrorEnvelope),
        (status = 401, description = "Missing or invalid admin API key", body = ErrorEnvelope),
        (status = 403, description = "Admin disabled (fail-closed) or force requires admin key", body = ErrorEnvelope),
        (status = 409, description = "Sync already running (single-flight)", body = ErrorEnvelope)
    ),
    security(("admin_api_key" = []))
)]
pub async fn post_sync_import(
    State(state): State<AppState>,
    AdminAuth(auth): AdminAuth,
    ApiQuery(query): ApiQuery<ImportSyncQuery>,
    headers: HeaderMap,
    body: Body,
) -> Result<Json<ApiResponse<ImportSyncResponseDto>>, ApiError> {
    let year = query.year.ok_or_else(|| {
        ApiError::bad_request(
            "MISSING_YEAR",
            "Query parameter 'year' (2014..=2100) is required.",
        )
    })?;
    auth.require_for_force(query.force)?;

    let content_encoding_gzip = headers
        .get(CONTENT_ENCODING)
        .and_then(|v| v.to_str().ok())
        .map(|s| s.to_ascii_lowercase().contains("gzip"))
        .unwrap_or(false)
        || headers
            .get(CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
            .map(|s| s.to_ascii_lowercase().contains("gzip"))
            .unwrap_or(false);

    let outcome = state
        .sync
        .import_upload_stream(year, query.force, content_encoding_gzip, body.into_data_stream())
        .await?;

    let snap = state.db.health_snapshot();
    let dto = ImportSyncResponseDto {
        source_year: outcome.source_year,
        game_count: outcome.game_count,
        row_count: outcome.row_count,
        dropped_games: outcome.dropped_games,
        conflict_rows: outcome.conflict_rows,
        sha256: outcome.sha256,
    };
    Ok(Json(ApiResponse::ok(
        dto,
        build_response_meta(&snap, false, None),
    )))
}
