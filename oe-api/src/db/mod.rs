pub mod ingest;
pub mod queries;
pub mod ratings;
pub mod schema;

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use arc_swap::ArcSwap;
use chrono::{DateTime, NaiveDateTime, Utc};
use rusqlite::OpenFlags;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;

use crate::config::Config;
use crate::error::ApiError;

const SQLITE_SOFT_HEAP_LIMIT_BYTES: i64 = 96 * 1024 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct HealthSnapshot {
    pub status: String,
    pub ready: bool,
    pub games_total: i64,
    pub data_as_of: Option<String>,
    pub last_synced_at: Option<String>,
    pub sync_version: u64,
    pub last_error: Option<String>,
}

impl HealthSnapshot {
    pub fn warming_up() -> Self {
        Self {
            status: "warming_up".to_string(),
            ready: false,
            games_total: 0,
            data_as_of: None,
            last_synced_at: None,
            sync_version: 0,
            last_error: None,
        }
    }
}

#[derive(Clone)]
pub struct Db {
    write_conn: tokio_rusqlite::Connection,
    read_pool: Arc<[tokio_rusqlite::Connection; 2]>,
    read_rr: Arc<AtomicUsize>,
    health: Arc<ArcSwap<HealthSnapshot>>,
    sync_version: Arc<AtomicU64>,
    consecutive_failures: Arc<AtomicUsize>,
    db_path: PathBuf,
    tmp_dir: PathBuf,
    stale_days: u32,
}

impl Db {
    pub async fn open(config: &Config) -> Result<Self, String> {
        Self::open_at(config, Utc::now()).await
    }

