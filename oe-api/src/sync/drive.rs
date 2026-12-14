use std::collections::BTreeMap;
use std::path::Path;
use std::sync::{Arc, LazyLock};
use std::time::Duration;

use chrono::{DateTime, Utc};
use futures_util::StreamExt;
use regex::Regex;
use reqwest::header::CONTENT_TYPE;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use tokio::fs::File;
use tokio::io::{AsyncWriteExt, BufWriter};
use tokio::sync::Mutex;

use crate::config::Config;
use crate::sync::csv_stream::looks_like_html_prefix;
use crate::sync::Clock;

static OE_FILENAME_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(\d{4})_LoL_esports_match_data_from_OraclesElixir\.csv$").unwrap()
});
static EMBED_ENTRY_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r#"(?s)(?:file/d/|id="entry-)([A-Za-z0-9_-]{15,})[^"]*".*?(\d{4})_LoL_esports_match_data_from_OraclesElixir\.csv"#,
    )
    .unwrap()
});
static DOWNLOAD_FORM_ACTION_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?i)<form[^>]*id=["']download-form["'][^>]*action=["']([^"']+)["']"#).unwrap()
});
static DOWNLOAD_FORM_ACTION_ALT_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?i)<form[^>]*action=["']([^"']+)["'][^>]*id=["']download-form["']"#).unwrap()
});
static UUID_INPUT_RE_A: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?i)<input[^>]*name=["']uuid["'][^>]*value=["']([^"']+)["']"#).unwrap()
});
static UUID_INPUT_RE_B: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?i)<input[^>]*value=["']([^"']+)["'][^>]*name=["']uuid["']"#).unwrap()
});

#[derive(Debug, Clone)]
pub struct DriveFileMeta {
    pub source_year: i32,
    pub file_id: String,
    pub file_name: String,
    pub size: Option<u64>,
    pub modified_time: Option<String>,
    pub sha256_checksum: Option<String>,
}

#[derive(Debug, Clone)]
pub struct DiscoveryResult {
    pub files: BTreeMap<i32, DriveFileMeta>,
    pub used_api: bool,
    pub quota_shifted: bool,
}

#[derive(Debug, Clone)]
pub struct DownloadResult {
    pub source_mode: String,
    pub sha256: String,
    pub file_size: u64,
    pub quota_shifted: bool,
}

#[derive(Debug, thiserror::Error)]
pub enum DriveError {
    #[error("OAuth2 token refresh failed: {0}")]
    OAuthTokenFailed(String),
    #[error("Google Drive discovery returned 0 valid Oracle's Elixir CSV files")]
    DiscoveryEmpty,
    #[error("Google Drive download quota exceeded: {0}")]
    QuotaExceeded(String),
    #[error("Rejected HTML response instead of CSV: {0}")]
    HtmlPoisoning(String),
    #[error("Truncated download stream: expected {expected} bytes, received {actual} bytes")]
    TruncatedStream { expected: u64, actual: u64 },
    #[error("SHA-256 checksum mismatch: expected {expected}, actual {actual}")]
    ChecksumMismatch { expected: String, actual: String },
    #[error("Download timed out: {0}")]
    Timeout(String),
    #[error("Unexpected HTTP status {status}: {detail}")]
    HttpStatus { status: u16, detail: String },
    #[error("Network request failed: {0}")]
    Network(String),
    #[error("File I/O error: {0}")]
    Io(#[from] std::io::Error),
}

impl DriveError {
    pub fn is_quota(&self) -> bool {
        matches!(self, Self::QuotaExceeded(_))
    }
}

#[derive(Debug, Clone)]
struct CachedToken {
    access_token: String,
    expires_at: DateTime<Utc>,
}

#[derive(Deserialize)]
struct OAuthTokenResponse {
    access_token: String,
    #[serde(default = "default_expires_in")]
    expires_in: i64,
}

fn default_expires_in() -> i64 {
    3600
}

#[derive(Deserialize)]
struct DriveListResponse {
    #[serde(default)]
    files: Vec<DriveApiFileItem>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct DriveApiFileItem {
    id: String,
    name: String,
    #[serde(default)]
    size: Option<String>,
    #[serde(default)]
    modified_time: Option<String>,
    #[serde(default)]
    sha256_checksum: Option<String>,
}

#[derive(Deserialize)]
struct DriveCopyResponse {
    id: String,
}

pub struct DriveClient {
    config: Arc<Config>,
    clock: Arc<dyn Clock>,
    http: reqwest::Client,
    token_cache: Mutex<Option<CachedToken>>,
    chunk_timeout: Duration,
    total_timeout: Duration,
}

impl DriveClient {
    pub fn new(config: Arc<Config>, clock: Arc<dyn Clock>) -> Result<Self, String> {
        Self::with_timeouts(
            config,
            clock,
            Duration::from_secs(30),
            Duration::from_secs(180),
        )
    }

