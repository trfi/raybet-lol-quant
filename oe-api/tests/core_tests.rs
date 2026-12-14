use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use bytes::Bytes;
use chrono::{TimeZone, Utc};
use flate2::write::GzEncoder;
use flate2::Compression;
use futures_util::stream;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use tempfile::TempDir;
use wiremock::matchers::{header, method, path, query_param};
use wiremock::{Mock, MockServer, ResponseTemplate};

use oe_api::config::{Config, SyncYearsPolicy};
use oe_api::db::ingest::{ingest_csv_file, IngestError, IngestMeta};
use oe_api::db::schema::SCHEMA_USER_VERSION;
use oe_api::db::Db;
use oe_api::normalize::{build_acronyms_padded, canonical_patch_prefix, normalize_name};
use oe_api::sync::drive::DriveClient;
use oe_api::sync::{
    is_eligible_for_zero_key_freeze, Clock, FixedClock, SyncController, TriggerRequest,
};

fn sample_fixture_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/sample_fixture.csv")
}

fn golden_contract_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("oe-api parent dir")
        .join("tests/fixtures/oe_contract_golden.json")
}

fn sha256_hex(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn generate_synthetic_csv(
    prefix: &str,
    num_games: usize,
    season_year: i32,
    date_prefix: &str,
    league: &str,
    team_suffix: &str,
) -> String {
    let fixture = fs::read_to_string(sample_fixture_path()).expect("read sample_fixture.csv");
    let mut lines = fixture.lines();
    let header = lines.next().expect("header");
    let template_game: Vec<&str> = lines.take(12).collect();
    assert_eq!(template_game.len(), 12);

    let mut out = String::with_capacity(header.len() + num_games * 3200);
    out.push_str(header);
    out.push('\n');

    for i in 0..num_games {
        let gid = format!("LOLTMNT99_{prefix}_{i:04}");
        let date_str = format!("{date_prefix} {:02}:{:02}:00", (i / 60) % 24, i % 60);
        for row in &template_game {
            let mut fields: Vec<String> = row.split(',').map(str::to_string).collect();
            fields[0] = gid.clone();
            fields[3] = league.to_string();
            fields[4] = season_year.to_string();
            fields[7] = date_str.clone();
            if fields[11] == "Blue" {
                fields[15] = format!("Alpha {team_suffix}");
            } else {
                fields[15] = format!("Beta {team_suffix}");
            }
            out.push_str(&fields.join(","));
            out.push('\n');
        }
    }
    out
}

#[derive(Deserialize)]
struct GoldenCase {
    input: String,
    expected: String,
}

#[derive(Deserialize)]
struct GoldenContract {
    normalize_name: Vec<GoldenCase>,
    canonical_patch_prefix: Vec<GoldenCase>,
}

#[test]
fn golden_contract_normalize_and_patch_parity() {
    let raw = fs::read_to_string(golden_contract_path())
        .expect("tests/fixtures/oe_contract_golden.json must exist");
    let golden: GoldenContract = serde_json::from_str(&raw).expect("valid golden json");

    assert!(!golden.normalize_name.is_empty());
    for case in &golden.normalize_name {
        assert_eq!(
            normalize_name(&case.input),
            case.expected,
            "normalize_name mismatch for input {:?}",
            case.input
        );
    }

    assert!(!golden.canonical_patch_prefix.is_empty());
    for case in &golden.canonical_patch_prefix {
        assert_eq!(
            canonical_patch_prefix(&case.input),
            case.expected,
            "canonical_patch_prefix mismatch for input {:?}",
            case.input
        );
    }

    let weg = build_acronyms_padded("WE Gold");
    assert!(weg.contains(" weg "), "expected ' weg ' in {weg:?}");
    assert!(weg.contains(" wg "), "expected ' wg ' in {weg:?}");

    let gbs = build_acronyms_padded("Gaozi Black Sword");
    assert!(gbs.contains(" gbs "), "expected ' gbs ' in {gbs:?}");

    let bg = build_acronyms_padded("Bilibili Gaming");
    assert!(bg.contains(" bg "), "expected ' bg ' in {bg:?}");
}

#[test]
fn config_sync_years_and_secret_redaction() {
    assert_eq!(
        SyncYearsPolicy::parse("rolling:2").unwrap(),
        SyncYearsPolicy::Rolling(2)
    );
    assert_eq!(
        SyncYearsPolicy::parse("2026,2025,2026").unwrap(),
        SyncYearsPolicy::Explicit(vec![2025, 2026])
    );
    assert_eq!(
        SyncYearsPolicy::parse("all").unwrap(),
        SyncYearsPolicy::All
    );
    assert!(SyncYearsPolicy::parse("rolling:0").is_err());

    let mut env = BTreeMap::new();
    env.insert("GOOGLE_DRIVE_API_KEY".to_string(), "super-secret-api-key".to_string());
    env.insert("GOOGLE_DRIVE_CLIENT_SECRET".to_string(), "super-secret-client".to_string());
    env.insert("GOOGLE_DRIVE_REFRESH_TOKEN".to_string(), "super-secret-refresh".to_string());
    env.insert("OE_API_KEY".to_string(), "secret-api-key-val".to_string());
    env.insert("OE_ADMIN_API_KEY".to_string(), "secret-admin-key-val".to_string());

    let cfg = Config::from_lookup(|k| env.get(k).cloned()).expect("parse config");
    assert_eq!(
        cfg.file_id_overrides.get(&2025).map(String::as_str),
        Some("1v6LRphp2kYciU4SXp0PCjEMuev1bDejc")
    );
    assert_eq!(
        cfg.file_id_overrides.get(&2026).map(String::as_str),
        Some("1hnpbrUpBMS1TZI7IovfpKeZfWJH1Aptm")
    );

    let dbg = format!("{cfg:?}");
    assert!(!dbg.contains("super-secret-api-key"));
    assert!(!dbg.contains("super-secret-client"));
    assert!(!dbg.contains("super-secret-refresh"));
    assert!(!dbg.contains("secret-api-key-val"));
    assert!(!dbg.contains("secret-admin-key-val"));
}

#[tokio::test]
async fn sample_fixture_ingest_semantics_and_covering_index_plan() {
    let dir = TempDir::new().unwrap();
    let cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    let now = Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap();
    let db = Db::open_at(&cfg, now).await.unwrap();

    assert!(!db.is_ready());
    assert_eq!(db.health_snapshot().status, "warming_up");

    let csv_bytes = fs::read(sample_fixture_path()).unwrap();
    let out = ingest_csv_file(
        &db,
        &sample_fixture_path(),
        false,
        IngestMeta {
            source_year: 2026,
            drive_file_id: Some("1hnpbrUpBMS1TZI7IovfpKeZfWJH1Aptm".to_string()),
            file_name: "2026_LoL_esports_match_data_from_OraclesElixir.csv".to_string(),
            modified_time: Some("2026-03-17T00:00:00Z".to_string()),
            sha256: sha256_hex(&csv_bytes),
            file_size: csv_bytes.len() as i64,
            source_mode: "seed".to_string(),
            is_frozen: false,
            force: false,
            rolling_window: None,
        },
        now,
    )
    .await
    .unwrap();

    assert_eq!(out.game_count, 10);
    assert_eq!(out.row_count, 120);
    assert_eq!(out.dropped_games, 0);

    let snap = db.health_snapshot();
    assert!(snap.ready);
    assert_eq!(snap.status, "ok");
    assert_eq!(snap.games_total, 10);

    // Check LCK complete game (atakhans NULL, patch_prefix 26.1, riot_platform_game_id populated)
    let (patch_raw, patch_prefix, riot_id, blue_ata, label, has_early): (
        String,
        String,
        Option<String>,
        Option<i64>,
        String,
        i32,
    ) = db
        .read(|conn| {
            let r = conn.query_row(
                "SELECT patch_raw, patch_prefix, riot_platform_game_id, blue_atakhans,
                        tournament_label, has_early_stats
                 FROM games WHERE game_id = 'LOLTMNT03_337058'",
                [],
                |row| {
                    Ok((
                        row.get(0)?,
                        row.get(1)?,
                        row.get(2)?,
                        row.get(3)?,
                        row.get(4)?,
                        row.get(5)?,
                    ))
                },
            )?;
            Ok(r)
        })
        .await
        .unwrap();
    assert_eq!(patch_raw, "16.01");
    assert_eq!(patch_prefix, "26.1");
    assert_eq!(riot_id.as_deref(), Some("LOLTMNT03_337058"));
    assert_eq!(blue_ata, None);
    assert_eq!(label, "LCK 2026 Cup");
    assert_eq!(has_early, 1);

    // Check LIT complete game where atakhans = 0 is preserved as Some(0)
    let lit_ata: Option<i64> = db
        .read(|conn| {
            Ok(conn.query_row(
                "SELECT blue_atakhans FROM games WHERE game_id = 'LOLTMNT05_171038'",
                [],
                |r| r.get(0),
            )?)
        })
        .await
        .unwrap();
    assert_eq!(lit_ata, Some(0));

    // Check LPL partial game: riot_platform_game_id NULL, first_baron NULL on team_game_stats
    let (lpl_riot, lpl_early, lpl_fbaron_side, lpl_tgs_fbaron): (
        Option<String>,
        i32,
        String,
        Option<i64>,
    ) = db
        .read(|conn| {
            let (rid, he, fbs): (Option<String>, i32, String) = conn.query_row(
                "SELECT riot_platform_game_id, has_early_stats, first_baron_side
                 FROM games WHERE game_id = '13060-13060_game_1'",
                [],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )?;
            let fb: Option<i64> = conn.query_row(
                "SELECT first_baron FROM team_game_stats
                 WHERE game_id = '13060-13060_game_1' AND side = 'blue'",
                [],
                |r| r.get(0),
            )?;
            Ok((rid, he, fbs, fb))
        })
        .await
        .unwrap();
    assert_eq!(lpl_riot, None);
    assert_eq!(lpl_early, 0);
    assert_eq!(lpl_fbaron_side, "unknown");
    assert_eq!(lpl_tgs_fbaron, None);

    // Check blank bans skipped cleanly (LOLTMNT03_338569 Red has blank ban1 & ban2)
    let (red_bans_json, empty_draft_count): (String, i64) = db
        .read(|conn| {
            let rb: String = conn.query_row(
                "SELECT red_bans_json FROM games WHERE game_id = 'LOLTMNT03_338569'",
                [],
                |r| r.get(0),
            )?;
            let empty_cnt: i64 = conn.query_row(
                "SELECT COUNT(*) FROM game_drafts WHERE champion_norm = '' OR champion = ''",
                [],
                |r| r.get(0),
            )?;
            Ok((rb, empty_cnt))
        })
        .await
        .unwrap();
    assert_eq!(red_bans_json, r#"["Orianna","Lulu","Azir"]"#);
    assert_eq!(empty_draft_count, 0);

    // Check EXPLAIN QUERY PLAN uses covering index idx_drafts_meta_cover
    let plan_details: Vec<String> = db
        .read(|conn| {
            let mut stmt = conn.prepare(
                "EXPLAIN QUERY PLAN
                 SELECT champion_norm, action, COUNT(DISTINCT game_id), SUM(won)
                 FROM game_drafts
                 WHERE patch_prefix = '26.1'
                 GROUP BY champion_norm, action",
            )?;
            let details = stmt
                .query_map([], |r| r.get::<_, String>(3))?
                .collect::<Result<Vec<_>, _>>()?;
            Ok(details)
        })
        .await
        .unwrap();
    assert!(
        plan_details
            .iter()
            .any(|d| d.contains("COVERING INDEX idx_drafts_meta_cover")),
        "expected COVERING INDEX idx_drafts_meta_cover in plan: {plan_details:?}"
    );

    // Check entity_directory populated
    let ent_count: i64 = db
        .read(|conn| Ok(conn.query_row("SELECT COUNT(*) FROM entity_directory", [], |r| r.get(0))?))
        .await
        .unwrap();
    assert!(ent_count > 50);

    db.close().await;
}

#[tokio::test]
async fn db_user_version_mismatch_recreates_and_cleans_orphans() {
    let dir = TempDir::new().unwrap();
    let db_path = dir.path().join("oe.sqlite3");
    let tmp_dir = dir.path().join("tmp");
    fs::create_dir_all(&tmp_dir).unwrap();
    let stale_file = tmp_dir.join("orphan.tmp");
    fs::write(&stale_file, b"leftover").unwrap();

    // Create DB with outdated schema user_version = 1
    {
        let conn = rusqlite::Connection::open(&db_path).unwrap();
        conn.execute_batch(
            "CREATE TABLE legacy_tbl (id INT); PRAGMA user_version = 1;",
        )
        .unwrap();
    }

    let cfg = Config::test_default(db_path.clone());
    let now = Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap();
    let db = Db::open_at(&cfg, now).await.unwrap();
    assert!(!stale_file.exists(), "startup must clean tmp/*");

    let (uv, has_legacy): (i32, i64) = db
        .read(|conn| {
            let uv: i32 = conn.query_row("PRAGMA user_version", [], |r| r.get(0))?;
            let legacy: i64 = conn.query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE name = 'legacy_tbl'",
                [],
                |r| r.get(0),
            )?;
            Ok((uv, legacy))
        })
        .await
        .unwrap();
    assert_eq!(uv, SCHEMA_USER_VERSION);
    assert_eq!(has_legacy, 0);

    // Insert an orphaned 'running' sync_run and reopen
    db.write(|conn| {
        conn.execute(
            "INSERT INTO sync_runs (trigger, status, years_checked, years_updated, started_at)
             VALUES ('manual', 'running', '[]', '[]', '2026-03-17 11:00:00')",
            [],
        )?;
        Ok(())
    })
    .await
    .unwrap();
    db.close().await;

    let db2 = Db::open_at(&cfg, now).await.unwrap();
    let status: String = db2
        .read(|conn| {
            Ok(conn.query_row(
                "SELECT status FROM sync_runs ORDER BY run_id DESC LIMIT 1",
                [],
                |r| r.get(0),
            )?)
        })
        .await
        .unwrap();
    assert_eq!(status, "aborted");
    db2.close().await;
}

#[tokio::test]
async fn source_year_swap_isolation_and_drop_guard() {
    let dir = TempDir::new().unwrap();
    let cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    let now = Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap();
    let db = Db::open_at(&cfg, now).await.unwrap();

    // 2025 file contains a game whose CSV year column is 2026 (real OE behavior!)
    let csv_2025 = generate_synthetic_csv("Y25", 10, 2026, "2025-12-20", "LCK", "2025Team");
    let path_2025 = dir.path().join("2025.csv");
    fs::write(&path_2025, &csv_2025).unwrap();

    let csv_2026_v1 = generate_synthetic_csv("Y26A", 10, 2026, "2026-02-10", "LCK", "2026TeamA");
    let path_2026_v1 = dir.path().join("2026_v1.csv");
    fs::write(&path_2026_v1, &csv_2026_v1).unwrap();

    ingest_csv_file(
        &db,
        &path_2025,
        false,
        IngestMeta {
            source_year: 2025,
            drive_file_id: None,
            file_name: "2025.csv".to_string(),
            modified_time: None,
            sha256: sha256_hex(csv_2025.as_bytes()),
            file_size: csv_2025.len() as i64,
            source_mode: "seed".to_string(),
            is_frozen: false,
            force: false,
            rolling_window: None,
        },
        now,
    )
    .await
    .unwrap();

    ingest_csv_file(
        &db,
        &path_2026_v1,
        false,
        IngestMeta {
            source_year: 2026,
            drive_file_id: None,
            file_name: "2026.csv".to_string(),
            modified_time: None,
            sha256: sha256_hex(csv_2026_v1.as_bytes()),
            file_size: csv_2026_v1.len() as i64,
            source_mode: "seed".to_string(),
            is_frozen: false,
            force: false,
            rolling_window: None,
        },
        now,
    )
    .await
    .unwrap();

    // Abnormal >50% drop (10 -> 2) rejected when force=false
    let csv_2026_small =
        generate_synthetic_csv("Y26S", 2, 2026, "2026-03-01", "LCK", "2026Small");
    let path_2026_small = dir.path().join("2026_small.csv");
    fs::write(&path_2026_small, &csv_2026_small).unwrap();

    let drop_err = ingest_csv_file(
        &db,
        &path_2026_small,
        false,
        IngestMeta {
            source_year: 2026,
            drive_file_id: None,
            file_name: "2026.csv".to_string(),
            modified_time: None,
            sha256: sha256_hex(csv_2026_small.as_bytes()),
            file_size: csv_2026_small.len() as i64,
            source_mode: "seed".to_string(),
            is_frozen: false,
            force: false,
            rolling_window: None,
        },
        now,
    )
    .await;
    assert!(matches!(drop_err, Err(IngestError::AbnormalGameCountDrop { .. })));

    // Swap 2026 with new 12 games: 2025 games (even with season_year=2026!) must remain untouched
    let csv_2026_v2 = generate_synthetic_csv("Y26B", 12, 2027, "2026-03-10", "LCK", "2026TeamB");
    let path_2026_v2 = dir.path().join("2026_v2.csv");
    fs::write(&path_2026_v2, &csv_2026_v2).unwrap();

    ingest_csv_file(
        &db,
        &path_2026_v2,
        false,
        IngestMeta {
            source_year: 2026,
            drive_file_id: None,
            file_name: "2026.csv".to_string(),
            modified_time: None,
            sha256: sha256_hex(csv_2026_v2.as_bytes()),
            file_size: csv_2026_v2.len() as i64,
            source_mode: "seed".to_string(),
            is_frozen: false,
            force: false,
            rolling_window: None,
        },
        now,
    )
    .await
    .unwrap();

    let (cnt_2025, cnt_2026, cnt_old_2026): (i64, i64, i64) = db
        .read(|conn| {
            let c25: i64 = conn.query_row(
                "SELECT COUNT(*) FROM games WHERE source_year = 2025",
                [],
                |r| r.get(0),
            )?;
            let c26: i64 = conn.query_row(
                "SELECT COUNT(*) FROM games WHERE source_year = 2026",
                [],
                |r| r.get(0),
            )?;
            let old: i64 = conn.query_row(
                "SELECT COUNT(*) FROM games WHERE game_id LIKE 'LOLTMNT99_Y26A_%'",
                [],
                |r| r.get(0),
            )?;
            Ok((c25, c26, old))
        })
        .await
        .unwrap();
    assert_eq!(cnt_2025, 10);
    assert_eq!(cnt_2026, 12);
    assert_eq!(cnt_old_2026, 0);

    db.close().await;
}

#[tokio::test]
async fn clock_rollover_2026_to_2027_and_staleness_degraded() {
    let server = MockServer::start().await;
    let dir = TempDir::new().unwrap();
    let clock = Arc::new(FixedClock::new(
        Utc.with_ymd_and_hms(2026, 12, 20, 10, 0, 0).unwrap(),
    ));

    let mut cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    cfg.sync_years = SyncYearsPolicy::Rolling(2);
    cfg.google_drive_client_id = Some("cid".to_string());
    cfg.google_drive_client_secret = Some("csec".to_string());
    cfg.google_drive_refresh_token = Some("rtok".to_string());
    cfg.drive_api_base_url = server.uri();
    cfg.oauth_token_url = format!("{}/token", server.uri());
    let cfg = Arc::new(cfg);

    let db = Db::open_at(&cfg, clock.now()).await.unwrap();
    let controller = SyncController::new(Arc::clone(&cfg), db.clone(), clock.clone()).unwrap();

    let csv_2025 = generate_synthetic_csv("R25", 105, 2025, "2025-11-01", "LCK", "Only2025");
    let csv_2026 = generate_synthetic_csv("R26", 105, 2026, "2026-12-19", "LCK", "Team2026");
    let sha_25 = sha256_hex(csv_2025.as_bytes());
    let sha_26 = sha256_hex(csv_2026.as_bytes());

    Mock::given(method("POST"))
        .and(path("/token"))
        .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
            "access_token": "tok_rollover",
            "expires_in": 3600
        })))
        .mount(&server)
        .await;

    Mock::given(method("GET"))
        .and(path("/drive/v3/files/id_2025"))
        .respond_with(
            ResponseTemplate::new(200)
                .insert_header("content-type", "text/csv")
                .set_body_string(csv_2025.clone()),
        )
        .mount(&server)
        .await;

    Mock::given(method("GET"))
        .and(path("/drive/v3/files/id_2026"))
        .respond_with(
            ResponseTemplate::new(200)
                .insert_header("content-type", "text/csv")
                .set_body_string(csv_2026.clone()),
        )
        .mount(&server)
        .await;

    // Phase 1: Dec 2026 -> 2025 & 2026 synced (105 games each)
    {
        let _list_guard = Mock::given(method("GET"))
            .and(path("/drive/v3/files"))
            .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
                "files": [
                    {
                        "id": "id_2025",
                        "name": "2025_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2025.len().to_string(),
                        "modifiedTime": "2025-11-02T00:00:00Z",
                        "sha256Checksum": sha_25
                    },
                    {
                        "id": "id_2026",
                        "name": "2026_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2026.len().to_string(),
                        "modifiedTime": "2026-12-19T12:00:00Z",
                        "sha256Checksum": sha_26
                    }
                ]
            })))
            .mount_as_scoped(&server)
            .await;

        let res = controller.sync_once("startup", None, false).await.unwrap();
        assert_eq!(res.status, "ok");
        assert_eq!(res.years_updated, vec![2025, 2026]);
    }

    // Phase 2: Jan 5, 2027 -> 2027 appears with only 12 games (< 100); 2025 MUST NOT be deleted!
    clock.set(Utc.with_ymd_and_hms(2027, 1, 5, 10, 0, 0).unwrap());
    assert!(
        !is_eligible_for_zero_key_freeze(2026, clock.now(), Some("2026-12-19T12:00:00Z"), "2026-12-20 10:00:00"),
        "2026 must NOT freeze before Feb 15, 2027"
    );

    let csv_2027_early = generate_synthetic_csv("R27E", 12, 2027, "2027-01-04", "LCK", "Team2027");
    let sha_27_early = sha256_hex(csv_2027_early.as_bytes());
    {
        let _dl_guard = Mock::given(method("GET"))
            .and(path("/drive/v3/files/id_2027"))
            .respond_with(
                ResponseTemplate::new(200)
                    .insert_header("content-type", "text/csv")
                    .set_body_string(csv_2027_early.clone()),
            )
            .mount_as_scoped(&server)
            .await;

        let _list_guard = Mock::given(method("GET"))
            .and(path("/drive/v3/files"))
            .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
                "files": [
                    {
                        "id": "id_2025",
                        "name": "2025_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2025.len().to_string(),
                        "modifiedTime": "2025-11-02T00:00:00Z",
                        "sha256Checksum": sha_25
                    },
                    {
                        "id": "id_2026",
                        "name": "2026_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2026.len().to_string(),
                        "modifiedTime": "2026-12-19T12:00:00Z",
                        "sha256Checksum": sha_26
                    },
                    {
                        "id": "id_2027",
                        "name": "2027_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2027_early.len().to_string(),
                        "modifiedTime": "2027-01-04T12:00:00Z",
                        "sha256Checksum": sha_27_early
                    }
                ]
            })))
            .mount_as_scoped(&server)
            .await;

        let res = controller.sync_once("scheduled", None, false).await.unwrap();
        assert_eq!(res.status, "ok");
        assert_eq!(res.years_updated, vec![2027]);
    }

    let years_in_db: Vec<i32> = db
        .read(|conn| {
            let mut stmt = conn.prepare("SELECT source_year FROM sync_files ORDER BY source_year")?;
            let rows = stmt
                .query_map([], |r| r.get(0))?
                .collect::<Result<Vec<_>, _>>()?;
            Ok(rows)
        })
        .await
        .unwrap();
    assert_eq!(years_in_db, vec![2025, 2026, 2027]);

    // Phase 3: Feb 20, 2027 -> freeze eligible for 2026, AND 2027 reaches 105 games -> 2025 is pruned!
    clock.set(Utc.with_ymd_and_hms(2027, 2, 20, 10, 0, 0).unwrap());
    assert!(is_eligible_for_zero_key_freeze(
        2026,
        clock.now(),
        Some("2026-12-19T12:00:00Z"),
        "2026-12-20 10:00:00"
    ));

    let csv_2027_mature =
        generate_synthetic_csv("R27M", 105, 2027, "2027-02-19", "LCK", "Team2027");
    let sha_27_mature = sha256_hex(csv_2027_mature.as_bytes());
    {
        let _dl_guard = Mock::given(method("GET"))
            .and(path("/drive/v3/files/id_2027"))
            .respond_with(
                ResponseTemplate::new(200)
                    .insert_header("content-type", "text/csv")
                    .set_body_string(csv_2027_mature.clone()),
            )
            .mount_as_scoped(&server)
            .await;

        let _list_guard = Mock::given(method("GET"))
            .and(path("/drive/v3/files"))
            .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
                "files": [
                    {
                        "id": "id_2025",
                        "name": "2025_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2025.len().to_string(),
                        "modifiedTime": "2025-11-02T00:00:00Z",
                        "sha256Checksum": sha_25
                    },
                    {
                        "id": "id_2026",
                        "name": "2026_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2026.len().to_string(),
                        "modifiedTime": "2026-12-19T12:00:00Z",
                        "sha256Checksum": sha_26
                    },
                    {
                        "id": "id_2027",
                        "name": "2027_LoL_esports_match_data_from_OraclesElixir.csv",
                        "size": csv_2027_mature.len().to_string(),
                        "modifiedTime": "2027-02-19T12:00:00Z",
                        "sha256Checksum": sha_27_mature
                    }
                ]
            })))
            .mount_as_scoped(&server)
            .await;

        let res = controller.sync_once("scheduled", None, false).await.unwrap();
        assert_eq!(res.status, "ok");
    }

    let (years_after, old_entity_exists): (Vec<i32>, i64) = db
        .read(|conn| {
            let mut stmt = conn.prepare("SELECT source_year FROM sync_files ORDER BY source_year")?;
            let years = stmt
                .query_map([], |r| r.get(0))?
                .collect::<Result<Vec<_>, _>>()?;
            let ent: i64 = conn.query_row(
                "SELECT COUNT(*) FROM entity_directory WHERE norm_name = 'alpha only2025'",
                [],
                |r| r.get(0),
            )?;
            Ok((years, ent))
        })
        .await
        .unwrap();
    assert_eq!(years_after, vec![2026, 2027]);
    assert_eq!(old_entity_exists, 0);

    // Advance clock > OE_STALE_DAYS (4d) -> HealthSnapshot flips to degraded
    clock.advance(chrono::Duration::days(6));
    let stale_snap = db.evaluate_staleness(clock.now()).await;
    assert_eq!(stale_snap.status, "degraded");
    assert!(stale_snap.ready);
    assert!(stale_snap.last_error.is_some());

    db.close().await;
}