    pub async fn open_at(config: &Config, now: DateTime<Utc>) -> Result<Self, String> {
        unsafe {
            rusqlite::ffi::sqlite3_soft_heap_limit64(SQLITE_SOFT_HEAP_LIMIT_BYTES);
        }

        if let Some(parent) = config.db_path.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)
                    .map_err(|e| format!("failed to create db parent dir {:?}: {e}", parent))?;
            }
        }
        let tmp_dir = config.tmp_dir();
        cleanup_and_recreate_tmp_dir(&tmp_dir)?;

        let startup_action = inspect_startup_action(&config.db_path);
        let migrated_v2_to_v3 = matches!(startup_action, StartupDbAction::MigrateV2ToV3);
        if matches!(startup_action, StartupDbAction::Recreate) {
            tracing::warn!(
                db_path = ?config.db_path,
                "schema user_version mismatch or corrupted sqlite db; recreating clean database"
            );
            remove_sqlite_files(&config.db_path);
        } else if migrated_v2_to_v3 {
            tracing::info!(
                db_path = ?config.db_path,
                "migrating existing schema user_version 2 -> 3 in-place"
            );
        }

        let write_flags = OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_CREATE
            | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        let write_conn = tokio_rusqlite::Connection::open_with_flags(&config.db_path, write_flags)
            .await
            .map_err(|e| format!("failed to open write sqlite connection: {e}"))?;

        let now_str = now.format("%Y-%m-%d %H:%M:%S").to_string();
        let (games_total, data_as_of, last_synced_at) = write_conn
            .call(move |conn| {
                conn.execute_batch(
                    "PRAGMA journal_mode = WAL;
                     PRAGMA synchronous = NORMAL;
                     PRAGMA busy_timeout = 5000;
                     PRAGMA mmap_size = 0;
                     PRAGMA foreign_keys = OFF;
                     PRAGMA cache_size = -32000;
                     PRAGMA temp_store = FILE;",
                )?;
                conn.execute_batch(&schema::full_schema_sql())?;
                ensure_sync_files_content_changed_at(conn)?;
                conn.execute(
                    "UPDATE sync_runs
                     SET status = 'aborted',
                         error_message = COALESCE(error_message, 'Aborted on startup'),
                         finished_at = ?1
                     WHERE status = 'running'",
                    rusqlite::params![now_str],
                )?;

                let games_total: i64 =
                    conn.query_row("SELECT COUNT(*) FROM games", [], |r| r.get(0))?;
                let ratings_count: i64 =
                    conn.query_row("SELECT COUNT(*) FROM team_ratings", [], |r| r.get(0))?;
                if games_total > 0 && (migrated_v2_to_v3 || ratings_count == 0) {
                    let computed = ratings::compute_team_ratings(conn)?;
                    let tx = conn
                        .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
                    ratings::replace_team_ratings(&tx, &computed)?;
                    tx.commit()?;
                    tracing::info!(
                        teams_rated = computed.len(),
                        migrated_v2_to_v3,
                        "populated team_ratings on startup"
                    );
                }

                let _ = conn.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |row| {
                    Ok((
                        row.get::<_, i32>(0)?,
                        row.get::<_, i32>(1)?,
                        row.get::<_, i32>(2)?,
                    ))
                });
                conn.execute_batch("PRAGMA shrink_memory;")?;

                let data_as_of: Option<String> =
                    conn.query_row("SELECT MAX(date_utc) FROM games", [], |r| r.get(0))?;
                let last_synced_at: Option<String> =
                    conn.query_row("SELECT MAX(synced_at) FROM sync_files", [], |r| r.get(0))?;
                Ok((games_total, data_as_of, last_synced_at))
            })
            .await
            .map_err(|e| format!("failed to bootstrap sqlite schema: {e}"))?;

        let read_conn_0 = open_readonly_conn(&config.db_path).await?;
        let read_conn_1 = open_readonly_conn(&config.db_path).await?;

        let initial_version = if games_total > 0 { 1 } else { 0 };
        let initial_snapshot = build_health_snapshot(HealthInput {
            games_total,
            data_as_of,
            last_synced_at,
            sync_version: initial_version,
            consecutive_failures: 0,
            last_error: None,
            stale_days: config.stale_days,
            now,
        });

        Ok(Self {
            write_conn,
            read_pool: Arc::new([read_conn_0, read_conn_1]),
            read_rr: Arc::new(AtomicUsize::new(0)),
            health: Arc::new(ArcSwap::from_pointee(initial_snapshot)),
            sync_version: Arc::new(AtomicU64::new(initial_version)),
            consecutive_failures: Arc::new(AtomicUsize::new(0)),
            db_path: config.db_path.clone(),
            tmp_dir,
            stale_days: config.stale_days,
        })
    }

    pub fn db_path(&self) -> &Path {
        &self.db_path
    }

    pub fn tmp_dir(&self) -> &Path {
        &self.tmp_dir
    }

    pub fn health_snapshot(&self) -> Arc<HealthSnapshot> {
        self.health.load_full()
    }

    pub fn is_ready(&self) -> bool {
        self.health.load().ready
    }

    pub fn ensure_ready(&self) -> Result<Arc<HealthSnapshot>, ApiError> {
        let snap = self.health.load_full();
        if !snap.ready {
            return Err(ApiError::warming_up());
        }
        Ok(snap)
    }

    pub fn current_sync_version(&self) -> u64 {
        self.sync_version.load(Ordering::Relaxed)
    }

    pub async fn read<T, F>(&self, f: F) -> Result<T, ApiError>
    where
        F: FnOnce(&rusqlite::Connection) -> Result<T, ApiError> + Send + 'static,
        T: Send + 'static,
    {
        let idx = self.read_rr.fetch_add(1, Ordering::Relaxed) & 1;
        let conn = &self.read_pool[idx];
        let res = conn
            .call(move |c| f(c).map_err(|api_err| tokio_rusqlite::Error::Other(Box::new(api_err))))
            .await;
        match res {
            Ok(val) => Ok(val),
            Err(tokio_rusqlite::Error::Other(boxed)) => match boxed.downcast::<ApiError>() {
                Ok(api_err) => Err(*api_err),
                Err(other) => {
                    tracing::error!(error = %other, "unexpected boxed read error");
                    Err(ApiError::internal("Database read error"))
                }
            },
            Err(err) => Err(ApiError::from(err)),
        }
    }

    pub async fn write<T, F>(&self, f: F) -> Result<T, ApiError>
    where
        F: FnOnce(&mut rusqlite::Connection) -> Result<T, ApiError> + Send + 'static,
        T: Send + 'static,
    {
        let res = self
            .write_conn
            .call(move |c| f(c).map_err(|api_err| tokio_rusqlite::Error::Other(Box::new(api_err))))
            .await;
        match res {
            Ok(val) => Ok(val),
            Err(tokio_rusqlite::Error::Other(boxed)) => match boxed.downcast::<ApiError>() {
                Ok(api_err) => Err(*api_err),
                Err(other) => {
                    tracing::error!(error = %other, "unexpected boxed write error");
                    Err(ApiError::internal("Database write error"))
                }
            },
            Err(err) => Err(ApiError::from(err)),
        }
    }

    pub async fn refresh_health_on_success(
        &self,
        bump_version: bool,
        now: DateTime<Utc>,
    ) -> Result<HealthSnapshot, ApiError> {
        self.consecutive_failures.store(0, Ordering::Relaxed);
        let (games_total, data_as_of, last_synced_at) = self
            .read(|conn| {
                let games_total: i64 =
                    conn.query_row("SELECT COUNT(*) FROM games", [], |r| r.get(0))?;
                let data_as_of: Option<String> =
                    conn.query_row("SELECT MAX(date_utc) FROM games", [], |r| r.get(0))?;
                let last_synced_at: Option<String> =
                    conn.query_row("SELECT MAX(synced_at) FROM sync_files", [], |r| r.get(0))?;
                Ok((games_total, data_as_of, last_synced_at))
            })
            .await?;

        let version = if bump_version {
            self.sync_version.fetch_add(1, Ordering::Relaxed) + 1
        } else {
            let cur = self.sync_version.load(Ordering::Relaxed);
            if cur == 0 && games_total > 0 {
                self.sync_version.store(1, Ordering::Relaxed);
                1
            } else {
                cur
            }
        };

        let snap = build_health_snapshot(HealthInput {
            games_total,
            data_as_of,
            last_synced_at,
            sync_version: version,
            consecutive_failures: 0,
            last_error: None,
            stale_days: self.stale_days,
            now,
        });
        self.health.store(Arc::new(snap.clone()));
        Ok(snap)
    }

    pub async fn record_sync_failure(
        &self,
        error_msg: String,
        now: DateTime<Utc>,
    ) -> HealthSnapshot {
        let failures = self.consecutive_failures.fetch_add(1, Ordering::Relaxed) + 1;
        let prev = self.health.load_full();
        let (games_total, data_as_of, last_synced_at) = self
            .read(|conn| {
                let games_total: i64 =
                    conn.query_row("SELECT COUNT(*) FROM games", [], |r| r.get(0))?;
                let data_as_of: Option<String> =
                    conn.query_row("SELECT MAX(date_utc) FROM games", [], |r| r.get(0))?;
                let last_synced_at: Option<String> =
                    conn.query_row("SELECT MAX(synced_at) FROM sync_files", [], |r| r.get(0))?;
                Ok((games_total, data_as_of, last_synced_at))
            })
            .await
            .unwrap_or((
                prev.games_total,
                prev.data_as_of.clone(),
                prev.last_synced_at.clone(),
            ));

        let version = self.sync_version.load(Ordering::Relaxed);
        let snap = build_health_snapshot(HealthInput {
            games_total,
            data_as_of,
            last_synced_at,
            sync_version: version,
            consecutive_failures: failures,
            last_error: Some(error_msg),
            stale_days: self.stale_days,
            now,
        });
        self.health.store(Arc::new(snap.clone()));
        snap
    }

    pub async fn evaluate_staleness(&self, now: DateTime<Utc>) -> HealthSnapshot {
        let prev = self.health.load_full();
        let failures = self.consecutive_failures.load(Ordering::Relaxed);
        let snap = build_health_snapshot(HealthInput {
            games_total: prev.games_total,
            data_as_of: prev.data_as_of.clone(),
            last_synced_at: prev.last_synced_at.clone(),
            sync_version: prev.sync_version,
            consecutive_failures: failures,
            last_error: prev.last_error.clone(),
            stale_days: self.stale_days,
            now,
        });
        self.health.store(Arc::new(snap.clone()));
        snap
    }

    pub async fn checkpoint_and_shrink(&self) -> Result<(), ApiError> {
        for attempt in 0..5 {
            let busy = self
                .write(|conn| {
                    let (busy, _log, _ckpt): (i32, i32, i32) =
                        conn.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |r| {
                            Ok((r.get(0)?, r.get(1)?, r.get(2)?))
                        })?;
                    Ok(busy)
                })
                .await?;
            if busy == 0 {
                break;
            }
            if attempt < 4 {
                tokio::time::sleep(Duration::from_millis(200)).await;
            }
        }
        self.write(|conn| {
            conn.execute_batch("PRAGMA optimize; PRAGMA shrink_memory;")?;
            Ok(())
        })
        .await
    }

    pub async fn close(self) {
        let _ = self.write_conn.close().await;
        if let Ok(pool) = Arc::try_unwrap(self.read_pool) {
            for c in pool {
                let _ = c.close().await;
            }
        }
    }
}