    pub fn with_timeouts(
        config: Arc<Config>,
        clock: Arc<dyn Clock>,
        chunk_timeout: Duration,
        total_timeout: Duration,
    ) -> Result<Self, String> {
        let http = reqwest::Client::builder()
            .cookie_store(true)
            .connect_timeout(Duration::from_secs(15))
            .read_timeout(chunk_timeout)
            .user_agent("oe-api/0.1")
            .build()
            .map_err(|e| format!("failed to build reqwest client: {}", e.without_url()))?;
        Ok(Self {
            config,
            clock,
            http,
            token_cache: Mutex::new(None),
            chunk_timeout,
            total_timeout,
        })
    }

    async fn send_with_timeout(
        &self,
        req: reqwest::RequestBuilder,
        label: &str,
    ) -> Result<reqwest::Response, DriveError> {
        tokio::time::timeout(self.chunk_timeout, req.send())
            .await
            .map_err(|_| {
                DriveError::Timeout(format!(
                    "{label} timed out after {}ms waiting for response headers",
                    self.chunk_timeout.as_millis()
                ))
            })?
            .map_err(|e| {
                if e.is_timeout() {
                    DriveError::Timeout(e.without_url().to_string())
                } else {
                    DriveError::Network(e.without_url().to_string())
                }
            })
    }

    async fn get_oauth_access_token(&self) -> Result<String, DriveError> {
        let mut guard = self.token_cache.lock().await;
        let now = self.clock.now();
        if let Some(ref cached) = *guard {
            if now + chrono::Duration::seconds(60) < cached.expires_at {
                return Ok(cached.access_token.clone());
            }
        }

        let client_id = self
            .config
            .google_drive_client_id
            .as_deref()
            .ok_or_else(|| DriveError::OAuthTokenFailed("missing client_id".to_string()))?;
        let client_secret = self
            .config
            .google_drive_client_secret
            .as_deref()
            .ok_or_else(|| DriveError::OAuthTokenFailed("missing client_secret".to_string()))?;
        let refresh_token = self
            .config
            .google_drive_refresh_token
            .as_deref()
            .ok_or_else(|| DriveError::OAuthTokenFailed("missing refresh_token".to_string()))?;

        let form = [
            ("grant_type", "refresh_token"),
            ("client_id", client_id),
            ("client_secret", client_secret),
            ("refresh_token", refresh_token),
        ];

        let resp = self
            .http
            .post(&self.config.oauth_token_url)
            .form(&form)
            .timeout(self.chunk_timeout)
            .send()
            .await
            .map_err(|e| DriveError::OAuthTokenFailed(e.without_url().to_string()))?;

        let status = resp.status();
        if !status.is_success() {
            return Err(DriveError::OAuthTokenFailed(format!(
                "token endpoint returned HTTP {}",
                status.as_u16()
            )));
        }

        let parsed: OAuthTokenResponse = resp
            .json()
            .await
            .map_err(|e| DriveError::OAuthTokenFailed(e.without_url().to_string()))?;

        let ttl_secs = parsed.expires_in.max(120);
        let expires_at = now + chrono::Duration::seconds(ttl_secs);
        *guard = Some(CachedToken {
            access_token: parsed.access_token.clone(),
            expires_at,
        });
        Ok(parsed.access_token)
    }