#[tokio::test]
async fn drive_oauth2_403_copy_download_delete_and_error_cleanup() {
    let server = MockServer::start().await;
    let dir = TempDir::new().unwrap();
    let clock = Arc::new(FixedClock::new(
        Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap(),
    ));

    let mut cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    cfg.google_drive_client_id = Some("cid".to_string());
    cfg.google_drive_client_secret = Some("csec".to_string());
    cfg.google_drive_refresh_token = Some("rtok".to_string());
    cfg.drive_api_base_url = server.uri();
    cfg.oauth_token_url = format!("{}/token", server.uri());
    let cfg = Arc::new(cfg);

    let fixture_bytes = fs::read(sample_fixture_path()).unwrap();
    let fixture_sha = sha256_hex(&fixture_bytes);

    Mock::given(method("POST"))
        .and(path("/token"))
        .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
            "access_token": "tok_copy_test",
            "expires_in": 3600
        })))
        .mount(&server)
        .await;

    Mock::given(method("GET"))
        .and(path("/drive/v3/files"))
        .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
            "files": [{
                "id": "file_2026_quota",
                "name": "2026_LoL_esports_match_data_from_OraclesElixir.csv",
                "size": fixture_bytes.len().to_string(),
                "modifiedTime": "2026-03-17T00:00:00Z",
                "sha256Checksum": fixture_sha
            }]
        })))
        .mount(&server)
        .await;

    // Direct alt=media returns 403 downloadQuotaExceeded
    Mock::given(method("GET"))
        .and(path("/drive/v3/files/file_2026_quota"))
        .and(query_param("alt", "media"))
        .respond_with(ResponseTemplate::new(403).set_body_string(
            r#"{"error":{"errors":[{"reason":"downloadQuotaExceeded"}]}}"#,
        ))
        .mount(&server)
        .await;

    // Case 1: Copy succeeds, download succeeds, DELETE called exactly once
    {
        let _copy_m = Mock::given(method("POST"))
            .and(path("/drive/v3/files/file_2026_quota/copy"))
            .and(header("authorization", "Bearer tok_copy_test"))
            .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
                "id": "copy_ok_1"
            })))
            .expect(1)
            .mount_as_scoped(&server)
            .await;

        let _dl_m = Mock::given(method("GET"))
            .and(path("/drive/v3/files/copy_ok_1"))
            .and(query_param("alt", "media"))
            .respond_with(
                ResponseTemplate::new(200)
                    .insert_header("content-type", "text/csv")
                    .set_body_bytes(fixture_bytes.clone()),
            )
            .expect(1)
            .mount_as_scoped(&server)
            .await;

        let _del_m = Mock::given(method("DELETE"))
            .and(path("/drive/v3/files/copy_ok_1"))
            .and(header("authorization", "Bearer tok_copy_test"))
            .respond_with(ResponseTemplate::new(204))
            .expect(1)
            .mount_as_scoped(&server)
            .await;

        let db = Db::open_at(&cfg, clock.now()).await.unwrap();
        let controller = SyncController::new(Arc::clone(&cfg), db.clone(), clock.clone()).unwrap();
        let summary = controller.sync_once("manual", None, false).await.unwrap();
        assert_eq!(summary.status, "ok");

        let mode: String = db
            .read(|conn| {
                Ok(conn.query_row(
                    "SELECT source_mode FROM sync_files WHERE source_year = 2026",
                    [],
                    |r| r.get(0),
                )?)
            })
            .await
            .unwrap();
        assert_eq!(mode, "oauth2_copy");
        db.close().await;
    }

    // Case 2: Copy succeeds, download returns HTTP 500 -> DELETE MUST STILL BE CALLED!
    {
        let _copy_m = Mock::given(method("POST"))
            .and(path("/drive/v3/files/file_2026_quota/copy"))
            .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
                "id": "copy_err_2"
            })))
            .expect(1)
            .mount_as_scoped(&server)
            .await;

        let _dl_m = Mock::given(method("GET"))
            .and(path("/drive/v3/files/copy_err_2"))
            .and(query_param("alt", "media"))
            .respond_with(ResponseTemplate::new(500).set_body_string("upstream failure"))
            .expect(1)
            .mount_as_scoped(&server)
            .await;

        let _del_m = Mock::given(method("DELETE"))
            .and(path("/drive/v3/files/copy_err_2"))
            .respond_with(ResponseTemplate::new(204))
            .expect(1)
            .mount_as_scoped(&server)
            .await;

        let client = DriveClient::new(Arc::clone(&cfg), clock.clone()).unwrap();
        let disc = client.discover_files().await.unwrap();
        let meta = disc.files.get(&2026).unwrap();
        let dst = dir.path().join("failed_copy.csv");
        let err = client.download_csv_to_path(meta, &dst).await;
        assert!(err.is_err());
        assert!(!dst.exists());
    }
}

