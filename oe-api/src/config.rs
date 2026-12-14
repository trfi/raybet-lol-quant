use std::collections::BTreeMap;
use std::env;
use std::fmt;
use std::path::{Path, PathBuf};

pub const DEFAULT_DRIVE_FOLDER_ID: &str = "1gLSw0RLjBbtaNy0dgnGQDAZOHIgCe-HH";
pub const DEFAULT_FILE_ID_OVERRIDES: &str =
    "2025:1v6LRphp2kYciU4SXp0PCjEMuev1bDejc,2026:1hnpbrUpBMS1TZI7IovfpKeZfWJH1Aptm";
pub const DEFAULT_DRIVE_API_BASE_URL: &str = "https://www.googleapis.com";
pub const DEFAULT_OAUTH_TOKEN_URL: &str = "https://oauth2.googleapis.com/token";
pub const DEFAULT_DRIVE_EMBED_BASE_URL: &str = "https://drive.google.com";
pub const DEFAULT_DRIVE_USERCONTENT_URL: &str = "https://drive.usercontent.google.com/download";

#[derive(Clone, PartialEq, Eq, Debug)]
pub enum SyncYearsPolicy {
    Rolling(usize),
    Explicit(Vec<i32>),
    All,
}

impl SyncYearsPolicy {
    pub fn parse(raw: &str) -> Result<Self, String> {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return Ok(Self::Rolling(2));
        }
        if trimmed.eq_ignore_ascii_case("all") {
            return Ok(Self::All);
        }
        if let Some(rest) = trimmed
            .strip_prefix("rolling:")
            .or_else(|| trimmed.strip_prefix("ROLLING:"))
        {
            let count: usize = rest
                .trim()
                .parse()
                .map_err(|_| format!("invalid rolling window count: {rest}"))?;
            if count == 0 {
                return Err("rolling window count must be >= 1".to_string());
            }
            return Ok(Self::Rolling(count));
        }

        let mut years = Vec::new();
        for part in trimmed.split(',') {
            let token = part.trim();
            if token.is_empty() {
                continue;
            }
            let year: i32 = token
                .parse()
                .map_err(|_| format!("invalid year in OE_SYNC_YEARS: {token}"))?;
            if !(2014..=2100).contains(&year) {
                return Err(format!("year out of range (2014..=2100): {year}"));
            }
            years.push(year);
        }
        if years.is_empty() {
            return Err("OE_SYNC_YEARS parsed to empty year list".to_string());
        }
        years.sort_unstable();
        years.dedup();
        Ok(Self::Explicit(years))
    }
}

impl fmt::Display for SyncYearsPolicy {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Rolling(n) => write!(f, "rolling:{n}"),
            Self::Explicit(years) => {
                let joined = years
                    .iter()
                    .map(i32::to_string)
                    .collect::<Vec<_>>()
                    .join(",");
                write!(f, "{joined}")
            }
            Self::All => write!(f, "all"),
        }
    }
}

pub fn parse_file_id_overrides(raw: &str) -> BTreeMap<i32, String> {
    let mut map = BTreeMap::new();
    for entry in raw.split(',') {
        let trimmed = entry.trim();
        if trimmed.is_empty() {
            continue;
        }
        if let Some((y_str, id_str)) = trimmed.split_once(':') {
            if let Ok(year) = y_str.trim().parse::<i32>() {
                let id = id_str.trim();
                if !id.is_empty() {
                    map.insert(year, id.to_string());
                }
            }
        }
    }
    map
}

#[derive(Clone)]
pub struct Config {
    pub host: String,
    pub port: u16,
    pub db_path: PathBuf,
    pub seed_dir: PathBuf,
    pub drive_folder_id: String,
    pub file_id_overrides: BTreeMap<i32, String>,
    pub sync_years: SyncYearsPolicy,
    pub google_drive_api_key: Option<String>,
    pub google_drive_client_id: Option<String>,
    pub google_drive_client_secret: Option<String>,
    pub google_drive_refresh_token: Option<String>,
    pub poll_interval_minutes: u64,
    pub zero_key_poll_hours: u64,
    pub stale_days: u32,
    pub api_key: String,
    pub admin_api_key: String,
    pub allow_open_admin: bool,
    pub sync_cooldown_sec: u64,
    pub drive_api_base_url: String,
    pub oauth_token_url: String,
    pub drive_embed_base_url: String,
    pub drive_usercontent_url: String,
}

