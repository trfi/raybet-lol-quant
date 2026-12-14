pub mod csv_stream;
pub mod drive;

use std::collections::{BTreeMap, HashMap};
use std::fmt;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, LazyLock, RwLock};
use std::time::Duration;

use bytes::Bytes;
use chrono::{DateTime, Datelike, NaiveDate, NaiveDateTime, Utc};
use flate2::read::GzDecoder;
use futures_util::{Stream, StreamExt};
use regex::Regex;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tokio::io::{AsyncWriteExt, BufWriter};
use tokio::sync::Mutex;
use utoipa::ToSchema;

use crate::config::{Config, SyncYearsPolicy};
use crate::db::ingest::{
    ingest_csv_file, prune_rolling_years_if_needed, IngestMeta, IngestOutcome,
    MATURE_YEAR_MIN_GAMES,
};
use crate::db::Db;
use crate::error::ApiError;
use crate::sync::csv_stream::looks_like_html_prefix;
use crate::sync::drive::{DriveClient, DriveFileMeta};

static SEED_FILENAME_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(\d{4})_.*\.csv$").unwrap());

const MAX_ADMIN_IMPORT_BYTES: u64 = 250 * 1024 * 1024;
const COLD_START_BACKOFF_SECS: &[u64] = &[15, 30, 60, 180, 300];

pub trait Clock: Send + Sync {
    fn now(&self) -> DateTime<Utc>;
}

pub struct SystemClock;

impl Clock for SystemClock {
    fn now(&self) -> DateTime<Utc> {
        Utc::now()
    }
}

pub struct FixedClock {
    inner: RwLock<DateTime<Utc>>,
}

impl FixedClock {
    pub fn new(dt: DateTime<Utc>) -> Self {
        Self {
            inner: RwLock::new(dt),
        }
    }

    pub fn set(&self, dt: DateTime<Utc>) {
        if let Ok(mut guard) = self.inner.write() {
            *guard = dt;
        }
    }

    pub fn advance(&self, delta: chrono::Duration) {
        if let Ok(mut guard) = self.inner.write() {
            *guard += delta;
        }
    }
}