    pub async fn discover_files(&self) -> Result<DiscoveryResult, DriveError> {
        let mut quota_shifted = false;

        if self.config.has_drive_api_credentials() {
            match self.discover_via_drive_api().await {
                Ok(files) if !files.is_empty() => {
                    return Ok(DiscoveryResult {
                        files,
                        used_api: true,
                        quota_shifted: false,
                    });
                }
                Ok(_) => {
                    tracing::warn!("Drive API files.list returned 0 matching OE files");
                    return Err(DriveError::DiscoveryEmpty);
                }
                Err(err) if err.is_quota() => {
                    tracing::warn!(error = %err, "Drive API discovery hit quota; falling back to embeddedfolderview + overrides");
                    quota_shifted = true;
                }
                Err(err) => {
                    if self.config.has_oauth2() {
                        return Err(err);
                    }
                    tracing::warn!(error = %err, "Drive API key discovery failed; falling back to embeddedfolderview + overrides");
                }
            }
        }

        let files = self.discover_via_zero_key_embed().await?;
        if files.is_empty() {
            return Err(DriveError::DiscoveryEmpty);
        }
        Ok(DiscoveryResult {
            files,
            used_api: false,
            quota_shifted,
        })
    }

    async fn discover_via_drive_api(&self) -> Result<BTreeMap<i32, DriveFileMeta>, DriveError> {
        let url = format!(
            "{}/drive/v3/files",
            self.config.drive_api_base_url.trim_end_matches('/')
        );
        let q = format!(
            "'{}' in parents and trashed=false",
            self.config.drive_folder_id
        );

        let mut req = self.http.get(&url).timeout(self.chunk_timeout).query(&[
            ("q", q.as_str()),
            ("fields", "files(id,name,size,modifiedTime,sha256Checksum)"),
            ("pageSize", "100"),
            ("supportsAllDrives", "true"),
            ("includeItemsFromAllDrives", "true"),
        ]);

        if self.config.has_oauth2() {
            let token = self.get_oauth_access_token().await?;
            req = req.bearer_auth(token);
        } else if let Some(ref api_key) = self.config.google_drive_api_key {
            req = req.query(&[("key", api_key.as_str())]);
        }

        let resp = req
            .send()
            .await
            .map_err(|e| DriveError::Network(e.without_url().to_string()))?;

        let status = resp.status();
        if status.as_u16() == 403 || status.as_u16() == 429 {
            let body = resp.text().await.unwrap_or_default();
            if is_quota_body(&body) || status.as_u16() == 429 {
                return Err(DriveError::QuotaExceeded(format!(
                    "files.list HTTP {}",
                    status.as_u16()
                )));
            }
            return Err(DriveError::HttpStatus {
                status: status.as_u16(),
                detail: sanitize_error_snippet(&body),
            });
        }
        if !status.is_success() {
            return Err(DriveError::HttpStatus {
                status: status.as_u16(),
                detail: "files.list failed".to_string(),
            });
        }

        let list: DriveListResponse = resp
            .json()
            .await
            .map_err(|e| DriveError::Network(e.without_url().to_string()))?;

        let mut map = BTreeMap::new();
        for item in list.files {
            if let Some(caps) = OE_FILENAME_RE.captures(item.name.trim()) {
                if let Ok(year) = caps[1].parse::<i32>() {
                    let size = item.size.as_deref().and_then(|s| s.parse::<u64>().ok());
                    map.insert(
                        year,
                        DriveFileMeta {
                            source_year: year,
                            file_id: item.id,
                            file_name: item.name,
                            size,
                            modified_time: item.modified_time,
                            sha256_checksum: item.sha256_checksum,
                        },
                    );
                }
            }
        }
        Ok(map)
    }

