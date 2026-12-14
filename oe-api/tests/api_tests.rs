use std::io::Write;
use std::path::PathBuf;
use std::sync::Arc;

use axum::body::Body;
use axum::http::{header, Method, Request, StatusCode};
use chrono::{TimeZone, Utc};
use flate2::write::GzEncoder;
use flate2::Compression;
use http_body_util::BodyExt;
use oe_api::auth::constant_time_key_eq;
use oe_api::config::Config;
use oe_api::db::ingest::{ingest_csv_file, IngestMeta};
use oe_api::db::Db;
use oe_api::models::{
    AiEndpointsManifest, ApiResponse, ChampionsMetaResponseDto, GameDetailDto, HealthResponse,
    ImportSyncResponseDto, LeagueSummaryDto, PatchSummaryDto, PlayerChampionPoolDto, PlayerFormDto,
    RaybetGameRecordDto, RaybetMatchBundleRequest, RaybetMatchBundleResponse, RaybetPlayerStatDto,
    SearchHitDto, SyncStatusDto, TeamDirectoryEntryDto, TeamH2hDto, TeamRatingSummaryDto,
    TeamSummaryDto,
};
use oe_api::routes::{build_router, AppState};
use oe_api::sync::{FixedClock, SyncController};
use serde_json::{json, Value};
use tempfile::TempDir;
use tower::ServiceExt;

fn sample_fixture_path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("fixtures")
        .join("sample_fixture.csv")
}

fn golden_fixture_path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("workspace root")
        .join("tests")
        .join("fixtures")
        .join("oe_contract_golden.json")
}

async fn setup_app(
    mutate_cfg: impl FnOnce(&mut Config),
    seed_fixture: bool,
) -> (TempDir, axum::Router, Arc<FixedClock>, Db, Arc<SyncController>) {
    let tmp = TempDir::new().expect("create tempdir");
    let db_path = tmp.path().join("oe.sqlite3");
    let mut cfg = Config::test_default(db_path);
    // Point Drive endpoints to non-routable localhost mock defaults in tests.
    cfg.drive_api_base_url = "http://127.0.0.1:9".to_string();
    cfg.drive_embed_base_url = "http://127.0.0.1:9".to_string();
    cfg.drive_usercontent_url = "http://127.0.0.1:9".to_string();
    mutate_cfg(&mut cfg);
    let config = Arc::new(cfg);

    let now = Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap();
    let clock = Arc::new(FixedClock::new(now));
    let db = Db::open_at(&config, now).await.expect("open db");

    if seed_fixture {
        let fixture = sample_fixture_path();
        let meta = IngestMeta {
            source_year: 2026,
            drive_file_id: None,
            file_name: "2026_sample_fixture.csv".to_string(),
            modified_time: Some("2026-03-17T00:00:00Z".to_string()),
            sha256: "test-fixture-sha256".to_string(),
            file_size: std::fs::metadata(&fixture).unwrap().len() as i64,
            source_mode: "seed".to_string(),
            is_frozen: false,
            force: false,
            rolling_window: None,
        };
        ingest_csv_file(&db, &fixture, false, meta, now)
            .await
            .expect("ingest sample_fixture.csv");
    }

    let sync = Arc::new(
        SyncController::new(Arc::clone(&config), db.clone(), clock.clone()).expect("sync ctrl"),
    );
    let state = AppState {
        config,
        db: db.clone(),
        sync: Arc::clone(&sync),
    };
    let router = build_router(state);
    (tmp, router, clock, db, sync)
}

async fn send_req(
    app: &axum::Router,
    req: Request<Body>,
) -> (StatusCode, axum::http::HeaderMap, Vec<u8>) {
    let resp = app.clone().oneshot(req).await.expect("oneshot");
    let status = resp.status();
    let headers = resp.headers().clone();
    let bytes = resp
        .into_body()
        .collect()
        .await
        .expect("collect body")
        .to_bytes()
        .to_vec();
    (status, headers, bytes)
}

fn json_val(bytes: &[u8]) -> Value {
    serde_json::from_slice(bytes).unwrap_or_else(|e| {
        panic!(
            "expected valid JSON ({e}), got: {}",
            String::from_utf8_lossy(bytes)
        )
    })
}