#[tokio::test]
async fn html_poisoning_and_truncated_stream_rejected_even_under_force() {
    let server = MockServer::start().await;
    let dir = TempDir::new().unwrap();
    let clock = Arc::new(FixedClock::new(
        Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap(),
    ));

    let mut cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    cfg.google_drive_client_id = Some("cid".to_string());
    cfg.google_drive_client_secret = Some("csec".to_string());
    cfg.google_drive_refresh_token = Some("rtok".to_string());
    cfg.drive_api_base_url = server.uri();
    cfg.oauth_token_url = format!("{}/token", server.uri());
    let cfg = Arc::new(cfg);

    let db = Db::open_at(&cfg, clock.now()).await.unwrap();
    let fixture_bytes = fs::read(sample_fixture_path()).unwrap();
    ingest_csv_file(
        &db,
        &sample_fixture_path(),
        false,
        IngestMeta {
            source_year: 2026,
            drive_file_id: Some("file_2026".to_string()),
            file_name: "2026_LoL_esports_match_data_from_OraclesElixir.csv".to_string(),
            modified_time: None,
            sha256: sha256_hex(&fixture_bytes),
            file_size: fixture_bytes.len() as i64,
            source_mode: "seed".to_string(),
            is_frozen: false,
            force: false,
            rolling_window: None,
        },
        clock.now(),
    )
    .await
    .unwrap();

    Mock::given(method("POST"))
        .and(path("/token"))
        .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
            "access_token": "tok_guard",
            "expires_in": 3600
        })))
        .mount(&server)
        .await;

    let controller = SyncController::new(Arc::clone(&cfg), db.clone(), clock.clone()).unwrap();

    // 1. HTML 200 poisoning rejected unconditionally even when force=true
    {
        let _list_m = Mock::given(method("GET"))
            .and(path("/drive/v3/files"))
            .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
                "files": [{
                    "id": "file_html",
                    "name": "2026_LoL_esports_match_data_from_OraclesElixir.csv",
                    "size": "100",
                    "sha256Checksum": null
                }]
            })))
            .mount_as_scoped(&server)
            .await;

        let _dl_m = Mock::given(method("GET"))
            .and(path("/drive/v3/files/file_html"))
            .respond_with(
                ResponseTemplate::new(200).set_body_raw(
                    "<!DOCTYPE html><html><body>Drive Error</body></html>",
                    "text/html; charset=utf-8",
                ),
            )
            .mount_as_scoped(&server)
            .await;

        let res = controller
            .sync_once("manual", Some(vec![2026]), true)
            .await
            .unwrap();
        assert_eq!(res.status, "failed");
        assert!(res.years_updated.is_empty());
        assert_eq!(db.health_snapshot().games_total, 10);
    }

    // 2. Checksum mismatch / truncated payload rejected unconditionally even when force=true
    {
        let _list_m = Mock::given(method("GET"))
            .and(path("/drive/v3/files"))
            .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
                "files": [{
                    "id": "file_trunc",
                    "name": "2026_LoL_esports_match_data_from_OraclesElixir.csv",
                    "size": fixture_bytes.len().to_string(),
                    "sha256Checksum": sha256_hex(&fixture_bytes)
                }]
            })))
            .mount_as_scoped(&server)
            .await;

        let _dl_m = Mock::given(method("GET"))
            .and(path("/drive/v3/files/file_trunc"))
            .respond_with(
                ResponseTemplate::new(200)
                    .insert_header("content-type", "text/csv")
                    .set_body_bytes(fixture_bytes[..512].to_vec()),
            )
            .mount_as_scoped(&server)
            .await;

        let res = controller
            .sync_once("manual", Some(vec![2026]), true)
            .await
            .unwrap();
        assert_eq!(res.status, "failed");
        assert!(res.years_updated.is_empty());
        assert_eq!(db.health_snapshot().games_total, 10);
    }

    db.close().await;
}