async fn open_readonly_conn(db_path: &Path) -> Result<tokio_rusqlite::Connection, String> {
    let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let conn = tokio_rusqlite::Connection::open_with_flags(db_path, flags)
        .await
        .map_err(|e| format!("failed to open readonly sqlite connection: {e}"))?;
    conn.call(|c| {
        c.execute_batch(
            "PRAGMA busy_timeout = 5000;
             PRAGMA mmap_size = 0;
             PRAGMA cache_size = -16000;
             PRAGMA temp_store = MEMORY;
             PRAGMA query_only = ON;",
        )?;
        Ok(())
    })
    .await
    .map_err(|e| format!("failed to configure readonly sqlite pragmas: {e}"))?;
    Ok(conn)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum StartupDbAction {
    FreshOrCurrent,
    MigrateV2ToV3,
    Recreate,
}

fn has_all_tables(conn: &rusqlite::Connection, tables: &[&str]) -> bool {
    for tbl in tables {
        let exists: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?1",
                rusqlite::params![tbl],
                |r| r.get(0),
            )
            .unwrap_or(0);
        if exists == 0 {
            return false;
        }
    }
    true
}

fn inspect_startup_action(db_path: &Path) -> StartupDbAction {
    if !db_path.exists() {
        return StartupDbAction::FreshOrCurrent;
    }
    let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let conn = match rusqlite::Connection::open_with_flags(db_path, flags) {
        Ok(c) => c,
        Err(_) => return StartupDbAction::Recreate,
    };
    let user_version: i32 = match conn.query_row("PRAGMA user_version", [], |r| r.get(0)) {
        Ok(v) => v,
        Err(_) => return StartupDbAction::Recreate,
    };
    let table_count: i64 = match conn.query_row(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
        [],
        |r| r.get(0),
    ) {
        Ok(c) => c,
        Err(_) => return StartupDbAction::Recreate,
    };
    if user_version == 0 && table_count == 0 {
        return StartupDbAction::FreshOrCurrent;
    }
    if user_version == 2 {
        return if has_all_tables(&conn, schema::BASE_V2_TABLES) {
            StartupDbAction::MigrateV2ToV3
        } else {
            StartupDbAction::Recreate
        };
    }
    if user_version != schema::SCHEMA_USER_VERSION {
        return StartupDbAction::Recreate;
    }
    if has_all_tables(&conn, schema::REQUIRED_TABLES) {
        StartupDbAction::FreshOrCurrent
    } else {
        StartupDbAction::Recreate
    }
}