#[tokio::test]
async fn test_warming_up_503_and_open_docs_routes() {
    let (_tmp, app, _clock, _db, _sync) = setup_app(|_| {}, false).await;

    // 1. /health returns HTTP 200 warming_up with ready=false (flat JSON)
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/health")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let health: HealthResponse = serde_json::from_slice(&body).unwrap();
    assert_eq!(health.status, "warming_up");
    assert!(!health.ready);
    assert_eq!(health.games_total, 0);

    // 2. /docs, /openapi.json, /ai/endpoints.json are open and return 200
    let (status, _, body) = send_req(
        &app,
        Request::builder().uri("/docs").body(Body::empty()).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert!(String::from_utf8_lossy(&body).to_ascii_lowercase().contains("scalar"));

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/openapi.json")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let openapi = json_val(&body);
    assert!(openapi["paths"]["/api/v1/raybet/match-bundle"].is_object());
    assert!(openapi["components"]["securitySchemes"]["api_key"].is_object());

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/ai/endpoints.json")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let manifest: AiEndpointsManifest = serde_json::from_slice(&body).unwrap();
    assert_eq!(manifest.service, "oe-api");
    assert!(manifest.semantics.datacompleteness.contains("partial"));
    assert!(manifest.endpoints.len() >= 15);

    // 3. /api/v1/sync/status works even when ready == false
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/sync/status")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let sync_status: ApiResponse<SyncStatusDto> = serde_json::from_slice(&body).unwrap();
    assert!(sync_status.success);
    assert!(!sync_status.data.ready);

    // 4. Data routes MUST return 503 WARMING_UP with Retry-After: 15
    let warming_get_paths = [
        "/api/v1/lol/search?q=t1",
        "/api/v1/lol/leagues",
        "/api/v1/lol/patches",
        "/api/v1/lol/games",
        "/api/v1/lol/games/LOLTMNT03_337058",
        "/api/v1/lol/teams",
        "/api/v1/lol/teams/Fnatic/games",
        "/api/v1/lol/teams/Fnatic/summary",
        "/api/v1/lol/teams/Fnatic/h2h/Cloud9",
        "/api/v1/lol/players/Clozer/form",
        "/api/v1/lol/players/Clozer/champion-pool",
        "/api/v1/lol/champions/meta",
        "/api/v1/raybet/backtest-games",
    ];
    for path in warming_get_paths {
        let (status, headers, body) = send_req(
            &app,
            Request::builder().uri(path).body(Body::empty()).unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE, "path={path}");
        assert_eq!(
            headers.get(header::RETRY_AFTER).and_then(|v| v.to_str().ok()),
            Some("15"),
            "missing Retry-After on {path}"
        );
        let err = json_val(&body);
        assert_eq!(err["success"], false);
        assert_eq!(err["error"]["type"], "unavailable");
        assert_eq!(err["error"]["code"], "WARMING_UP");
    }

    let (status, headers, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from("{}"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(
        headers.get(header::RETRY_AFTER).and_then(|v| v.to_str().ok()),
        Some("15")
    );
    assert_eq!(json_val(&body)["error"]["code"], "WARMING_UP");
}

#[tokio::test]
async fn test_auth_constant_time_fail_closed_and_trigger_check_order() {
    assert!(constant_time_key_eq("  secret-123  ", "secret-123"));
    assert!(!constant_time_key_eq("secret-123", "secret-124"));
    assert!(!constant_time_key_eq("", ""));
    assert!(!constant_time_key_eq("   ", "secret"));

    // A. Fail-closed admin when OE_ADMIN_API_KEY is empty and OE_ALLOW_OPEN_ADMIN=false
    let (_tmp1, app_closed, _, _, _) = setup_app(
        |cfg| {
            cfg.api_key = "std-key".to_string();
            cfg.admin_api_key = String::new();
            cfg.allow_open_admin = false;
        },
        true,
    )
    .await;

    // Open routes bypass X-API-Key
    let (status, _, _) = send_req(
        &app_closed,
        Request::builder().uri("/health").body(Body::empty()).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);

    // Standard route without key -> 401
    let (status, _, body) = send_req(
        &app_closed,
        Request::builder()
            .uri("/api/v1/lol/leagues")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert_eq!(json_val(&body)["error"]["code"], "MISSING_API_KEY");

    // Standard route with wrong key -> 401
    let (status, _, body) = send_req(
        &app_closed,
        Request::builder()
            .uri("/api/v1/lol/leagues")
            .header("X-API-Key", "wrong")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert_eq!(json_val(&body)["error"]["code"], "INVALID_API_KEY");

    // Standard route with valid trimmed key -> 200
    let (status, _, _) = send_req(
        &app_closed,
        Request::builder()
            .uri("/api/v1/lol/leagues")
            .header("X-API-Key", "  std-key  ")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);

    // Fail-closed trigger (even with malformed JSON -> 403 ADMIN_DISABLED comes FIRST!)
    let (status, _, body) = send_req(
        &app_closed,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from("{malformed"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(json_val(&body)["error"]["code"], "ADMIN_DISABLED");

    // Fail-closed import -> 403 ADMIN_DISABLED
    let (status, _, body) = send_req(
        &app_closed,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/import?year=2026")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(json_val(&body)["error"]["code"], "ADMIN_DISABLED");

    // B. Open admin flag still blocks force=true when no OE_ADMIN_API_KEY
    let (_tmp2, app_open, _, _, _) = setup_app(
        |cfg| {
            cfg.admin_api_key = String::new();
            cfg.allow_open_admin = true;
        },
        true,
    )
    .await;
    let (status, _, body) = send_req(
        &app_open,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(r#"{"force": true}"#))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(json_val(&body)["error"]["code"], "FORCE_REQUIRES_ADMIN_KEY");

    // C. Configured admin key: verify 401/403 -> 400 -> 409 -> 429 ordering deterministically
    let mock_server = wiremock::MockServer::start().await;
    wiremock::Mock::given(wiremock::matchers::any())
        .respond_with(
            wiremock::ResponseTemplate::new(500)
                .set_delay(std::time::Duration::from_millis(350)),
        )
        .mount(&mock_server)
        .await;
    let mock_uri = mock_server.uri();

    let (_tmp3, app_admin, clock, _, sync_ctrl) = setup_app(
        |cfg| {
            cfg.api_key = "std-key".to_string();
            cfg.admin_api_key = "admin-key".to_string();
            cfg.sync_cooldown_sec = 60;
            cfg.drive_api_base_url = mock_uri.clone();
            cfg.drive_embed_base_url = mock_uri.clone();
            cfg.drive_usercontent_url = format!("{mock_uri}/download");
            cfg.google_drive_api_key = Some("mock-drive-key".to_string());
        },
        true,
    )
    .await;

    // 401 before 400 on missing key with malformed JSON
    let (status, _, _) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .body(Body::from("{bad"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);

    // 403 when standard key used on admin endpoint
    let (status, _, body) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header("X-API-Key", "std-key")
            .body(Body::from("{}"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(json_val(&body)["error"]["code"], "INSUFFICIENT_SCOPE");

    // 400 on invalid JSON with valid admin key
    let (status, _, body) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header("X-API-Key", "admin-key")
            .body(Body::from("{bad"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::BAD_REQUEST);
    assert_eq!(json_val(&body)["error"]["code"], "INVALID_JSON");

    // 400 on invalid years with valid admin key
    let (status, _, body) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header("X-API-Key", "admin-key")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(r#"{"years":[1999]}"#))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::BAD_REQUEST);
    assert_eq!(json_val(&body)["error"]["code"], "INVALID_YEARS");

    // First valid trigger -> 202 Accepted (background task sleeps 350ms on mock_server)
    let (status, _, body) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header("X-API-Key", "admin-key")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(r#"{"years":[2026],"force":false}"#))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::ACCEPTED);
    assert_eq!(json_val(&body)["data"]["accepted"], true);

    // Immediate overlapping trigger -> 409 SYNC_IN_PROGRESS (checked BEFORE 429 cooldown!)
    let (status, _, body) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header("X-API-Key", "admin-key")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from("{}"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::CONFLICT);
    assert_eq!(json_val(&body)["error"]["code"], "SYNC_IN_PROGRESS");

    // Wait for mock_server's 350ms response to complete so single-flight lock releases
    for _ in 0..80 {
        if !sync_ctrl.is_running() {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    assert!(!sync_ctrl.is_running());

    // Trigger again within 60s cooldown -> 429 COOLDOWN_ACTIVE with Retry-After header
    let (status, headers, body) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header("X-API-Key", "admin-key")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from("{}"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(json_val(&body)["error"]["code"], "COOLDOWN_ACTIVE");
    assert!(headers.get(header::RETRY_AFTER).is_some());

    // Advance clock past cooldown -> trigger accepted again
    clock.advance(chrono::Duration::seconds(65));
    let (status, _, _) = send_req(
        &app_admin,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/trigger")
            .header("X-API-Key", "admin-key")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::ACCEPTED);
}

#[tokio::test]
async fn test_admin_import_csv_gzip_and_html_rejection() {
    let (_tmp, app, _, _, _) = setup_app(
        |cfg| {
            cfg.admin_api_key = "adm-secret".to_string();
        },
        false,
    )
    .await;

    // 1. HTML poisoning rejected unconditionally even with force=true
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/import?year=2026&force=true")
            .header("X-API-Key", "adm-secret")
            .body(Body::from("<!DOCTYPE html><html><body>Quota exceeded</body></html>"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::BAD_REQUEST);
    assert_eq!(json_val(&body)["error"]["code"], "HTML_POISONING");

    // 2. Plain CSV import transitions DB from warming_up -> ok
    let raw_csv = std::fs::read(sample_fixture_path()).expect("read sample_fixture.csv");
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/import?year=2026")
            .header("X-API-Key", "adm-secret")
            .body(Body::from(raw_csv.clone()))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let imp: ApiResponse<ImportSyncResponseDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(imp.data.source_year, 2026);
    assert_eq!(imp.data.game_count, 10);

    let (status, _, body) = send_req(
        &app,
        Request::builder().uri("/health").body(Body::empty()).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let health: HealthResponse = serde_json::from_slice(&body).unwrap();
    assert_eq!(health.status, "ok");
    assert!(health.ready);
    assert_eq!(health.games_total, 10);

    // 3. Gzip upload succeeds cleanly
    let mut encoder = GzEncoder::new(Vec::new(), Compression::default());
    encoder.write_all(&raw_csv).unwrap();
    let gz_bytes = encoder.finish().unwrap();

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/sync/import?year=2026")
            .header("X-API-Key", "adm-secret")
            .header(header::CONTENT_ENCODING, "gzip")
            .body(Body::from(gz_bytes))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let imp_gz: ApiResponse<ImportSyncResponseDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(imp_gz.data.game_count, 10);
}

#[tokio::test]
async fn test_all_lol_endpoints_and_query_deserializers() {
    let (_tmp, app, _, _, _) = setup_app(|_| {}, true).await;

    // 1. /lol/search with comma-separated & repeated `type` param + acronym match ("BG" -> Bilibili Gaming)
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/search?q=BG&type=team,player&limit=10")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let search: ApiResponse<Vec<SearchHitDto>> = serde_json::from_slice(&body).unwrap();
    assert!(search
        .data
        .iter()
        .any(|h| h.display_name == "Bilibili Gaming" && (h.score - 0.92).abs() < 1e-6));

    // Repeated `type` param works without duplicate_field 400
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/search?q=LCK&type=league&type=team")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let search_rep: ApiResponse<Vec<SearchHitDto>> = serde_json::from_slice(&body).unwrap();
    assert!(search_rep.data.iter().any(|h| h.entity_type == "league" && h.display_name == "LCK"));

    // 2. /lol/leagues
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/leagues")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let leagues: ApiResponse<Vec<LeagueSummaryDto>> = serde_json::from_slice(&body).unwrap();
    assert_eq!(leagues.data.len(), 9);
    let lpl = leagues.data.iter().find(|l| l.league == "LPL").unwrap();
    assert_eq!(lpl.complete_ratio, 0.0);
    let lck = leagues.data.iter().find(|l| l.league == "LCK").unwrap();
    assert_eq!(lck.complete_ratio, 1.0);

    // 3. /lol/patches
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/patches")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let patches: ApiResponse<Vec<PatchSummaryDto>> = serde_json::from_slice(&body).unwrap();
    assert_eq!(patches.data[0].patch_prefix, "26.5");
    assert_eq!(patches.data[0].patch_raw, "16.05");
    assert!(patches.data.iter().any(|p| p.patch_prefix == "26.1" && p.games_count == 7));

    // 4. /lol/games patch canonicalization (16.01 == 26.01 == 26.1) & hard caps & complete_only & date range
    for p_param in ["16.01", "26.01", "26.1"] {
        let (status, _, body) = send_req(
            &app,
            Request::builder()
                .uri(format!("/api/v1/lol/games?patch={p_param}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        let resp: ApiResponse<Vec<GameDetailDto>> = serde_json::from_slice(&body).unwrap();
        assert_eq!(resp.data.len(), 7, "patch={p_param}");
    }

    // Hard cap: include_players=true clamps limit=500 -> 200
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/games?include_players=true&limit=500&complete_only=true")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let games_w_players: ApiResponse<Vec<GameDetailDto>> = serde_json::from_slice(&body).unwrap();
    assert!(games_w_players.meta.complete_only);
    assert_eq!(games_w_players.data.len(), 9);
    assert_eq!(games_w_players.meta.pagination.as_ref().unwrap().limit, 200);
    assert_eq!(games_w_players.data[0].players.len(), 10);

    // Hard cap: include_players=false clamps limit=5000 -> 1000
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/games?include_players=false&limit=5000&from=2026-02-01&to=2026-03-31")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let games_date: ApiResponse<Vec<GameDetailDto>> = serde_json::from_slice(&body).unwrap();
    assert_eq!(games_date.data.len(), 2);
    assert_eq!(games_date.meta.pagination.as_ref().unwrap().limit, 1000);
    assert!(games_date.data[0].players.is_empty());

    // 5. /lol/games/{game_id} complete + partial + blank-ban cleanup + 404
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/games/LOLTMNT03_337058")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let lck_game: ApiResponse<GameDetailDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(lck_game.data.players.len(), 10);
    assert!(lck_game.data.has_early_stats);
    assert_eq!(lck_game.data.blue_atakhans, None);
    assert_eq!(lck_game.data.first_baron_side, "blue");

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/games/13060-13060_game_1")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let lpl_game: ApiResponse<GameDetailDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(lpl_game.data.datacompleteness, "partial");
    assert_eq!(lpl_game.data.riot_platform_game_id, None);
    assert_eq!(lpl_game.data.kills_at_10_blue, None);
    assert_eq!(lpl_game.data.blue_bans.len(), 5);

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/games/LOLTMNT03_338569")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let hll_game: ApiResponse<GameDetailDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(hll_game.data.red_bans, vec!["Orianna", "Lulu", "Azir"]);

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/games/NO_SUCH_GAME")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(json_val(&body)["error"]["code"], "GAME_NOT_FOUND");

    // 6. /lol/teams
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/teams?league=LCP")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let teams: ApiResponse<Vec<TeamDirectoryEntryDto>> = serde_json::from_slice(&body).unwrap();
    assert_eq!(teams.data.len(), 4);

    // 7. /lol/teams/{team}/games with comma & repeated aliases
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/teams/Fnatic/games?aliases=FNC,Fnatic%20Esports&aliases=FNC2&include_players=true")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let fnc_games: ApiResponse<Vec<GameDetailDto>> = serde_json::from_slice(&body).unwrap();
    assert_eq!(fnc_games.data.len(), 1);
    assert_eq!(fnc_games.data[0].game_id, "LOLTMNT06_164200");
    assert_eq!(fnc_games.data[0].players.len(), 10);

    // 8. /lol/teams/{team}/summary: valid, empty-filter 200 null, unknown 404
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/teams/DN%20SOOPers/summary")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let summary: ApiResponse<Option<TeamSummaryDto>> = serde_json::from_slice(&body).unwrap();
    let s = summary.data.expect("summary present");
    assert_eq!(s.games_played, 1);
    assert_eq!(s.wins, 1);
    assert_eq!(s.early_stats_sample_games, 1);
    assert_eq!(s.first_baron_rate, Some(1.0));
    assert_eq!(s.avg_atakhans, None);
    assert!(s.global_elo.unwrap() > 1500.0);
    assert!(s.global_rd.unwrap() > 0.0 && s.global_rd.unwrap() <= 300.0);
    assert_eq!(s.games_rated, Some(1));
    assert_eq!(s.win_rate_ahead_15, Some(1.0));
    assert_eq!(s.comeback_rate_behind_15, None);
    assert_eq!(s.ahead_15_games, 1);
    assert_eq!(s.behind_15_games, 0);
    assert_eq!(s.avg_gd15, Some(513.0));
    assert_eq!(s.avg_gd10, Some(1979.0));
    assert_eq!(s.avg_xpd15, Some(1888.0));
    assert_eq!(s.avg_csd15, Some(57.0));
    assert_eq!(s.first_herald_rate, Some(1.0));
    assert_eq!(s.avg_void_grubs, Some(2.0));
    assert_eq!(s.avg_turret_plates, Some(15.0));
    assert_eq!(s.avg_inhibitors_for, Some(1.0));
    assert_eq!(s.avg_inhibitors_against, Some(0.0));
    assert_eq!(s.avg_elemental_drakes, Some(4.0));
    assert_eq!(s.avg_elders, Some(0.0));

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/teams/DN%20SOOPers/summary?league=LEC")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert!(json_val(&body)["data"].is_null());

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/teams/NonExistentTeamXYZ/summary")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(json_val(&body)["error"]["code"], "unknown_entity");

    // 9. /lol/teams/{team}/h2h/{opponent}
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/teams/Team%20Liquid/h2h/Cloud9?team_aliases=TL&opponent_aliases=C9")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let h2h: ApiResponse<TeamH2hDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(h2h.data.total_games, 1);
    assert_eq!(h2h.data.team_wins, 0);
    assert_eq!(h2h.data.opponent_wins, 1);

    // 10. /lol/players/{player}/form with comma & repeated windows + 404 unknown
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/players/Clozer/form?windows=5,10&windows=50")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let form: ApiResponse<PlayerFormDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(form.data.total_fetched_games, 1);
    assert_eq!(form.data.windows.len(), 3);
    assert_eq!(form.data.windows[0].kills.avg, Some(7.0));
    assert_eq!(form.data.windows[0].kills.std, Some(0.0));
    assert_eq!(form.data.windows[0].kda.avg, Some(15.0));

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/players/UnknownPlayerXYZ/form")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(json_val(&body)["error"]["code"], "unknown_entity");

    // 11. /lol/players/{player}/champion-pool
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/players/Clozer/champion-pool?last=30")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let pool: ApiResponse<PlayerChampionPoolDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(pool.data.sample_games, 1);
    assert_eq!(pool.data.champions[0].champion, "Ahri");
    assert_eq!(pool.data.champions[0].win_rate, 1.0);

    // 12. /lol/champions/meta via covering index game_drafts
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/champions/meta?patch=16.01&min_games=1&limit=50")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let meta: ApiResponse<ChampionsMetaResponseDto> = serde_json::from_slice(&body).unwrap();
    assert_eq!(meta.data.total_draft_games, 7);
    assert_eq!(meta.data.total_pick_games, 7);
    assert_eq!(meta.data.total_ban_games, 7);
    assert!(!meta.data.champions.is_empty());
    for c in &meta.data.champions {
        assert!(c.picks <= meta.data.total_pick_games);
        assert!(c.bans <= meta.data.total_ban_games);
        assert!(c.presence_rate <= 1.0 + 1e-9);
    }
}

#[tokio::test]
async fn test_raybet_match_bundle_outright_lookback_and_backtest_cursor() {
    let (_tmp, app, _, _, _) = setup_app(|_| {}, true).await;

    // 1. Standard match-bundle: team games WITH players, tournament games WITHOUT players, raw priors
    let req_body = RaybetMatchBundleRequest {
        team_a_aliases: vec!["DN SOOPers".to_string()],
        team_b_aliases: vec!["KT Rolster".to_string()],
        league_codes: Some(vec!["LCK".to_string()]),
        split: None,
        playoffs: None,
        patch: None,
        tournament_lookback_days: 180,
        limit_per_team: 60,
        tournament_limit: 160,
        include_players: true,
        include_tournament_games: true,
        include_patch_priors: true,
    };
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(serde_json::to_vec(&req_body).unwrap()))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let bundle: ApiResponse<RaybetMatchBundleResponse> = serde_json::from_slice(&body).unwrap();
    assert_eq!(bundle.data.team_a_games.len(), 1);
    assert_eq!(bundle.data.team_b_games.len(), 1);
    let g_a = &bundle.data.team_a_games[0];
    assert_eq!(g_a.players.len(), 10);
    assert_eq!(g_a.first_baron_side, "blue");
    assert_eq!(g_a.first_herald_side, "blue");
    assert_eq!(g_a.first_midtower_side, "blue");
    assert_eq!(g_a.first_to_three_towers_side, "blue");
    assert_eq!(g_a.blue_inhibitors, Some(1));
    assert_eq!(g_a.red_inhibitors, Some(0));
    assert_eq!(g_a.blue_elemental_drakes, Some(4));
    assert_eq!(g_a.red_elemental_drakes, Some(0));
    assert_eq!(g_a.blue_elders, Some(0));
    assert_eq!(g_a.red_elders, Some(0));
    assert_eq!(g_a.blue_heralds, Some(1));
    assert_eq!(g_a.red_heralds, Some(0));
    assert_eq!(g_a.blue_void_grubs, Some(2));
    assert_eq!(g_a.red_void_grubs, Some(1));
    assert_eq!(g_a.blue_turret_plates, Some(15));
    assert_eq!(g_a.red_turret_plates, Some(15));
    assert_eq!(g_a.gold_diff_at_10_blue, Some(1979));
    assert_eq!(g_a.kills_at_15_blue, Some(3));
    assert_eq!(g_a.deaths_at_15_blue, Some(3));
    assert_eq!(g_a.xp_diff_at_15_blue, Some(1888));
    assert_eq!(g_a.cs_diff_at_15_blue, Some(57));
    assert_eq!(g_a.patch, "26.1");
    let p0 = &g_a.players[0];
    assert!(p0.dpm.is_some());
    assert!(p0.damage_share.is_some());
    assert!(p0.cspm.is_some());
    assert!(p0.vision_score.is_some());
    assert!(p0.kills_at_10.is_some());
    assert!(p0.gold_diff_at_15.is_some());

    let rating_a = bundle.data.team_a_rating.expect("team_a_rating present");
    let rating_b = bundle.data.team_b_rating.expect("team_b_rating present");
    assert_eq!(rating_a.team_norm, "dn soopers");
    assert!(rating_a.global_elo > 1500.0);
    assert_eq!(rating_a.games_rated, 1);
    assert_eq!(rating_a.win_rate_ahead_15, Some(1.0));
    assert_eq!(rating_a.avg_gd15, Some(513.0));
    assert_eq!(rating_a.avg_inhibitors_for, Some(1.0));
    assert_eq!(rating_a.avg_inhibitors_against, Some(0.0));
    assert_eq!(rating_a.avg_elemental_drakes, Some(4.0));
    assert_eq!(rating_a.avg_elders, Some(0.0));
    assert_eq!(rating_b.team_norm, "kt rolster");
    assert!(rating_b.global_elo < 1500.0);
    assert_eq!(rating_b.comeback_rate_behind_15, Some(0.0));

    assert_eq!(bundle.data.tournament_games.len(), 1);
    assert!(
        bundle.data.tournament_games[0].players.is_empty(),
        "tournament_games must ALWAYS have players=[]"
    );
    assert_eq!(bundle.data.resolved_patch.as_deref(), Some("26.1"));
    let priors = bundle.data.patch_champion_priors.expect("priors present");
    assert_eq!(priors.patch, "26.1");
    assert_eq!(priors.total_pick_games, 7);
    assert_eq!(priors.total_ban_games, 7);

    // 2. Lookback_days ONLY applies to tournament_games, NEVER cuts team_*_games
    let tight_lookback = RaybetMatchBundleRequest {
        team_a_aliases: vec!["DN SOOPers".to_string()],
        team_b_aliases: vec![],
        league_codes: Some(vec!["LCK".to_string()]),
        tournament_lookback_days: 10,
        ..Default::default()
    };
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(serde_json::to_vec(&tight_lookback).unwrap()))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let b2: ApiResponse<RaybetMatchBundleResponse> = serde_json::from_slice(&body).unwrap();
    assert!(
        b2.data.tournament_games.is_empty(),
        "2026-01-14 LCK game is >10d before 2026-03-16 data_as_of"
    );
    assert_eq!(
        b2.data.team_a_games.len(),
        1,
        "team_a_games must NOT be truncated by tournament_lookback_days"
    );
    assert_eq!(b2.data.resolved_patch.as_deref(), Some("26.1"));

    // 3. OUTRIGHT flow: empty team_a_aliases & team_b_aliases supported cleanly
    let outright = RaybetMatchBundleRequest {
        team_a_aliases: vec![],
        team_b_aliases: vec![],
        league_codes: Some(vec!["LCP".to_string()]),
        ..Default::default()
    };
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(serde_json::to_vec(&outright).unwrap()))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let b_out: ApiResponse<RaybetMatchBundleResponse> = serde_json::from_slice(&body).unwrap();
    assert!(b_out.data.team_a_games.is_empty());
    assert!(b_out.data.team_b_games.is_empty());
    assert!(b_out.data.team_a_rating.is_none());
    assert!(b_out.data.team_b_rating.is_none());
    assert_eq!(b_out.data.tournament_games.len(), 2);
    assert_eq!(b_out.data.resolved_patch.as_deref(), Some("26.1"));

    // 4. Backtest cursor pagination across all 10 games (limit=4 -> 4 + 4 + 2)
    let mut collected_ids = Vec::new();
    let mut cursor_date: Option<String> = None;
    let mut cursor_gid: Option<String> = None;
    let mut pages = 0usize;

    loop {
        pages += 1;
        let uri = match (&cursor_date, &cursor_gid) {
            (Some(cd), Some(cg)) => format!(
                "/api/v1/raybet/backtest-games?limit=4&cursor_date={}&cursor_game_id={}",
                cd.replace(' ', "%20"),
                cg
            ),
            _ => "/api/v1/raybet/backtest-games?limit=4".to_string(),
        };
        let (status, _, body) = send_req(
            &app,
            Request::builder().uri(&uri).body(Body::empty()).unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        let resp: ApiResponse<Vec<RaybetGameRecordDto>> = serde_json::from_slice(&body).unwrap();
        for g in &resp.data {
            assert!(g.players.is_empty(), "include_players defaults to false");
            collected_ids.push(g.game_id.clone());
        }
        let pag = resp.meta.pagination.expect("cursor pagination");
        if !pag.has_more {
            assert!(pag.next_cursor_date.is_none());
            break;
        }
        cursor_date = pag.next_cursor_date;
        cursor_gid = pag.next_cursor_game_id;
        assert!(pages <= 5, "cursor loop safety");
    }

    assert_eq!(pages, 3);
    assert_eq!(collected_ids.len(), 10);
    let unique: std::collections::HashSet<_> = collected_ids.iter().collect();
    assert_eq!(unique.len(), 10);

    // 5. Comma & repeated leagues filter on backtest-games + partial LPL zero-default check
    for q in ["leagues=LCK,LPL", "leagues=LCK&leagues=LPL"] {
        let (status, _, body) = send_req(
            &app,
            Request::builder()
                .uri(format!("/api/v1/raybet/backtest-games?{q}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        let resp: ApiResponse<Vec<RaybetGameRecordDto>> = serde_json::from_slice(&body).unwrap();
        assert_eq!(resp.data.len(), 2);
        let lpl = resp
            .data
            .iter()
            .find(|g| g.game_id == "13060-13060_game_1")
            .unwrap();
        assert_eq!(lpl.kills_at_10_blue, None);
        assert_eq!(lpl.gold_diff_at_10_blue, None);
        assert_eq!(lpl.xp_diff_at_15_blue, None);
        assert_eq!(lpl.blue_turret_plates, None);
        assert_eq!(lpl.first_herald_side, "unknown");
        assert_eq!(lpl.riot_platform_game_id, None);
        assert_eq!(lpl.blue_barons, 0);

        let lck = resp
            .data
            .iter()
            .find(|g| g.game_id == "LOLTMNT03_337058")
            .unwrap();
        assert_eq!(lck.blue_inhibitors, Some(1));
        assert_eq!(lck.blue_elemental_drakes, Some(4));
        assert_eq!(lck.blue_turret_plates, Some(15));
        assert_eq!(lck.first_herald_side, "blue");
        assert_eq!(lck.gold_diff_at_10_blue, Some(1979));
        assert_eq!(lck.xp_diff_at_15_blue, Some(1888));
    }
}

#[tokio::test]
async fn test_json_rejection_envelopes_body_limit_and_golden_dtos() {
    let (_tmp, app, _, _, _) = setup_app(|_| {}, true).await;

    // 1. Malformed JSON -> 400 JSON ErrorEnvelope
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from("{not-valid"))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::BAD_REQUEST);
    let err = json_val(&body);
    assert_eq!(err["success"], false);
    assert_eq!(err["error"]["type"], "bad_request");
    assert_eq!(err["error"]["code"], "INVALID_JSON");

    // 2. Oversized > 64 KB JSON body -> 413 JSON ErrorEnvelope
    let big_payload = format!(r#"{{"split":"{}"}}"#, "a".repeat(70 * 1024));
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(big_payload))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
    assert_eq!(json_val(&body)["success"], false);

    // 3. Invalid query integer -> 400 INVALID_QUERY JSON ErrorEnvelope
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/games?limit=abc")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::BAD_REQUEST);
    assert_eq!(json_val(&body)["error"]["code"], "INVALID_QUERY");

    // 4. Unknown route -> 404 ROUTE_NOT_FOUND JSON ErrorEnvelope
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .uri("/api/v1/lol/nonexistent")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(json_val(&body)["error"]["code"], "ROUTE_NOT_FOUND");

    // 5. Wrong HTTP method -> 405 METHOD_NOT_ALLOWED JSON ErrorEnvelope
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::DELETE)
            .uri("/api/v1/lol/leagues")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::METHOD_NOT_ALLOWED);
    assert_eq!(json_val(&body)["error"]["code"], "METHOD_NOT_ALLOWED");

    // 6. Golden DTO cross-language contract parity with tests/fixtures/oe_contract_golden.json
    let golden_raw = std::fs::read_to_string(golden_fixture_path())
        .expect("read tests/fixtures/oe_contract_golden.json");
    let golden: Value = serde_json::from_str(&golden_raw).expect("parse golden json");

    let golden_player = golden["raybet_player_stat_dto"].clone();
    let parsed_player: RaybetPlayerStatDto =
        serde_json::from_value(golden_player.clone()).expect("deserialize RaybetPlayerStatDto");
    assert_eq!(serde_json::to_value(&parsed_player).unwrap(), golden_player);

    let golden_rating = golden["team_rating_summary_dto"].clone();
    let parsed_rating: TeamRatingSummaryDto =
        serde_json::from_value(golden_rating.clone()).expect("deserialize TeamRatingSummaryDto");
    assert_eq!(serde_json::to_value(&parsed_rating).unwrap(), golden_rating);

    let golden_games = golden["raybet_game_record_dtos"].clone();
    let parsed_games: Vec<RaybetGameRecordDto> =
        serde_json::from_value(golden_games.clone()).expect("deserialize RaybetGameRecordDto[]");
    assert_eq!(parsed_games.len(), 2);
    assert_eq!(serde_json::to_value(&parsed_games).unwrap(), golden_games);

    // Ensure non-empty POST /match-bundle with default JSON produces exact same top-level keys
    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "team_a_aliases": ["DN SOOPers"],
                    "include_players": true
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let val = json_val(&body);
    let live_game_obj = val["data"]["team_a_games"][0].as_object().unwrap();
    let golden_game_obj = golden["raybet_game_record_dtos"][0].as_object().unwrap();
    let live_keys: std::collections::BTreeSet<_> = live_game_obj.keys().collect();
    let golden_keys: std::collections::BTreeSet<_> = golden_game_obj.keys().collect();
    assert_eq!(
        live_keys, golden_keys,
        "RaybetGameRecordDto wire keys must match oe_contract_golden.json 1:1"
    );

    let live_player_keys: std::collections::BTreeSet<_> = val["data"]["team_a_games"][0]["players"]
        [0]
        .as_object()
        .unwrap()
        .keys()
        .collect();
    let golden_player_keys: std::collections::BTreeSet<_> =
        golden["raybet_player_stat_dto"].as_object().unwrap().keys().collect();
    assert_eq!(
        live_player_keys, golden_player_keys,
        "RaybetPlayerStatDto wire keys must match oe_contract_golden.json 1:1"
    );

    let live_rating_keys: std::collections::BTreeSet<_> =
        val["data"]["team_a_rating"].as_object().unwrap().keys().collect();
    let golden_rating_keys: std::collections::BTreeSet<_> =
        golden["team_rating_summary_dto"].as_object().unwrap().keys().collect();
    assert_eq!(
        live_rating_keys, golden_rating_keys,
        "TeamRatingSummaryDto wire keys must match oe_contract_golden.json 1:1"
    );
}

#[tokio::test]
async fn test_match_bundle_prefers_most_recent_alias_rating() {
    let (_tmp, app, _, db, _) = setup_app(|_| {}, true).await;

    db.write(|conn| {
        conn.execute(
            "INSERT INTO team_ratings (
                team_norm, team_name, global_elo, global_rd, global_vol, games_rated,
                last_game_date, win_rate_ahead_15, comeback_rate_behind_15,
                ahead_15_games, behind_15_games, updated_at
             ) VALUES
             ('old org', 'Old Org', 1420.0, 52.0, 0.06, 120, '2025-10-01 12:00:00', 0.65, 0.20, 40, 30, '2026-03-17 12:00:00'),
             ('new org', 'New Org', 1660.0, 74.0, 0.06, 12, '2026-03-15 12:00:00', 0.85, 0.35, 8, 4, '2026-03-17 12:00:00')",
            [],
        )?;
        Ok(())
    })
    .await
    .unwrap();

    let (status, _, body) = send_req(
        &app,
        Request::builder()
            .method(Method::POST)
            .uri("/api/v1/raybet/match-bundle")
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(
                json!({
                    "team_a_aliases": ["Old Org", "New Org"],
                    "include_players": false
                })
                .to_string(),
            ))
            .unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let resp: ApiResponse<RaybetMatchBundleResponse> = serde_json::from_slice(&body).unwrap();
    let rating = resp.data.team_a_rating.expect("team_a_rating present");
    assert!((rating.global_elo - 1660.0).abs() < 1e-6);
    assert_eq!(rating.games_rated, 12);
}