    async fn discover_via_zero_key_embed(&self) -> Result<BTreeMap<i32, DriveFileMeta>, DriveError> {
        let mut map = BTreeMap::new();
        let url = format!(
            "{}/embeddedfolderview?id={}#list",
            self.config.drive_embed_base_url.trim_end_matches('/'),
            self.config.drive_folder_id
        );

        match self.http.get(&url).timeout(self.chunk_timeout).send().await {
            Ok(resp) if resp.status().is_success() => {
                if let Ok(html) = resp.text().await {
                    for caps in EMBED_ENTRY_RE.captures_iter(&html) {
                        let file_id = caps[1].to_string();
                        if let Ok(year) = caps[2].parse::<i32>() {
                            map.insert(
                                year,
                                DriveFileMeta {
                                    source_year: year,
                                    file_id,
                                    file_name: format!(
                                        "{year}_LoL_esports_match_data_from_OraclesElixir.csv"
                                    ),
                                    size: None,
                                    modified_time: None,
                                    sha256_checksum: None,
                                },
                            );
                        }
                    }
                }
            }
            Ok(resp) => {
                tracing::warn!(
                    status = resp.status().as_u16(),
                    "embeddedfolderview returned non-200; relying on OE_FILE_ID_OVERRIDES"
                );
            }
            Err(err) => {
                tracing::warn!(
                    error = %err.without_url(),
                    "embeddedfolderview request failed; relying on OE_FILE_ID_OVERRIDES"
                );
            }
        }

        for (&year, file_id) in &self.config.file_id_overrides {
            map.insert(
                year,
                DriveFileMeta {
                    source_year: year,
                    file_id: file_id.clone(),
                    file_name: format!("{year}_LoL_esports_match_data_from_OraclesElixir.csv"),
                    size: None,
                    modified_time: None,
                    sha256_checksum: None,
                },
            );
        }

        Ok(map)
    }

    pub async fn download_csv_to_path(
        &self,
        meta: &DriveFileMeta,
        dest_path: &Path,
    ) -> Result<DownloadResult, DriveError> {
        if self.config.has_oauth2() {
            return self.download_tier1_oauth2(meta, dest_path).await;
        }
        self.download_tier2_apikey_or_zero_key(meta, dest_path).await
    }

    async fn download_tier1_oauth2(
        &self,
        meta: &DriveFileMeta,
        dest_path: &Path,
    ) -> Result<DownloadResult, DriveError> {
        let token = self.get_oauth_access_token().await?;
        let direct_url = format!(
            "{}/drive/v3/files/{}",
            self.config.drive_api_base_url.trim_end_matches('/'),
            meta.file_id
        );

        let resp = self
            .send_with_timeout(
                self.http
                    .get(&direct_url)
                    .query(&[("alt", "media"), ("acknowledgeAbuse", "true")])
                    .bearer_auth(&token),
                "oauth2 direct download",
            )
            .await?;

        let status = resp.status();
        if status.is_success() {
            let (sha256, file_size) = self
                .stream_response_to_file(resp, dest_path, meta.sha256_checksum.as_deref())
                .await?;
            return Ok(DownloadResult {
                source_mode: "oauth2_direct".to_string(),
                sha256,
                file_size,
                quota_shifted: false,
            });
        }

        if status.as_u16() == 403 || status.as_u16() == 429 {
            let body = resp.text().await.unwrap_or_default();
            if is_quota_body(&body) || status.as_u16() == 429 {
                tracing::info!(
                    year = meta.source_year,
                    "OAuth2 direct download returned {}; falling back to copy -> stream -> delete",
                    status.as_u16()
                );
                return self
                    .download_oauth2_copy_stream_delete(&token, meta, dest_path)
                    .await;
            }
            return Err(DriveError::HttpStatus {
                status: status.as_u16(),
                detail: sanitize_error_snippet(&body),
            });
        }

        Err(DriveError::HttpStatus {
            status: status.as_u16(),
            detail: "oauth2 direct download failed".to_string(),
        })
    }