impl fmt::Debug for Config {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Config")
            .field("host", &self.host)
            .field("port", &self.port)
            .field("db_path", &self.db_path)
            .field("seed_dir", &self.seed_dir)
            .field("drive_folder_id", &self.drive_folder_id)
            .field("file_id_overrides", &self.file_id_overrides)
            .field("sync_years", &self.sync_years)
            .field(
                "google_drive_api_key",
                &self.google_drive_api_key.as_ref().map(|_| "[REDACTED]"),
            )
            .field(
                "google_drive_client_id",
                &self.google_drive_client_id.as_ref().map(|_| "[SET]"),
            )
            .field(
                "google_drive_client_secret",
                &self.google_drive_client_secret.as_ref().map(|_| "[REDACTED]"),
            )
            .field(
                "google_drive_refresh_token",
                &self.google_drive_refresh_token.as_ref().map(|_| "[REDACTED]"),
            )
            .field("poll_interval_minutes", &self.poll_interval_minutes)
            .field("zero_key_poll_hours", &self.zero_key_poll_hours)
            .field("stale_days", &self.stale_days)
            .field(
                "api_key",
                &if self.api_key.is_empty() { "[EMPTY]" } else { "[REDACTED]" },
            )
            .field(
                "admin_api_key",
                &if self.admin_api_key.is_empty() {
                    "[EMPTY]"
                } else {
                    "[REDACTED]"
                },
            )
            .field("allow_open_admin", &self.allow_open_admin)
            .field("sync_cooldown_sec", &self.sync_cooldown_sec)
            .finish()
    }
}

impl Config {
    pub fn from_dotenv_and_env() -> Result<Self, String> {
        let _ = dotenvy::dotenv();
        Self::from_env()
    }

    pub fn from_env() -> Result<Self, String> {
        Self::from_lookup(|key| env::var(key).ok())
    }