#[tokio::test]
async fn api_key_quota_shifts_poll_interval_to_6h_and_usercontent_uuid_flow() {
    let server = MockServer::start().await;
    let dir = TempDir::new().unwrap();
    let clock = Arc::new(FixedClock::new(
        Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap(),
    ));

    let mut cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    cfg.google_drive_api_key = Some("fake-api-key-never-log".to_string());
    cfg.poll_interval_minutes = 60;
    cfg.zero_key_poll_hours = 6;
    cfg.drive_api_base_url = server.uri();
    cfg.drive_embed_base_url = server.uri();
    cfg.drive_usercontent_url = format!("{}/download", server.uri());
    let cfg = Arc::new(cfg);

    let db = Db::open_at(&cfg, clock.now()).await.unwrap();
    let controller = SyncController::new(Arc::clone(&cfg), db.clone(), clock.clone()).unwrap();
    assert_eq!(controller.effective_poll_interval(), Duration::from_secs(3600));

    let fixture_bytes = fs::read(sample_fixture_path()).unwrap();
    let fixture_sha = sha256_hex(&fixture_bytes);

    Mock::given(method("GET"))
        .and(path("/drive/v3/files"))
        .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({
            "files": [{
                "id": "file_2026_ak",
                "name": "2026_LoL_esports_match_data_from_OraclesElixir.csv",
                "size": fixture_bytes.len().to_string(),
                "sha256Checksum": fixture_sha
            }]
        })))
        .mount(&server)
        .await;

    // API key alt=media returns 403 downloadQuotaExceeded
    Mock::given(method("GET"))
        .and(path("/drive/v3/files/file_2026_ak"))
        .respond_with(ResponseTemplate::new(403).set_body_string(
            r#"{"error":{"errors":[{"reason":"downloadQuotaExceeded"}]}}"#,
        ))
        .mount(&server)
        .await;

    // Zero-key usercontent also hits 403 quota -> shifts to 6h poll and records quota_exceeded
    {
        let _uc_quota = Mock::given(method("GET"))
            .and(path("/download"))
            .respond_with(ResponseTemplate::new(403).set_body_string("quota exceeded"))
            .mount_as_scoped(&server)
            .await;

        let res = controller.sync_once("scheduled", None, false).await.unwrap();
        assert_eq!(res.status, "quota_exceeded");
        assert!(controller.is_quota_shifted());
        assert_eq!(
            controller.effective_poll_interval(),
            Duration::from_secs(6 * 3600)
        );
    }

    // Now test zero-key usercontent confirm-form uuid flow succeeding!
    {
        let confirm_html = format!(
            r#"<html><body><form id="download-form" action="{}/download" method="get"><input type="hidden" name="uuid" value="uuid-999"></form></body></html>"#,
            server.uri()
        );
        let _uc_step1 = Mock::given(method("GET"))
            .and(path("/download"))
            .and(query_param("confirm", "t"))
            .respond_with(
                ResponseTemplate::new(200).set_body_raw(confirm_html, "text/html; charset=utf-8"),
            )
            .up_to_n_times(1)
            .mount_as_scoped(&server)
            .await;

        let _uc_step2 = Mock::given(method("GET"))
            .and(path("/download"))
            .and(query_param("uuid", "uuid-999"))
            .respond_with(
                ResponseTemplate::new(200).set_body_raw(fixture_bytes.clone(), "text/csv"),
            )
            .expect(1)
            .mount_as_scoped(&server)
            .await;

        let res = controller.sync_once("manual", None, false).await.unwrap();
        assert_eq!(res.status, "ok", "sync error: {:?}", res.error_message);
        assert_eq!(db.health_snapshot().games_total, 10);
    }

    db.close().await;
}