    async fn download_oauth2_copy_stream_delete(
        &self,
        token: &str,
        meta: &DriveFileMeta,
        dest_path: &Path,
    ) -> Result<DownloadResult, DriveError> {
        let copy_url = format!(
            "{}/drive/v3/files/{}/copy",
            self.config.drive_api_base_url.trim_end_matches('/'),
            meta.file_id
        );
        let copy_body = serde_json::json!({
            "name": format!("oe_tmp_copy_{}.csv", meta.source_year)
        });

        let copy_resp = self
            .http
            .post(&copy_url)
            .bearer_auth(token)
            .json(&copy_body)
            .timeout(self.chunk_timeout)
            .send()
            .await
            .map_err(|e| DriveError::Network(e.without_url().to_string()))?;

        if !copy_resp.status().is_success() {
            let code = copy_resp.status().as_u16();
            let snippet = sanitize_error_snippet(&copy_resp.text().await.unwrap_or_default());
            return Err(DriveError::HttpStatus {
                status: code,
                detail: format!("files.copy failed: {snippet}"),
            });
        }

        let copied: DriveCopyResponse = copy_resp
            .json()
            .await
            .map_err(|e| DriveError::Network(e.without_url().to_string()))?;
        let copy_id = copied.id;

        let dl_url = format!(
            "{}/drive/v3/files/{}",
            self.config.drive_api_base_url.trim_end_matches('/'),
            copy_id
        );

        let dl_res: Result<(String, u64), DriveError> = async {
            let resp = self
                .send_with_timeout(
                    self.http
                        .get(&dl_url)
                        .query(&[("alt", "media"), ("acknowledgeAbuse", "true")])
                        .bearer_auth(token),
                    "oauth2 copy download",
                )
                .await?;

            let status = resp.status();
            if !status.is_success() {
                return Err(DriveError::HttpStatus {
                    status: status.as_u16(),
                    detail: "download of temporary Drive copy failed".to_string(),
                });
            }
            self.stream_response_to_file(resp, dest_path, meta.sha256_checksum.as_deref())
                .await
        }
        .await;

        // Unconditional finally cleanup of temporary Drive copy
        if let Err(del_err) = self.delete_drive_file(token, &copy_id).await {
            tracing::warn!(
                copy_id = %copy_id,
                error = %del_err,
                "failed to delete temporary Drive copy"
            );
        }

        let (sha256, file_size) = dl_res?;
        Ok(DownloadResult {
            source_mode: "oauth2_copy".to_string(),
            sha256,
            file_size,
            quota_shifted: false,
        })
    }

    async fn delete_drive_file(&self, token: &str, file_id: &str) -> Result<(), DriveError> {
        let del_url = format!(
            "{}/drive/v3/files/{}",
            self.config.drive_api_base_url.trim_end_matches('/'),
            file_id
        );
        let resp = self
            .http
            .delete(&del_url)
            .bearer_auth(token)
            .timeout(self.chunk_timeout)
            .send()
            .await
            .map_err(|e| DriveError::Network(e.without_url().to_string()))?;
        if !resp.status().is_success() && resp.status().as_u16() != 404 {
            return Err(DriveError::HttpStatus {
                status: resp.status().as_u16(),
                detail: "files.delete failed".to_string(),
            });
        }
        Ok(())
    }