    pub fn from_lookup<F>(get: F) -> Result<Self, String>
    where
        F: Fn(&str) -> Option<String>,
    {
        let non_empty = |key: &str| -> Option<String> {
            get(key)
                .map(|v| v.trim().to_string())
                .filter(|v| !v.is_empty())
        };

        let host = non_empty("OE_HOST").unwrap_or_else(|| "0.0.0.0".to_string());
        let port = match non_empty("OE_PORT") {
            Some(v) => v
                .parse::<u16>()
                .map_err(|_| format!("invalid OE_PORT: {v}"))?,
            None => 8080,
        };
        let db_path = non_empty("OE_DB_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/app/data/oe.sqlite3"));
        let seed_dir = non_empty("OE_SEED_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/app/data/seed"));
        let drive_folder_id = non_empty("OE_DRIVE_FOLDER_ID")
            .unwrap_or_else(|| DEFAULT_DRIVE_FOLDER_ID.to_string());

        let mut file_id_overrides = parse_file_id_overrides(DEFAULT_FILE_ID_OVERRIDES);
        if let Some(raw_overrides) = non_empty("OE_FILE_ID_OVERRIDES") {
            for (k, v) in parse_file_id_overrides(&raw_overrides) {
                file_id_overrides.insert(k, v);
            }
        }

        let sync_years = match non_empty("OE_SYNC_YEARS") {
            Some(v) => SyncYearsPolicy::parse(&v)?,
            None => SyncYearsPolicy::Rolling(2),
        };

        let poll_interval_minutes = match non_empty("OE_POLL_INTERVAL_MINUTES") {
            Some(v) => v
                .parse::<u64>()
                .map_err(|_| format!("invalid OE_POLL_INTERVAL_MINUTES: {v}"))?
                .max(1),
            None => 60,
        };
        let zero_key_poll_hours = match non_empty("OE_ZERO_KEY_POLL_HOURS") {
            Some(v) => v
                .parse::<u64>()
                .map_err(|_| format!("invalid OE_ZERO_KEY_POLL_HOURS: {v}"))?
                .max(1),
            None => 6,
        };
        let stale_days = match non_empty("OE_STALE_DAYS") {
            Some(v) => v
                .parse::<u32>()
                .map_err(|_| format!("invalid OE_STALE_DAYS: {v}"))?,
            None => 4,
        };
        let sync_cooldown_sec = match non_empty("OE_SYNC_COOLDOWN_SEC") {
            Some(v) => v
                .parse::<u64>()
                .map_err(|_| format!("invalid OE_SYNC_COOLDOWN_SEC: {v}"))?,
            None => 60,
        };
        let allow_open_admin = non_empty("OE_ALLOW_OPEN_ADMIN")
            .map(|v| matches!(v.to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
            .unwrap_or(false);

        Ok(Self {
            host,
            port,
            db_path,
            seed_dir,
            drive_folder_id,
            file_id_overrides,
            sync_years,
            google_drive_api_key: non_empty("GOOGLE_DRIVE_API_KEY"),
            google_drive_client_id: non_empty("GOOGLE_DRIVE_CLIENT_ID"),
            google_drive_client_secret: non_empty("GOOGLE_DRIVE_CLIENT_SECRET"),
            google_drive_refresh_token: non_empty("GOOGLE_DRIVE_REFRESH_TOKEN"),
            poll_interval_minutes,
            zero_key_poll_hours,
            stale_days,
            api_key: non_empty("OE_API_KEY").unwrap_or_default(),
            admin_api_key: non_empty("OE_ADMIN_API_KEY").unwrap_or_default(),
            allow_open_admin,
            sync_cooldown_sec,
            drive_api_base_url: non_empty("OE_DRIVE_API_BASE_URL")
                .unwrap_or_else(|| DEFAULT_DRIVE_API_BASE_URL.to_string()),
            oauth_token_url: non_empty("OE_OAUTH_TOKEN_URL")
                .unwrap_or_else(|| DEFAULT_OAUTH_TOKEN_URL.to_string()),
            drive_embed_base_url: non_empty("OE_DRIVE_EMBED_BASE_URL")
                .unwrap_or_else(|| DEFAULT_DRIVE_EMBED_BASE_URL.to_string()),
            drive_usercontent_url: non_empty("OE_DRIVE_USERCONTENT_URL")
                .unwrap_or_else(|| DEFAULT_DRIVE_USERCONTENT_URL.to_string()),
        })
    }

    pub fn test_default(db_path: PathBuf) -> Self {
        let seed_dir = db_path
            .parent()
            .unwrap_or_else(|| Path::new("."))
            .join("seed");
        Self {
            host: "127.0.0.1".to_string(),
            port: 0,
            db_path,
            seed_dir,
            drive_folder_id: DEFAULT_DRIVE_FOLDER_ID.to_string(),
            file_id_overrides: parse_file_id_overrides(DEFAULT_FILE_ID_OVERRIDES),
            sync_years: SyncYearsPolicy::Rolling(2),
            google_drive_api_key: None,
            google_drive_client_id: None,
            google_drive_client_secret: None,
            google_drive_refresh_token: None,
            poll_interval_minutes: 60,
            zero_key_poll_hours: 6,
            stale_days: 4,
            api_key: String::new(),
            admin_api_key: String::new(),
            allow_open_admin: false,
            sync_cooldown_sec: 60,
            drive_api_base_url: DEFAULT_DRIVE_API_BASE_URL.to_string(),
            oauth_token_url: DEFAULT_OAUTH_TOKEN_URL.to_string(),
            drive_embed_base_url: DEFAULT_DRIVE_EMBED_BASE_URL.to_string(),
            drive_usercontent_url: DEFAULT_DRIVE_USERCONTENT_URL.to_string(),
        }
    }

    pub fn tmp_dir(&self) -> PathBuf {
        self.db_path
            .parent()
            .unwrap_or_else(|| Path::new("."))
            .join("tmp")
    }

    pub fn has_oauth2(&self) -> bool {
        self.google_drive_client_id.is_some()
            && self.google_drive_client_secret.is_some()
            && self.google_drive_refresh_token.is_some()
    }

    pub fn has_api_key(&self) -> bool {
        self.google_drive_api_key.is_some()
    }

    pub fn has_drive_api_credentials(&self) -> bool {
        self.has_oauth2() || self.has_api_key()
    }

    pub fn sync_mode_label(&self) -> &'static str {
        if self.has_oauth2() {
            "oauth2"
        } else if self.has_api_key() {
            "api_key"
        } else {
            "zero_key"
        }
    }
}