fn remove_sqlite_files(db_path: &Path) {
    let _ = fs::remove_file(db_path);
    let wal = PathBuf::from(format!("{}-wal", db_path.display()));
    let shm = PathBuf::from(format!("{}-shm", db_path.display()));
    let _ = fs::remove_file(wal);
    let _ = fs::remove_file(shm);
}

fn cleanup_and_recreate_tmp_dir(tmp_dir: &Path) -> Result<(), String> {
    if tmp_dir.exists() {
        if let Ok(entries) = fs::read_dir(tmp_dir) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.is_dir() {
                    let _ = fs::remove_dir_all(&path);
                } else {
                    let _ = fs::remove_file(&path);
                }
            }
        }
    } else {
        fs::create_dir_all(tmp_dir)
            .map_err(|e| format!("failed to create tmp dir {:?}: {e}", tmp_dir))?;
    }
    Ok(())
}

struct HealthInput {
    games_total: i64,
    data_as_of: Option<String>,
    last_synced_at: Option<String>,
    sync_version: u64,
    consecutive_failures: usize,
    last_error: Option<String>,
    stale_days: u32,
    now: DateTime<Utc>,
}

fn build_health_snapshot(input: HealthInput) -> HealthSnapshot {
    let HealthInput {
        games_total,
        data_as_of,
        last_synced_at,
        sync_version,
        consecutive_failures,
        last_error,
        stale_days,
        now,
    } = input;
    if games_total <= 0 {
        return HealthSnapshot {
            status: "warming_up".to_string(),
            ready: false,
            games_total: 0,
            data_as_of: None,
            last_synced_at,
            sync_version,
            last_error,
        };
    }

    let mut degraded_reason: Option<String> = None;
    if consecutive_failures >= 3 {
        degraded_reason = Some(
            last_error
                .clone()
                .unwrap_or_else(|| format!("{consecutive_failures} consecutive sync failures")),
        );
    } else if stale_days > 0 {
        if let Some(ref as_of_str) = data_as_of {
            if let Ok(naive) = NaiveDateTime::parse_from_str(as_of_str, "%Y-%m-%d %H:%M:%S") {
                let as_of_utc = naive.and_utc();
                let age = now.signed_duration_since(as_of_utc);
                if age.num_seconds() > i64::from(stale_days) * 86_400 {
                    degraded_reason = Some(last_error.clone().unwrap_or_else(|| {
                        format!(
                            "data_as_of ({as_of_str}) is older than OE_STALE_DAYS={stale_days}"
                        )
                    }));
                }
            }
        }
    }

    let (status, out_error) = if let Some(reason) = degraded_reason {
        ("degraded".to_string(), Some(reason))
    } else {
        ("ok".to_string(), last_error)
    };

    HealthSnapshot {
        status,
        ready: true,
        games_total,
        data_as_of,
        last_synced_at,
        sync_version,
        last_error: out_error,
    }
}

fn ensure_sync_files_content_changed_at(conn: &rusqlite::Connection) -> rusqlite::Result<()> {
    let mut stmt = conn.prepare("PRAGMA table_info(sync_files)")?;
    let cols: Vec<String> = stmt
        .query_map([], |r| r.get::<_, String>(1))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    if !cols.iter().any(|c| c == "content_changed_at") {
        conn.execute(
            "ALTER TABLE sync_files ADD COLUMN content_changed_at TEXT",
            [],
        )?;
        conn.execute(
            "UPDATE sync_files
             SET content_changed_at = COALESCE(modified_time, synced_at)
             WHERE content_changed_at IS NULL",
            [],
        )?;
    }
    Ok(())
}