    async fn download_tier2_apikey_or_zero_key(
        &self,
        meta: &DriveFileMeta,
        dest_path: &Path,
    ) -> Result<DownloadResult, DriveError> {
        let mut quota_shifted = false;

        if let Some(ref api_key) = self.config.google_drive_api_key {
            let api_url = format!(
                "{}/drive/v3/files/{}",
                self.config.drive_api_base_url.trim_end_matches('/'),
                meta.file_id
            );
            let resp = self
                .send_with_timeout(
                    self.http.get(&api_url).query(&[
                        ("alt", "media"),
                        ("acknowledgeAbuse", "true"),
                        ("key", api_key.as_str()),
                    ]),
                    "api_key download",
                )
                .await?;

            let status = resp.status();
            if status.is_success() {
                let (sha256, file_size) = self
                    .stream_response_to_file(resp, dest_path, meta.sha256_checksum.as_deref())
                    .await?;
                return Ok(DownloadResult {
                    source_mode: "api_key".to_string(),
                    sha256,
                    file_size,
                    quota_shifted: false,
                });
            }

            if status.as_u16() == 403 || status.as_u16() == 429 {
                let body = resp.text().await.unwrap_or_default();
                if is_quota_body(&body) || status.as_u16() == 429 {
                    tracing::warn!(
                        year = meta.source_year,
                        "API key alt=media hit quota; attempting zero-key usercontent fallback"
                    );
                    quota_shifted = true;
                } else {
                    return Err(DriveError::HttpStatus {
                        status: status.as_u16(),
                        detail: sanitize_error_snippet(&body),
                    });
                }
            } else {
                return Err(DriveError::HttpStatus {
                    status: status.as_u16(),
                    detail: "api_key download failed".to_string(),
                });
            }
        }

        // Zero-key usercontent download with cookie jar + download-form uuid follow-up
        let resp = self
            .send_with_timeout(
                self.http.get(&self.config.drive_usercontent_url).query(&[
                    ("id", meta.file_id.as_str()),
                    ("export", "download"),
                    ("confirm", "t"),
                ]),
                "usercontent download",
            )
            .await?;

        let status = resp.status();
        if status.as_u16() == 403 || status.as_u16() == 429 {
            return Err(DriveError::QuotaExceeded(format!(
                "usercontent HTTP {}",
                status.as_u16()
            )));
        }
        if !status.is_success() {
            return Err(DriveError::HttpStatus {
                status: status.as_u16(),
                detail: "usercontent download failed".to_string(),
            });
        }

        if response_is_html(&resp) {
            let html = resp
                .text()
                .await
                .map_err(|e| DriveError::Network(e.without_url().to_string()))?;
            if let Some((action_url, uuid)) = parse_download_confirm_form(&html) {
                let follow_url = if action_url.starts_with("http://")
                    || action_url.starts_with("https://")
                {
                    action_url
                } else {
                    self.config.drive_usercontent_url.clone()
                };
                let confirm_resp = self
                    .send_with_timeout(
                        self.http.get(&follow_url).query(&[
                            ("id", meta.file_id.as_str()),
                            ("export", "download"),
                            ("confirm", "t"),
                            ("uuid", uuid.as_str()),
                        ]),
                        "usercontent confirm download",
                    )
                    .await?;
                if !confirm_resp.status().is_success() {
                    let code = confirm_resp.status().as_u16();
                    if code == 403 || code == 429 {
                        return Err(DriveError::QuotaExceeded(format!(
                            "usercontent confirm HTTP {code}"
                        )));
                    }
                    return Err(DriveError::HttpStatus {
                        status: code,
                        detail: "usercontent confirm download failed".to_string(),
                    });
                }
                let (sha256, file_size) = self
                    .stream_response_to_file(
                        confirm_resp,
                        dest_path,
                        meta.sha256_checksum.as_deref(),
                    )
                    .await?;
                return Ok(DownloadResult {
                    source_mode: "zero_key".to_string(),
                    sha256,
                    file_size,
                    quota_shifted,
                });
            }

            if is_quota_body(&html) {
                return Err(DriveError::QuotaExceeded(
                    "zero-key usercontent returned Google Drive quota HTML page".to_string(),
                ));
            }
            return Err(DriveError::HtmlPoisoning(
                "zero-key usercontent returned text/html without download-form uuid".to_string(),
            ));
        }

        let (sha256, file_size) = self
            .stream_response_to_file(resp, dest_path, meta.sha256_checksum.as_deref())
            .await?;
        Ok(DownloadResult {
            source_mode: "zero_key".to_string(),
            sha256,
            file_size,
            quota_shifted,
        })
    }