#[tokio::test]
async fn trigger_cooldown_and_gzip_import_stream() {
    let server = MockServer::start().await;
    Mock::given(method("GET"))
        .respond_with(ResponseTemplate::new(500))
        .mount(&server)
        .await;

    let dir = TempDir::new().unwrap();
    let clock = Arc::new(FixedClock::new(
        Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap(),
    ));
    let mut cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    cfg.sync_cooldown_sec = 60;
    cfg.file_id_overrides.clear();
    cfg.drive_embed_base_url = server.uri();
    let cfg = Arc::new(cfg);

    let db = Db::open_at(&cfg, clock.now()).await.unwrap();
    let controller = Arc::new(SyncController::new(Arc::clone(&cfg), db.clone(), clock.clone()).unwrap());

    // 1. Gzip streaming admin import
    let csv_bytes = fs::read(sample_fixture_path()).unwrap();
    let mut enc = GzEncoder::new(Vec::new(), Compression::default());
    enc.write_all(&csv_bytes).unwrap();
    let gz_bytes = enc.finish().unwrap();

    let body_stream = stream::iter(vec![Ok::<Bytes, std::io::Error>(Bytes::from(gz_bytes))]);
    let imp = controller
        .import_upload_stream(2026, false, true, body_stream)
        .await
        .unwrap();
    assert_eq!(imp.game_count, 10);
    assert_eq!(imp.row_count, 120);
    assert_eq!(imp.sha256, sha256_hex(&csv_bytes));
    assert!(db.is_ready());

    // 2. Manual trigger validation (400) before cooldown
    let bad = controller
        .trigger_manual(TriggerRequest {
            years: Some(vec![1999]),
            force: false,
        })
        .await;
    assert_eq!(bad.unwrap_err().status, axum::http::StatusCode::BAD_REQUEST);

    // 3. First trigger accepted -> wait for background lock release -> second trigger hits 429 cooldown
    let ok1 = controller
        .trigger_manual(TriggerRequest {
            years: Some(vec![2026]),
            force: false,
        })
        .await
        .unwrap();
    assert!(ok1.accepted);

    // Wait briefly for background task to release single-flight lock
    for _ in 0..50 {
        if !controller.is_running() {
            break;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }

    let cd = controller
        .trigger_manual(TriggerRequest {
            years: Some(vec![2026]),
            force: false,
        })
        .await
        .unwrap_err();
    assert_eq!(cd.status, axum::http::StatusCode::TOO_MANY_REQUESTS);
    assert!(cd.retry_after_sec.unwrap_or(0) >= 1);

    // Advance clock past cooldown -> trigger accepted again
    clock.advance(chrono::Duration::seconds(61));
    let ok2 = controller
        .trigger_manual(TriggerRequest {
            years: Some(vec![2026]),
            force: false,
        })
        .await
        .unwrap();
    assert!(ok2.accepted);

    for _ in 0..50 {
        if !controller.is_running() {
            break;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }

    db.close().await;
}

#[tokio::test]
async fn complete_zero_baron_firstbaron_and_truncated_games_threshold_and_seed_dir() {
    let dir = TempDir::new().unwrap();
    let mut cfg = Config::test_default(dir.path().join("oe.sqlite3"));
    let seed_dir = dir.path().join("seed");
    fs::create_dir_all(&seed_dir).unwrap();
    cfg.seed_dir = seed_dir.clone();
    let cfg = Arc::new(cfg);

    let clock = Arc::new(FixedClock::new(
        Utc.with_ymd_and_hms(2026, 3, 17, 12, 0, 0).unwrap(),
    ));
    let db = Db::open_at(&cfg, clock.now()).await.unwrap();

    // Build a complete 0-baron game with blank firstbaron (must set first_baron=0 on team_game_stats)
    let fixture = fs::read_to_string(sample_fixture_path()).unwrap();
    let mut lines = fixture.lines();
    let header = lines.next().unwrap();
    let headers: Vec<&str> = header.split(',').collect();
    let idx_firstbaron = headers.iter().position(|&h| h == "firstbaron").unwrap();
    let idx_barons = headers.iter().position(|&h| h == "barons").unwrap();
    let idx_opp_barons = headers.iter().position(|&h| h == "opp_barons").unwrap();

    let mut zero_baron_csv = format!("{header}\n");
    for row in lines.take(12) {
        let mut fields: Vec<String> = row.split(',').map(str::to_string).collect();
        fields[0] = "LOLTMNT99_ZERO_BARON_1".to_string();
        if fields[12] == "team" {
            fields[idx_firstbaron].clear();
            fields[idx_barons] = "0".to_string();
            fields[idx_opp_barons] = "0".to_string();
        }
        zero_baron_csv.push_str(&fields.join(","));
        zero_baron_csv.push('\n');
    }

    let seed_file = seed_dir.join("2026_seed_fixture.csv");
    fs::write(&seed_file, &zero_baron_csv).unwrap();

    let controller = SyncController::new(Arc::clone(&cfg), db.clone(), clock.clone()).unwrap();
    let imported1 = controller.import_seed_dir().await.unwrap();
    assert_eq!(imported1.len(), 1);
    assert_eq!(imported1[0].game_count, 1);

    // Re-running seed import with same SHA skips cleanly
    let imported2 = controller.import_seed_dir().await.unwrap();
    assert!(imported2.is_empty());

    let (blue_fb, red_fb, game_fbs): (Option<i64>, Option<i64>, String) = db
        .read(|conn| {
            let b: Option<i64> = conn.query_row(
                "SELECT first_baron FROM team_game_stats
                 WHERE game_id = 'LOLTMNT99_ZERO_BARON_1' AND side = 'blue'",
                [],
                |r| r.get(0),
            )?;
            let r: Option<i64> = conn.query_row(
                "SELECT first_baron FROM team_game_stats
                 WHERE game_id = 'LOLTMNT99_ZERO_BARON_1' AND side = 'red'",
                [],
                |r| r.get(0),
            )?;
            let s: String = conn.query_row(
                "SELECT first_baron_side FROM games WHERE game_id = 'LOLTMNT99_ZERO_BARON_1'",
                [],
                |r| r.get(0),
            )?;
            Ok((b, r, s))
        })
        .await
        .unwrap();
    assert_eq!(blue_fb, Some(0));
    assert_eq!(red_fb, Some(0));
    assert_eq!(game_fbs, "unknown");

    // Truncated CSV exceeding dropped_games threshold (> max(5, 2% * total)) must fail even with force=true
    let mut bad_csv = format!("{header}\n");
    let valid_1 = generate_synthetic_csv("OKG", 1, 2026, "2026-03-17", "LCK", "OkTeam");
    bad_csv.push_str(valid_1.lines().skip(1).collect::<Vec<_>>().join("\n").as_str());
    bad_csv.push('\n');
    let sample_row = valid_1.lines().nth(1).unwrap();
    for k in 0..7 {
        let mut fields: Vec<String> = sample_row.split(',').map(str::to_string).collect();
        fields[0] = format!("LOLTMNT99_TRUNC_{k}");
        bad_csv.push_str(&fields.join(","));
        bad_csv.push('\n');
    }
    let bad_path = dir.path().join("bad_trunc.csv");
    fs::write(&bad_path, &bad_csv).unwrap();
    let res = ingest_csv_file(
        &db,
        &bad_path,
        false,
        IngestMeta {
            source_year: 2026,
            drive_file_id: None,
            file_name: "bad_trunc.csv".to_string(),
            modified_time: None,
            sha256: sha256_hex(bad_csv.as_bytes()),
            file_size: bad_csv.len() as i64,
            source_mode: "import".to_string(),
            is_frozen: false,
            force: true,
            rolling_window: None,
        },
        clock.now(),
    )
    .await;
    assert!(matches!(
        res,
        Err(IngestError::Csv(
            oe_api::sync::csv_stream::CsvStreamError::TooManyDroppedGames {
                dropped_games: 7,
                valid_games: 1
            }
        ))
    ));

    db.close().await;
}