impl Clock for FixedClock {
    fn now(&self) -> DateTime<Utc> {
        *self.inner.read().unwrap()
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct TriggerRequest {
    #[serde(default)]
    pub years: Option<Vec<i32>>,
    #[serde(default)]
    pub force: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct TriggerAccepted {
    pub accepted: bool,
    pub message: String,
    pub years: Option<Vec<i32>>,
    pub force: bool,
}

#[derive(Debug, Clone)]
pub struct ImportOutcome {
    pub source_year: i32,
    pub game_count: usize,
    pub row_count: usize,
    pub dropped_games: usize,
    pub conflict_rows: usize,
    pub sha256: String,
}

#[derive(Debug, Clone)]
pub struct SyncRunSummary {
    pub status: String,
    pub years_checked: Vec<i32>,
    pub years_updated: Vec<i32>,
    pub dropped_games: usize,
    pub conflict_rows: usize,
    pub quota_shifted: bool,
    pub error_message: Option<String>,
}

#[derive(Debug, Clone)]
struct ExistingSyncFile {
    sha256: String,
    game_count: i64,
    is_frozen: bool,
    modified_time: Option<String>,
    synced_at: String,
    content_changed_at: Option<String>,
}

pub struct SyncController {
    config: Arc<Config>,
    db: Db,
    clock: Arc<dyn Clock>,
    drive: Arc<DriveClient>,
    run_lock: Arc<Mutex<()>>,
    last_manual_trigger: Arc<Mutex<Option<DateTime<Utc>>>>,
    quota_shifted_to_zero_key: Arc<AtomicBool>,
}

impl SyncController {
    pub fn new(
        config: Arc<Config>,
        db: Db,
        clock: Arc<dyn Clock>,
    ) -> Result<Self, String> {
        let drive = Arc::new(DriveClient::new(Arc::clone(&config), Arc::clone(&clock))?);
        Ok(Self {
            config,
            db,
            clock,
            drive,
            run_lock: Arc::new(Mutex::new(())),
            last_manual_trigger: Arc::new(Mutex::new(None)),
            quota_shifted_to_zero_key: Arc::new(AtomicBool::new(false)),
        })
    }

    pub fn with_drive_client(
        config: Arc<Config>,
        db: Db,
        clock: Arc<dyn Clock>,
        drive: Arc<DriveClient>,
    ) -> Self {
        Self {
            config,
            db,
            clock,
            drive,
            run_lock: Arc::new(Mutex::new(())),
            last_manual_trigger: Arc::new(Mutex::new(None)),
            quota_shifted_to_zero_key: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn is_running(&self) -> bool {
        self.run_lock.try_lock().is_err()
    }

    pub fn is_quota_shifted(&self) -> bool {
        self.quota_shifted_to_zero_key.load(Ordering::Relaxed)
    }

    pub fn current_sync_mode(&self) -> &'static str {
        if self.config.has_oauth2() {
            "oauth2"
        } else if self.config.has_api_key() && !self.is_quota_shifted() {
            "api_key"
        } else {
            "zero_key"
        }
    }

    pub fn effective_poll_interval(&self) -> Duration {
        if self.config.has_oauth2()
            || (self.config.has_api_key() && !self.is_quota_shifted())
        {
            Duration::from_secs(self.config.poll_interval_minutes * 60)
        } else {
            Duration::from_secs(self.config.zero_key_poll_hours * 3600)
        }
    }

    pub fn config(&self) -> &Config {
        &self.config
    }

    pub fn db(&self) -> &Db {
        &self.db
    }

    pub async fn trigger_manual(
        self: &Arc<Self>,
        req: TriggerRequest,
    ) -> Result<TriggerAccepted, ApiError> {
        // Check order after Auth (401/403): Validate Body (400) -> Single-Flight (409) -> Cooldown (429)
        if let Some(ref years) = req.years {
            if years.is_empty() {
                return Err(ApiError::bad_request(
                    "INVALID_YEARS",
                    "years array cannot be empty",
                ));
            }
            for &y in years {
                if !(2014..=2100).contains(&y) {
                    return Err(ApiError::bad_request(
                        "INVALID_YEARS",
                        format!("year {y} out of supported range 2014..=2100"),
                    ));
                }
            }
        }

        let guard = Arc::clone(&self.run_lock)
            .try_lock_owned()
            .map_err(|_| ApiError::sync_in_progress())?;

        let now = self.clock.now();
        {
            let mut last = self.last_manual_trigger.lock().await;
            if self.config.sync_cooldown_sec > 0 {
                if let Some(prev) = *last {
                    let elapsed = now.signed_duration_since(prev).num_seconds().max(0) as u64;
                    if elapsed < self.config.sync_cooldown_sec {
                        let retry_after = (self.config.sync_cooldown_sec - elapsed).max(1);
                        drop(guard);
                        return Err(ApiError::rate_limited(
                            "COOLDOWN_ACTIVE",
                            format!(
                                "Manual sync trigger is on cooldown; retry in {retry_after}s"
                            ),
                            retry_after,
                        ));
                    }
                }
            }
            *last = Some(now);
        }

        let years_for_resp = req.years.clone();
        let force = req.force;
        let this = Arc::clone(self);
        tokio::spawn(async move {
            let _owned_guard = guard;
            let _ = this.sync_once_locked("manual", req.years, req.force).await;
        });

        Ok(TriggerAccepted {
            accepted: true,
            message: "Sync started in background".to_string(),
            years: years_for_resp,
            force,
        })
    }

    pub async fn import_seed_dir(&self) -> Result<Vec<IngestOutcome>, ApiError> {
        if !self.config.seed_dir.exists() {
            return Ok(Vec::new());
        }
        let Ok(_guard) = Arc::clone(&self.run_lock).try_lock_owned() else {
            return Err(ApiError::sync_in_progress());
        };

        let mut candidates: Vec<(i32, PathBuf, String)> = Vec::new();
        if let Ok(entries) = fs::read_dir(&self.config.seed_dir) {
            for entry in entries.flatten() {
                let path = entry.path();
                if !path.is_file() {
                    continue;
                }
                let Some(fname) = path.file_name().and_then(|n| n.to_str()) else {
                    continue;
                };
                if let Some(caps) = SEED_FILENAME_RE.captures(fname) {
                    if let Ok(year) = caps[1].parse::<i32>() {
                        let fname_owned = fname.to_string();
                        candidates.push((year, path, fname_owned));
                    }
                }
            }
        }
        if candidates.is_empty() {
            return Ok(Vec::new());
        }
        candidates.sort_by_key(|(y, _, _)| *y);

        let started_at = self.clock.now();
        let run_id = self
            .insert_sync_run_start("seed", &[], started_at)
            .await?;

        let existing = self.load_existing_sync_files().await?;
        let mut outcomes = Vec::new();
        let mut checked = Vec::new();
        let mut updated = Vec::new();
        let mut total_dropped = 0usize;
        let mut total_conflicts = 0usize;
        let mut last_err: Option<String> = None;

        for (year, path, fname) in candidates {
            checked.push(year);
            let path_clone = path.clone();
            let hash_res = tokio::task::spawn_blocking(move || compute_file_sha256(&path_clone))
                .await
                .map_err(|e| ApiError::internal(e.to_string()))?;
            let (sha256, file_size) = match hash_res {
                Ok(pair) => pair,
                Err(err) => {
                    last_err = Some(format!("failed to hash seed file {fname}: {err}"));
                    continue;
                }
            };

            if let Some(prev) = existing.get(&year) {
                if prev.sha256 == sha256 {
                    continue;
                }
            }

            let meta = IngestMeta {
                source_year: year,
                drive_file_id: None,
                file_name: fname,
                modified_time: None,
                sha256,
                file_size: file_size as i64,
                source_mode: "seed".to_string(),
                is_frozen: false,
                force: false,
                rolling_window: None,
            };

            match ingest_csv_file(&self.db, &path, false, meta, self.clock.now()).await {
                Ok(out) => {
                    updated.push(year);
                    total_dropped += out.dropped_games;
                    total_conflicts += out.conflict_rows;
                    outcomes.push(out);
                }
                Err(err) => {
                    tracing::error!(year, error = %err, "seed CSV ingest failed");
                    last_err = Some(err.to_string());
                }
            }
        }

        let finished_at = self.clock.now();
        let status = if last_err.is_some() && updated.is_empty() {
            "failed"
        } else if updated.is_empty() {
            "no_change"
        } else {
            "ok"
        };
        let _ = self
            .finish_sync_run(
                run_id,
                status,
                &checked,
                &updated,
                total_dropped,
                total_conflicts,
                started_at,
                finished_at,
                last_err.as_deref(),
            )
            .await;

        Ok(outcomes)
    }

    pub async fn import_upload_stream<S, E>(
        &self,
        source_year: i32,
        force: bool,
        content_encoding_gzip: bool,
        mut stream: S,
    ) -> Result<ImportOutcome, ApiError>
    where
        S: Stream<Item = Result<Bytes, E>> + Unpin + Send,
        E: fmt::Display,
    {
        if !(2014..=2100).contains(&source_year) {
            return Err(ApiError::bad_request(
                "INVALID_YEAR",
                format!("year {source_year} out of range 2014..=2100"),
            ));
        }

        let _guard = Arc::clone(&self.run_lock)
            .try_lock_owned()
            .map_err(|_| ApiError::sync_in_progress())?;

        let started_at = self.clock.now();
        let run_id = self
            .insert_sync_run_start("import", &[source_year], started_at)
            .await?;

        let raw_tmp_path = self
            .db
            .tmp_dir()
            .join(format!("import_raw_{source_year}.bin"));
        let csv_tmp_path = self
            .db
            .tmp_dir()
            .join(format!("import_{source_year}.csv"));

        let write_res: Result<(u64, bool), ApiError> = async {
            let file = tokio::fs::File::create(&raw_tmp_path).await?;
            let mut writer = BufWriter::with_capacity(64 * 1024, file);
            let mut total_bytes: u64 = 0;
            let mut first_bytes: Option<[u8; 2]> = None;

            while let Some(chunk_res) = stream.next().await {
                let chunk = chunk_res.map_err(|e| {
                    ApiError::bad_request("UPLOAD_STREAM_ERROR", format!("stream error: {e}"))
                })?;
                if chunk.is_empty() {
                    continue;
                }
                if first_bytes.is_none() {
                    if chunk.len() >= 2 {
                        first_bytes = Some([chunk[0], chunk[1]]);
                    }
                    if !content_encoding_gzip
                        && first_bytes != Some([0x1f, 0x8b])
                        && looks_like_html_prefix(&chunk[..chunk.len().min(512)])
                    {
                        return Err(ApiError::bad_request(
                            "HTML_POISONING",
                            "Uploaded body appears to be HTML rather than CSV",
                        ));
                    }
                }
                total_bytes += chunk.len() as u64;
                if total_bytes > MAX_ADMIN_IMPORT_BYTES {
                    return Err(ApiError::bad_request(
                        "PAYLOAD_TOO_LARGE",
                        "Upload exceeds 250 MiB maximum limit",
                    ));
                }
                writer.write_all(&chunk).await?;
            }
            writer.flush().await?;
            let detected_gzip = content_encoding_gzip || first_bytes == Some([0x1f, 0x8b]);
            Ok((total_bytes, detected_gzip))
        }
        .await;

        let (_, is_gzip) = match write_res {
            Ok(v) => v,
            Err(err) => {
                let _ = fs::remove_file(&raw_tmp_path);
                let _ = self
                    .finish_sync_run(
                        run_id,
                        "failed",
                        &[source_year],
                        &[],
                        0,
                        0,
                        started_at,
                        self.clock.now(),
                        Some(&err.message),
                    )
                    .await;
                return Err(err);
            }
        };

        let raw_clone = raw_tmp_path.clone();
        let csv_clone = csv_tmp_path.clone();
        let prep_res = tokio::task::spawn_blocking(move || -> Result<(String, u64), String> {
            if is_gzip {
                let raw_file = fs::File::open(&raw_clone).map_err(|e| e.to_string())?;
                let mut decoder = GzDecoder::new(raw_file);
                let mut out_file = fs::File::create(&csv_clone).map_err(|e| e.to_string())?;
                let mut hasher = Sha256::new();
                let mut buf = [0u8; 64 * 1024];
                let mut total = 0u64;
                let mut checked_prefix = false;
                loop {
                    let n = decoder.read(&mut buf).map_err(|e| format!("gzip error: {e}"))?;
                    if n == 0 {
                        break;
                    }
                    if !checked_prefix {
                        checked_prefix = true;
                        if looks_like_html_prefix(&buf[..n.min(512)]) {
                            return Err("decompressed upload appears to be HTML".to_string());
                        }
                    }
                    hasher.update(&buf[..n]);
                    std::io::Write::write_all(&mut out_file, &buf[..n])
                        .map_err(|e| e.to_string())?;
                    total += n as u64;
                    if total > MAX_ADMIN_IMPORT_BYTES * 4 {
                        return Err("decompressed upload exceeds safety size ceiling".to_string());
                    }
                }
                let _ = fs::remove_file(&raw_clone);
                Ok((format!("{:x}", hasher.finalize()), total))
            } else {
                fs::rename(&raw_clone, &csv_clone).map_err(|e| e.to_string())?;
                compute_file_sha256(&csv_clone).map_err(|e| e.to_string())
            }
        })
        .await
        .map_err(|e| ApiError::internal(e.to_string()))?;

        let (sha256, file_size) = match prep_res {
            Ok(pair) => pair,
            Err(msg) => {
                let _ = fs::remove_file(&raw_tmp_path);
                let _ = fs::remove_file(&csv_tmp_path);
                let _ = self
                    .finish_sync_run(
                        run_id,
                        "failed",
                        &[source_year],
                        &[],
                        0,
                        0,
                        started_at,
                        self.clock.now(),
                        Some(&msg),
                    )
                    .await;
                return Err(ApiError::bad_request("INVALID_IMPORT_CSV", msg));
            }
        };

        let meta = IngestMeta {
            source_year,
            drive_file_id: None,
            file_name: format!("{source_year}_LoL_esports_match_data_from_OraclesElixir.csv"),
            modified_time: None,
            sha256: sha256.clone(),
            file_size: file_size as i64,
            source_mode: "import".to_string(),
            is_frozen: false,
            force,
            rolling_window: None,
        };

        match ingest_csv_file(&self.db, &csv_tmp_path, true, meta, self.clock.now()).await {
            Ok(out) => {
                let _ = self
                    .finish_sync_run(
                        run_id,
                        "ok",
                        &[source_year],
                        &[source_year],
                        out.dropped_games,
                        out.conflict_rows,
                        started_at,
                        self.clock.now(),
                        None,
                    )
                    .await;
                Ok(ImportOutcome {
                    source_year,
                    game_count: out.game_count,
                    row_count: out.row_count,
                    dropped_games: out.dropped_games,
                    conflict_rows: out.conflict_rows,
                    sha256,
                })
            }
            Err(err) => {
                let msg = err.to_string();
                let _ = self
                    .finish_sync_run(
                        run_id,
                        "failed",
                        &[source_year],
                        &[],
                        0,
                        0,
                        started_at,
                        self.clock.now(),
                        Some(&msg),
                    )
                    .await;
                Err(ApiError::bad_request("IMPORT_VALIDATION_FAILED", msg))
            }
        }
    }

    pub async fn sync_once(
        &self,
        trigger: &str,
        requested_years: Option<Vec<i32>>,
        force: bool,
    ) -> Result<SyncRunSummary, ApiError> {
        let _guard = Arc::clone(&self.run_lock)
            .try_lock_owned()
            .map_err(|_| ApiError::sync_in_progress())?;
        Ok(self.sync_once_locked(trigger, requested_years, force).await)
    }

    async fn sync_once_locked(
        &self,
        trigger: &str,
        requested_years: Option<Vec<i32>>,
        force: bool,
    ) -> SyncRunSummary {
        let started_at = self.clock.now();
        let run_id = self
            .insert_sync_run_start(trigger, &[], started_at)
            .await
            .unwrap_or(0);

        let discovery = match self.drive.discover_files().await {
            Ok(d) => d,
            Err(err) => {
                let is_quota = err.is_quota();
                if is_quota && !self.config.has_oauth2() {
                    self.quota_shifted_to_zero_key.store(true, Ordering::Relaxed);
                }
                let msg = err.to_string();
                let status = if is_quota { "quota_exceeded" } else { "failed" };
                let finished_at = self.clock.now();
                let _ = self
                    .finish_sync_run(
                        run_id,
                        status,
                        &[],
                        &[],
                        0,
                        0,
                        started_at,
                        finished_at,
                        Some(&msg),
                    )
                    .await;
                self.db.record_sync_failure(msg.clone(), finished_at).await;
                return SyncRunSummary {
                    status: status.to_string(),
                    years_checked: Vec::new(),
                    years_updated: Vec::new(),
                    dropped_games: 0,
                    conflict_rows: 0,
                    quota_shifted: is_quota,
                    error_message: Some(msg),
                };
            }
        };

        if discovery.quota_shifted && !self.config.has_oauth2() {
            self.quota_shifted_to_zero_key.store(true, Ordering::Relaxed);
        } else if discovery.used_api && !self.config.has_oauth2() && self.config.has_api_key() {
            // Reset quota shift only if downloads also succeed without quota
        }

        let existing = self.load_existing_sync_files().await.unwrap_or_default();
        let (target_years, rolling_n) = select_target_years(
            &discovery.files,
            &existing,
            &self.config.sync_years,
            requested_years.as_deref(),
        );

        let mut years_checked = Vec::new();
        let mut years_updated = Vec::new();
        let mut total_dropped = 0usize;
        let mut total_conflicts = 0usize;
        let mut any_quota_exceeded = discovery.quota_shifted;
        let mut errors: Vec<String> = Vec::new();

        for year in target_years {
            let Some(file_meta) = discovery.files.get(&year) else {
                continue;
            };
            years_checked.push(year);
            let now = self.clock.now();

            if let Some(prev) = existing.get(&year) {
                if !force {
                    if discovery.used_api {
                        // Drive API mode: always compare sha256Checksum (0-byte skip when unchanged, catches backfills)
                        if let Some(ref remote_sha) = file_meta.sha256_checksum {
                            if prev.sha256.eq_ignore_ascii_case(remote_sha.trim()) {
                                continue;
                            }
                        }
                    } else {
                        // Zero-key mode: freeze guard only after Feb 15 of next year AND unchanged >= 21 days
                        if prev.is_frozen {
                            continue;
                        }
                        if is_eligible_for_zero_key_freeze(
                            year,
                            now,
                            prev.modified_time.as_deref(),
                            prev.content_changed_at
                                .as_deref()
                                .unwrap_or(&prev.synced_at),
                        ) {
                            let _ = self.mark_year_frozen(year).await;
                            continue;
                        }
                    }
                }
            }

            let tmp_csv = self.db.tmp_dir().join(format!("sync_{year}.csv"));
            let _ = fs::remove_file(&tmp_csv);

            let dl = match self.drive.download_csv_to_path(file_meta, &tmp_csv).await {
                Ok(d) => d,
                Err(err) => {
                    let _ = fs::remove_file(&tmp_csv);
                    if err.is_quota() {
                        any_quota_exceeded = true;
                        if !self.config.has_oauth2() {
                            self.quota_shifted_to_zero_key.store(true, Ordering::Relaxed);
                        }
                    }
                    tracing::error!(year, error = %err, "failed to download OE CSV");
                    errors.push(format!("year {year}: {err}"));
                    continue;
                }
            };

            if dl.quota_shifted && !self.config.has_oauth2() {
                any_quota_exceeded = true;
                self.quota_shifted_to_zero_key.store(true, Ordering::Relaxed);
            }

            if !force {
                if let Some(prev) = existing.get(&year) {
                    if prev.sha256 == dl.sha256 {
                        let _ = fs::remove_file(&tmp_csv);
                        let _ = self
                            .touch_sync_file_checked(year, self.clock.now(), file_meta.modified_time.as_deref())
                            .await;
                        continue;
                    }
                }
            }

            let ingest_meta = IngestMeta {
                source_year: year,
                drive_file_id: Some(file_meta.file_id.clone()),
                file_name: file_meta.file_name.clone(),
                modified_time: file_meta.modified_time.clone(),
                sha256: dl.sha256,
                file_size: dl.file_size as i64,
                source_mode: dl.source_mode,
                is_frozen: false,
                force,
                rolling_window: rolling_n,
            };

            match ingest_csv_file(&self.db, &tmp_csv, true, ingest_meta, self.clock.now()).await {
                Ok(out) => {
                    years_updated.push(year);
                    total_dropped += out.dropped_games;
                    total_conflicts += out.conflict_rows;
                }
                Err(err) => {
                    let _ = fs::remove_file(&tmp_csv);
                    tracing::error!(year, error = %err, "failed to ingest OE CSV");
                    errors.push(format!("year {year}: {err}"));
                }
            }
        }

        // Handle cold-start / rollover expansion: if Rolling(n) and newest year ended up < 100 games,
        // ensure the (n+1)-th discovered year is also synced so we keep N mature years.
        if let Some(n) = rolling_n {
            let refreshed = self.load_existing_sync_files().await.unwrap_or_default();
            let mature_count = refreshed
                .values()
                .filter(|f| (f.game_count.max(0) as usize) >= MATURE_YEAR_MIN_GAMES)
                .count();
            if mature_count < n {
                let mut all_disc_desc: Vec<i32> = discovery.files.keys().copied().collect();
                all_disc_desc.sort_by(|a, b| b.cmp(a));
                for year in all_disc_desc {
                    if years_checked.contains(&year) || refreshed.contains_key(&year) {
                        continue;
                    }
                    if let Some(file_meta) = discovery.files.get(&year) {
                        years_checked.push(year);
                        let tmp_csv = self.db.tmp_dir().join(format!("sync_{year}.csv"));
                        match self.drive.download_csv_to_path(file_meta, &tmp_csv).await {
                            Ok(dl) => {
                                let ingest_meta = IngestMeta {
                                    source_year: year,
                                    drive_file_id: Some(file_meta.file_id.clone()),
                                    file_name: file_meta.file_name.clone(),
                                    modified_time: file_meta.modified_time.clone(),
                                    sha256: dl.sha256,
                                    file_size: dl.file_size as i64,
                                    source_mode: dl.source_mode,
                                    is_frozen: false,
                                    force,
                                    rolling_window: Some(n),
                                };
                                match ingest_csv_file(
                                    &self.db,
                                    &tmp_csv,
                                    true,
                                    ingest_meta,
                                    self.clock.now(),
                                )
                                .await
                                {
                                    Ok(out) => {
                                        years_updated.push(year);
                                        total_dropped += out.dropped_games;
                                        total_conflicts += out.conflict_rows;
                                        if out.game_count >= MATURE_YEAR_MIN_GAMES {
                                            break;
                                        }
                                    }
                                    Err(err) => {
                                        let _ = fs::remove_file(&tmp_csv);
                                        errors.push(format!("year {year}: {err}"));
                                    }
                                }
                            }
                            Err(err) => {
                                let _ = fs::remove_file(&tmp_csv);
                                if err.is_quota() {
                                    any_quota_exceeded = true;
                                }
                                errors.push(format!("year {year}: {err}"));
                                break;
                            }
                        }
                    }
                }
            } else {
                let _ = prune_rolling_years_if_needed(&self.db, n, self.clock.now()).await;
            }
        }

        let finished_at = self.clock.now();
        let error_message = if errors.is_empty() {
            None
        } else {
            Some(errors.join("; "))
        };

        let status = if errors.is_empty() {
            if years_updated.is_empty() {
                "no_change"
            } else {
                "ok"
            }
        } else if any_quota_exceeded && years_updated.is_empty() {
            "quota_exceeded"
        } else if years_updated.is_empty() {
            "failed"
        } else {
            "ok"
        };

        let _ = self
            .finish_sync_run(
                run_id,
                status,
                &years_checked,
                &years_updated,
                total_dropped,
                total_conflicts,
                started_at,
                finished_at,
                error_message.as_deref(),
            )
            .await;

        if status == "ok" || status == "no_change" {
            if discovery.used_api
                && !any_quota_exceeded
                && !self.config.has_oauth2()
                && self.config.has_api_key()
            {
                self.quota_shifted_to_zero_key.store(false, Ordering::Relaxed);
            }
            let _ = self.db.refresh_health_on_success(false, finished_at).await;
        } else {
            self.db
                .record_sync_failure(
                    error_message
                        .clone()
                        .unwrap_or_else(|| format!("sync ended with status {status}")),
                    finished_at,
                )
                .await;
        }

        SyncRunSummary {
            status: status.to_string(),
            years_checked,
            years_updated,
            dropped_games: total_dropped,
            conflict_rows: total_conflicts,
            quota_shifted: any_quota_exceeded,
            error_message,
        }
    }

    pub fn spawn_background_loop(self: Arc<Self>) -> tokio::task::JoinHandle<()> {
        tokio::spawn(async move {
            if let Err(err) = self.import_seed_dir().await {
                tracing::warn!(error = %err, "startup seed import encountered an error");
            }

            let mut cold_attempt: usize = 0;
            loop {
                if !self.db.is_ready() {
                    let summary = self.sync_once("startup", None, false).await;
                    if let Err(err) = summary {
                        tracing::warn!(error = %err, "startup sync skipped (another run active)");
                    }
                    if !self.db.is_ready() {
                        let backoff_secs = COLD_START_BACKOFF_SECS
                            [cold_attempt.min(COLD_START_BACKOFF_SECS.len() - 1)];
                        cold_attempt += 1;
                        tracing::info!(
                            backoff_secs,
                            "database still warming up; retrying initial sync"
                        );
                        tokio::time::sleep(Duration::from_secs(backoff_secs)).await;
                        continue;
                    }
                    cold_attempt = 0;
                }

                self.db.evaluate_staleness(self.clock.now()).await;
                let sleep_dur = self.effective_poll_interval();
                tokio::time::sleep(sleep_dur).await;
                let _ = self.sync_once("scheduled", None, false).await;
            }
        })
    }

    async fn load_existing_sync_files(&self) -> Result<HashMap<i32, ExistingSyncFile>, ApiError> {
        self.db
            .read(|conn| {
                let mut stmt = conn.prepare(
                    "SELECT source_year, sha256, game_count, is_frozen, modified_time, synced_at, content_changed_at
                     FROM sync_files",
                )?;
                let mut map = HashMap::new();
                let mut rows = stmt.query([])?;
                while let Some(r) = rows.next()? {
                    let year: i32 = r.get(0)?;
                    map.insert(
                        year,
                        ExistingSyncFile {
                            sha256: r.get(1)?,
                            game_count: r.get(2)?,
                            is_frozen: r.get::<_, i32>(3)? != 0,
                            modified_time: r.get(4)?,
                            synced_at: r.get(5)?,
                            content_changed_at: r.get(6)?,
                        },
                    );
                }
                Ok(map)
            })
            .await
    }

    async fn mark_year_frozen(&self, source_year: i32) -> Result<(), ApiError> {
        self.db
            .write(move |conn| {
                conn.execute(
                    "UPDATE sync_files SET is_frozen = 1 WHERE source_year = ?1",
                    params![source_year],
                )?;
                Ok(())
            })
            .await
    }

    async fn touch_sync_file_checked(
        &self,
        source_year: i32,
        now: DateTime<Utc>,
        modified_time: Option<&str>,
    ) -> Result<(), ApiError> {
        let now_str = now.format("%Y-%m-%d %H:%M:%S").to_string();
        let mod_owned = modified_time.map(str::to_string);
        self.db
            .write(move |conn| {
                conn.execute(
                    "UPDATE sync_files
                     SET synced_at = ?1,
                         modified_time = COALESCE(?2, modified_time)
                     WHERE source_year = ?3",
                    params![now_str, mod_owned, source_year],
                )?;
                Ok(())
            })
            .await
    }

    async fn insert_sync_run_start(
        &self,
        trigger: &str,
        years_checked: &[i32],
        started_at: DateTime<Utc>,
    ) -> Result<i64, ApiError> {
        let trigger_owned = trigger.to_string();
        let checked_json =
            serde_json::to_string(years_checked).unwrap_or_else(|_| "[]".to_string());
        let started_str = started_at.format("%Y-%m-%d %H:%M:%S").to_string();
        self.db
            .write(move |conn| {
                conn.execute(
                    "INSERT INTO sync_runs (
                        trigger, status, years_checked, years_updated,
                        dropped_games, conflict_rows, duration_ms, error_message,
                        started_at, finished_at
                    ) VALUES (?1, 'running', ?2, '[]', 0, 0, 0, NULL, ?3, NULL)",
                    params![trigger_owned, checked_json, started_str],
                )?;
                Ok(conn.last_insert_rowid())
            })
            .await
    }

    #[allow(clippy::too_many_arguments)]
    async fn finish_sync_run(
        &self,
        run_id: i64,
        status: &str,
        years_checked: &[i32],
        years_updated: &[i32],
        dropped_games: usize,
        conflict_rows: usize,
        started_at: DateTime<Utc>,
        finished_at: DateTime<Utc>,
        error_message: Option<&str>,
    ) -> Result<(), ApiError> {
        let status_owned = status.to_string();
        let checked_json =
            serde_json::to_string(years_checked).unwrap_or_else(|_| "[]".to_string());
        let updated_json =
            serde_json::to_string(years_updated).unwrap_or_else(|_| "[]".to_string());
        let duration_ms = finished_at
            .signed_duration_since(started_at)
            .num_milliseconds()
            .max(0);
        let finished_str = finished_at.format("%Y-%m-%d %H:%M:%S").to_string();
        let err_owned = error_message.map(str::to_string);

        self.db
            .write(move |conn| {
                conn.execute(
                    "UPDATE sync_runs
                     SET status = ?1,
                         years_checked = ?2,
                         years_updated = ?3,
                         dropped_games = ?4,
                         conflict_rows = ?5,
                         duration_ms = ?6,
                         error_message = ?7,
                         finished_at = ?8
                     WHERE run_id = ?9",
                    params![
                        status_owned,
                        checked_json,
                        updated_json,
                        dropped_games as i64,
                        conflict_rows as i64,
                        duration_ms,
                        err_owned,
                        finished_str,
                        run_id,
                    ],
                )?;
                conn.execute(
                    "DELETE FROM sync_runs
                     WHERE run_id NOT IN (
                         SELECT run_id FROM sync_runs ORDER BY run_id DESC LIMIT 50
                     )",
                    [],
                )?;
                Ok(())
            })
            .await
    }
}

fn select_target_years(
    discovered: &BTreeMap<i32, DriveFileMeta>,
    existing: &HashMap<i32, ExistingSyncFile>,
    policy: &SyncYearsPolicy,
    override_years: Option<&[i32]>,
) -> (Vec<i32>, Option<usize>) {
    if let Some(req) = override_years {
        let mut out: Vec<i32> = req
            .iter()
            .copied()
            .filter(|y| discovered.contains_key(y))
            .collect();
        out.sort_unstable();
        out.dedup();
        return (out, None);
    }

    match policy {
        SyncYearsPolicy::All => {
            let years: Vec<i32> = discovered.keys().copied().collect();
            (years, None)
        }
        SyncYearsPolicy::Explicit(list) => {
            let years: Vec<i32> = list
                .iter()
                .copied()
                .filter(|y| discovered.contains_key(y))
                .collect();
            (years, None)
        }
        SyncYearsPolicy::Rolling(n) => {
            let mut desc: Vec<i32> = discovered.keys().copied().collect();
            desc.sort_by(|a, b| b.cmp(a));
            let mut selected: Vec<i32> = Vec::new();
            let mut mature_counted = 0usize;
            for year in desc {
                selected.push(year);
                let is_known_nascent = existing
                    .get(&year)
                    .map(|f| (f.game_count.max(0) as usize) < MATURE_YEAR_MIN_GAMES)
                    .unwrap_or(false);
                if !is_known_nascent {
                    mature_counted += 1;
                }
                if mature_counted >= *n {
                    break;
                }
            }
            selected.sort_unstable();
            (selected, Some(*n))
        }
    }
}

pub fn is_eligible_for_zero_key_freeze(
    source_year: i32,
    now: DateTime<Utc>,
    modified_time: Option<&str>,
    synced_at: &str,
) -> bool {
    if source_year >= now.year() {
        return false;
    }
    let Some(feb15_next) = NaiveDate::from_ymd_opt(source_year + 1, 2, 15) else {
        return false;
    };
    if now.date_naive() < feb15_next {
        return false;
    }

    let ref_dt = modified_time
        .and_then(parse_iso_or_sqlite_dt)
        .or_else(|| parse_iso_or_sqlite_dt(synced_at));

    match ref_dt {
        Some(dt) => now.signed_duration_since(dt).num_days() >= 21,
        None => false,
    }
}

fn parse_iso_or_sqlite_dt(raw: &str) -> Option<DateTime<Utc>> {
    if let Ok(dt) = DateTime::parse_from_rfc3339(raw.trim()) {
        return Some(dt.with_timezone(&Utc));
    }
    if let Ok(naive) = NaiveDateTime::parse_from_str(raw.trim(), "%Y-%m-%d %H:%M:%S") {
        return Some(naive.and_utc());
    }
    None
}

fn compute_file_sha256(path: &Path) -> Result<(String, u64), std::io::Error> {
    let mut file = fs::File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    let mut total = 0u64;
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        total += n as u64;
    }
    Ok((format!("{:x}", hasher.finalize()), total))
}