    async fn stream_response_to_file(
        &self,
        resp: reqwest::Response,
        dest_path: &Path,
        expected_sha256: Option<&str>,
    ) -> Result<(String, u64), DriveError> {
        if response_is_html(&resp) {
            return Err(DriveError::HtmlPoisoning(
                "HTTP response Content-Type is text/html".to_string(),
            ));
        }
        let expected_len = resp.content_length();
        let chunk_timeout = self.chunk_timeout;
        let total_timeout = self.total_timeout;

        let res = tokio::time::timeout(total_timeout, async {
            let file = File::create(dest_path).await?;
            let mut writer = BufWriter::with_capacity(64 * 1024, file);
            let mut hasher = Sha256::new();
            let mut total_bytes: u64 = 0;
            let mut checked_prefix = false;
            let mut stream = resp.bytes_stream();

            loop {
                let next_chunk = tokio::time::timeout(chunk_timeout, stream.next())
                    .await
                    .map_err(|_| DriveError::Timeout("chunk read timed out".to_string()))?;

                match next_chunk {
                    Some(Ok(chunk)) => {
                        if chunk.is_empty() {
                            continue;
                        }
                        if !checked_prefix {
                            checked_prefix = true;
                            if looks_like_html_prefix(&chunk[..chunk.len().min(512)]) {
                                return Err(DriveError::HtmlPoisoning(
                                    "response body begins with HTML markup".to_string(),
                                ));
                            }
                        }
                        hasher.update(&chunk);
                        writer.write_all(&chunk).await?;
                        total_bytes += chunk.len() as u64;
                    }
                    Some(Err(err)) => {
                        return Err(DriveError::Network(err.without_url().to_string()));
                    }
                    None => break,
                }
            }

            writer.flush().await?;
            drop(writer);

            if let Some(exp_len) = expected_len {
                if total_bytes != exp_len {
                    return Err(DriveError::TruncatedStream {
                        expected: exp_len,
                        actual: total_bytes,
                    });
                }
            }

            let actual_sha = format!("{:x}", hasher.finalize());
            if let Some(exp_sha) = expected_sha256 {
                let exp_norm = exp_sha.trim().to_ascii_lowercase();
                if !exp_norm.is_empty() && actual_sha != exp_norm {
                    return Err(DriveError::ChecksumMismatch {
                        expected: exp_norm,
                        actual: actual_sha,
                    });
                }
            }

            Ok((actual_sha, total_bytes))
        })
        .await;

        match res {
            Ok(Ok(pair)) => Ok(pair),
            Ok(Err(err)) => {
                let _ = tokio::fs::remove_file(dest_path).await;
                Err(err)
            }
            Err(_) => {
                let _ = tokio::fs::remove_file(dest_path).await;
                Err(DriveError::Timeout("total download timed out".to_string()))
            }
        }
    }
}

fn response_is_html(resp: &reqwest::Response) -> bool {
    resp.headers()
        .get(CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .map(|ct| ct.to_ascii_lowercase().contains("text/html"))
        .unwrap_or(false)
}

fn is_quota_body(body: &str) -> bool {
    let low = body.to_ascii_lowercase();
    low.contains("downloadquotaexceeded")
        || low.contains("userratelimitexceeded")
        || low.contains("quota exceeded")
        || low.contains("too many users have viewed or downloaded")
}

fn sanitize_error_snippet(body: &str) -> String {
    let compact: String = body
        .chars()
        .take(200)
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    compact.trim().to_string()
}

pub fn parse_download_confirm_form(html: &str) -> Option<(String, String)> {
    let uuid = UUID_INPUT_RE_A
        .captures(html)
        .or_else(|| UUID_INPUT_RE_B.captures(html))
        .map(|c| c[1].to_string())?;
    let action = DOWNLOAD_FORM_ACTION_RE
        .captures(html)
        .or_else(|| DOWNLOAD_FORM_ACTION_ALT_RE.captures(html))
        .map(|c| c[1].replace("&amp;", "&"))
        .unwrap_or_default();
    Some((action, uuid))
}
