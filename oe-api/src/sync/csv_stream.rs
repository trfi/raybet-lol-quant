use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

use crate::normalize::{
    canonical_patch_prefix, extract_riot_platform_game_id, normalize_name,
};

pub const REQUIRED_COLUMNS: &[&str] = &[
    "gameid",
    "league",
    "year",
    "date",
    "patch",
    "participantid",
    "side",
    "position",
    "playername",
    "teamname",
    "champion",
    "gamelength",
    "result",
    "kills",
    "deaths",
    "assists",
];

pub const OPTIONAL_CORE_COLUMNS: &[&str] = &[
    "datacompleteness",
    "url",
    "split",
    "playoffs",
    "game",
    "playerid",
    "teamid",
    "teamkills",
    "teamdeaths",
    "totalgold",
    "damagetochampions",
    "dpm",
    "damageshare",
    "visionscore",
    "wardsplaced",
    "wardskilled",
    "total cs",
    "cspm",
    "controlwardsbought",
    "ban1",
    "ban2",
    "ban3",
    "ban4",
    "ban5",
    "pick1",
    "pick2",
    "pick3",
    "pick4",
    "pick5",
    "firstblood",
    "firsttower",
    "firstmidtower",
    "firsttothreetowers",
    "firstdragon",
    "firstherald",
    "firstbaron",
    "dragons",
    "elementaldrakes",
    "elders",
    "heralds",
    "void_grubs",
    "atakhans",
    "barons",
    "towers",
    "turretplates",
    "inhibitors",
    "killsat10",
    "deathsat10",
    "goldat10",
    "golddiffat10",
    "killsat15",
    "deathsat15",
    "goldat15",
    "golddiffat15",
    "xpdiffat15",
    "csdiffat15",
];

#[derive(Debug, thiserror::Error)]
pub enum CsvStreamError {
    #[error("HTML content detected instead of CSV: {0}")]
    HtmlPoisoning(String),
    #[error("Missing required CSV column(s): {0}")]
    MissingRequiredColumns(String),
    #[error("CSV parse error: {0}")]
    CsvParse(#[from] csv::Error),
    #[error("I/O error reading CSV: {0}")]
    Io(#[from] std::io::Error),
    #[error("Zero valid games parsed from CSV (dropped_games={dropped_games})")]
    EmptyDataset { dropped_games: usize },
    #[error("Too many malformed/truncated games: dropped={dropped_games}, valid={valid_games}")]
    TooManyDroppedGames {
        dropped_games: usize,
        valid_games: usize,
    },
    #[error("Staging storage error: {0}")]
    Sink(String),
}

#[derive(Debug, Clone)]
pub struct ParsedGameRow {
    pub game_id: String,
    pub source_year: i32,
    pub season_year: i32,
    pub league: String,
    pub league_norm: String,
    pub split: Option<String>,
    pub playoffs: i32,
    pub tournament_label: String,
    pub game_number: Option<i64>,
    pub date_utc: String,
    pub patch_raw: String,
    pub patch_prefix: String,
    pub duration_sec: i64,
    pub datacompleteness: String,
    pub has_early_stats: i32,
    pub riot_platform_game_id: Option<String>,
    pub url: Option<String>,
    pub blue_team: String,
    pub blue_team_norm: String,
    pub blue_team_id: Option<String>,
    pub red_team: String,
    pub red_team_norm: String,
    pub red_team_id: Option<String>,
    pub winner_side: String,
    pub blue_kills: Option<i64>,
    pub red_kills: Option<i64>,
    pub blue_gold: Option<i64>,
    pub red_gold: Option<i64>,
    pub blue_dragons: Option<i64>,
    pub red_dragons: Option<i64>,
    pub blue_elemental_drakes: Option<i64>,
    pub red_elemental_drakes: Option<i64>,
    pub blue_elders: Option<i64>,
    pub red_elders: Option<i64>,
    pub blue_heralds: Option<i64>,
    pub red_heralds: Option<i64>,
    pub blue_void_grubs: Option<i64>,
    pub red_void_grubs: Option<i64>,
    pub blue_atakhans: Option<i64>,
    pub red_atakhans: Option<i64>,
    pub blue_barons: Option<i64>,
    pub red_barons: Option<i64>,
    pub blue_towers: Option<i64>,
    pub red_towers: Option<i64>,
    pub blue_turret_plates: Option<i64>,
    pub red_turret_plates: Option<i64>,
    pub blue_inhibitors: Option<i64>,
    pub red_inhibitors: Option<i64>,
    pub first_blood_side: String,
    pub first_tower_side: String,
    pub first_midtower_side: String,
    pub first_to_three_towers_side: String,
    pub first_dragon_side: String,
    pub first_herald_side: String,
    pub first_baron_side: String,
    pub kills_at_10_blue: Option<i64>,
    pub kills_at_10_red: Option<i64>,
    pub deaths_at_10_blue: Option<i64>,
    pub deaths_at_10_red: Option<i64>,
    pub gold_at_10_blue: Option<i64>,
    pub gold_at_10_red: Option<i64>,
    pub gold_diff_at_10_blue: Option<i64>,
    pub kills_at_15_blue: Option<i64>,
    pub kills_at_15_red: Option<i64>,
    pub deaths_at_15_blue: Option<i64>,
    pub deaths_at_15_red: Option<i64>,
    pub gold_at_15_blue: Option<i64>,
    pub gold_at_15_red: Option<i64>,
    pub gold_diff_at_15_blue: Option<i64>,
    pub xp_diff_at_15_blue: Option<i64>,
    pub cs_diff_at_15_blue: Option<i64>,
    pub blue_picks_json: String,
    pub red_picks_json: String,
    pub blue_bans_json: String,
    pub red_bans_json: String,
}

#[derive(Debug, Clone)]
pub struct ParsedTeamRow {
    pub game_id: String,
    pub side: String,
    pub source_year: i32,
    pub season_year: i32,
    pub league: String,
    pub league_norm: String,
    pub split: Option<String>,
    pub playoffs: i32,
    pub patch_prefix: String,
    pub date_utc: String,
    pub duration_sec: i64,
    pub datacompleteness: String,
    pub has_early_stats: i32,
    pub team_id: Option<String>,
    pub team_name: String,
    pub team_norm: String,
    pub opponent_name: String,
    pub opponent_norm: String,
    pub won: i32,
    pub kills: Option<i64>,
    pub deaths: Option<i64>,
    pub total_gold: Option<i64>,
    pub dragons: Option<i64>,
    pub elemental_drakes: Option<i64>,
    pub elders: Option<i64>,
    pub heralds: Option<i64>,
    pub void_grubs: Option<i64>,
    pub atakhans: Option<i64>,
    pub barons: Option<i64>,
    pub towers: Option<i64>,
    pub turret_plates: Option<i64>,
    pub inhibitors: Option<i64>,
    pub first_blood: Option<i64>,
    pub first_tower: Option<i64>,
    pub first_midtower: Option<i64>,
    pub first_to_three_towers: Option<i64>,
    pub first_dragon: Option<i64>,
    pub first_herald: Option<i64>,
    pub first_baron: Option<i64>,
    pub kills_at_10: Option<i64>,
    pub deaths_at_10: Option<i64>,
    pub gold_at_10: Option<i64>,
    pub gold_diff_at_10: Option<i64>,
    pub kills_at_15: Option<i64>,
    pub deaths_at_15: Option<i64>,
    pub gold_at_15: Option<i64>,
    pub gold_diff_at_15: Option<i64>,
    pub xp_diff_at_15: Option<i64>,
    pub cs_diff_at_15: Option<i64>,
}

#[derive(Debug, Clone)]
pub struct ParsedPlayerRow {
    pub source_year: i32,
    pub game_id: String,
    pub participant_id: i32,
    pub league: String,
    pub league_norm: String,
    pub patch_prefix: String,
    pub date_utc: String,
    pub datacompleteness: String,
    pub team_name: String,
    pub team_norm: String,
    pub player_id: Option<String>,
    pub player_name: String,
    pub player_norm: String,
    pub side: String,
    pub position: String,
    pub champion: String,
    pub champion_norm: String,
    pub won: i32,
    pub kills: Option<i64>,
    pub deaths: Option<i64>,
    pub assists: Option<i64>,
    pub total_cs: Option<i64>,
    pub cspm: Option<f64>,
    pub total_gold: Option<i64>,
    pub damage_to_champions: Option<i64>,
    pub dpm: Option<f64>,
    pub damage_share: Option<f64>,
    pub vision_score: Option<i64>,
    pub wards_placed: Option<i64>,
    pub wards_killed: Option<i64>,
    pub control_wards_bought: Option<i64>,
    pub kills_at_10: Option<i64>,
    pub deaths_at_10: Option<i64>,
    pub gold_at_10: Option<i64>,
    pub gold_diff_at_10: Option<i64>,
    pub kills_at_15: Option<i64>,
    pub deaths_at_15: Option<i64>,
    pub gold_at_15: Option<i64>,
    pub gold_diff_at_15: Option<i64>,
    pub xp_diff_at_15: Option<i64>,
    pub cs_diff_at_15: Option<i64>,
}

#[derive(Debug, Clone)]
pub struct ParsedDraftRow {
    pub source_year: i32,
    pub game_id: String,
    pub league_norm: String,
    pub patch_prefix: String,
    pub date_utc: String,
    pub side: String,
    pub action: String,
    pub slot: i32,
    pub champion: String,
    pub champion_norm: String,
    pub won: i32,
}

#[derive(Debug, Clone)]
pub struct ParsedGameBundle {
    pub game: ParsedGameRow,
    pub teams: [ParsedTeamRow; 2],
    pub players: Vec<ParsedPlayerRow>,
    pub drafts: Vec<ParsedDraftRow>,
}

#[derive(Debug, Clone, Copy)]
pub struct CsvParseSummary {
    pub row_count: usize,
    pub game_count: usize,
    pub dropped_games: usize,
}

#[derive(Default)]
struct RawGameBucket {
    blue_team: Option<csv::StringRecord>,
    red_team: Option<csv::StringRecord>,
    players: Vec<(i32, csv::StringRecord)>,
    malformed: bool,
}

impl RawGameBucket {
    fn is_complete_12(&self) -> bool {
        !self.malformed
            && self.blue_team.is_some()
            && self.red_team.is_some()
            && self.players.len() == 10
    }
}

struct ColMap {
    idx: HashMap<String, usize>,
}

impl ColMap {
    fn from_headers(headers: &csv::StringRecord) -> Result<Self, CsvStreamError> {
        if let Some(first) = headers.get(0) {
            let probe = first.trim_start_matches('\u{feff}').trim_start().to_ascii_lowercase();
            if probe.starts_with("<!doctype")
                || probe.starts_with("<html")
                || probe.starts_with("<head")
                || probe.starts_with("<body")
                || probe.starts_with("<script")
            {
                return Err(CsvStreamError::HtmlPoisoning(
                    "first line looks like an HTML document".to_string(),
                ));
            }
        }

        let mut idx = HashMap::with_capacity(headers.len());
        for (i, raw) in headers.iter().enumerate() {
            let cleaned = if i == 0 {
                raw.trim_start_matches('\u{feff}')
            } else {
                raw
            };
            let key = cleaned.trim().to_ascii_lowercase();
            if !key.is_empty() {
                idx.entry(key).or_insert(i);
            }
        }

        let mut missing = Vec::new();
        for &req in REQUIRED_COLUMNS {
            if !idx.contains_key(req) {
                missing.push(req);
            }
        }
        if !missing.is_empty() {
            return Err(CsvStreamError::MissingRequiredColumns(missing.join(", ")));
        }

        for &opt in OPTIONAL_CORE_COLUMNS {
            if !idx.contains_key(opt) {
                tracing::warn!(column = opt, "optional core OE CSV column missing; defaulting to NULL");
            }
        }

        Ok(Self { idx })
    }

    fn str<'a>(&self, rec: &'a csv::StringRecord, col: &str) -> &'a str {
        self.idx
            .get(col)
            .and_then(|&i| rec.get(i))
            .map(str::trim)
            .unwrap_or("")
    }

    fn opt_str(&self, rec: &csv::StringRecord, col: &str) -> Option<String> {
        let s = self.str(rec, col);
        if is_null_token(s) {
            None
        } else {
            Some(s.to_string())
        }
    }

    fn opt_i64(&self, rec: &csv::StringRecord, col: &str) -> Option<i64> {
        parse_opt_i64(self.str(rec, col))
    }

    fn opt_f64(&self, rec: &csv::StringRecord, col: &str) -> Option<f64> {
        parse_opt_f64(self.str(rec, col))
    }
}

fn is_null_token(s: &str) -> bool {
    let t = s.trim();
    t.is_empty() || t.eq_ignore_ascii_case("na") || t.eq_ignore_ascii_case("null")
}

pub fn parse_opt_i64(raw: &str) -> Option<i64> {
    let t = raw.trim();
    if is_null_token(t) {
        return None;
    }
    if let Ok(v) = t.parse::<i64>() {
        return Some(v);
    }
    t.parse::<f64>()
        .ok()
        .filter(|f| f.is_finite())
        .map(|f| f.round() as i64)
}

pub fn parse_opt_f64(raw: &str) -> Option<f64> {
    let t = raw.trim();
    if is_null_token(t) {
        return None;
    }
    t.parse::<f64>().ok().filter(|f| f.is_finite())
}

fn clean_champion(raw: &str) -> Option<String> {
    let t = raw.trim();
    if t.is_empty()
        || t.eq_ignore_ascii_case("na")
        || t.eq_ignore_ascii_case("none")
        || t.eq_ignore_ascii_case("null")
        || t.eq_ignore_ascii_case("no ban")
    {
        return None;
    }
    if normalize_name(t).is_empty() {
        return None;
    }
    Some(t.to_string())
}

fn normalize_date_utc(raw: &str) -> Option<String> {
    let t = raw.trim();
    if t.len() < 10 {
        return None;
    }
    let replaced = if t.as_bytes().get(10) == Some(&b'T') {
        format!("{} {}", &t[..10], &t[11..])
    } else {
        t.to_string()
    };
    if replaced.len() >= 19 {
        Some(replaced[..19].to_string())
    } else if replaced.len() == 10 {
        Some(format!("{replaced} 00:00:00"))
    } else {
        None
    }
}

fn map_role(pos: &str) -> &'static str {
    match pos.trim().to_ascii_lowercase().as_str() {
        "top" => "TOP",
        "jng" | "jungle" => "JUNGLE",
        "mid" | "middle" => "MID",
        "bot" | "adc" | "bottom" => "BOT",
        "sup" | "support" => "SUPPORT",
        _ => "UNKNOWN",
    }
}

fn resolve_first_side(blue_val: Option<i64>, red_val: Option<i64>) -> String {
    if blue_val == Some(1) {
        "blue".to_string()
    } else if red_val == Some(1) {
        "red".to_string()
    } else {
        "unknown".to_string()
    }
}

pub fn looks_like_html_prefix(bytes: &[u8]) -> bool {
    let text = String::from_utf8_lossy(bytes);
    let trimmed = text.trim_start_matches('\u{feff}').trim_start().to_ascii_lowercase();
    trimmed.starts_with("<!doctype")
        || trimmed.starts_with("<html")
        || trimmed.starts_with("<head")
        || trimmed.starts_with("<body")
        || trimmed.starts_with("<script")
}

pub fn stream_csv_path<F>(
    csv_path: &Path,
    source_year: i32,
    on_batch: F,
) -> Result<CsvParseSummary, CsvStreamError>
where
    F: FnMut(&[ParsedGameBundle]) -> Result<(), String>,
{
    let file = File::open(csv_path)?;
    let reader = BufReader::with_capacity(64 * 1024, file);
    stream_csv_reader(reader, source_year, on_batch)
}

pub fn stream_csv_reader<R, F>(
    mut reader: R,
    source_year: i32,
    mut on_batch: F,
) -> Result<CsvParseSummary, CsvStreamError>
where
    R: BufRead,
    F: FnMut(&[ParsedGameBundle]) -> Result<(), String>,
{
    let peek = reader.fill_buf()?;
    if peek.is_empty() {
        return Err(CsvStreamError::EmptyDataset { dropped_games: 0 });
    }
    if looks_like_html_prefix(&peek[..peek.len().min(512)]) {
        return Err(CsvStreamError::HtmlPoisoning(
            "stream begins with HTML tag".to_string(),
        ));
    }

    let mut csv_rdr = csv::ReaderBuilder::new()
        .flexible(true)
        .has_headers(true)
        .from_reader(reader);

    let headers = csv_rdr.headers()?.clone();
    let cols = ColMap::from_headers(&headers)?;

    let mut row_count: usize = 0;
    let mut game_count: usize = 0;
    let mut dropped_games: usize = 0;

    let mut active_gid: Option<String> = None;
    let mut active_bucket = RawGameBucket::default();
    let mut pending_non_contiguous: HashMap<String, RawGameBucket> = HashMap::new();
    let mut completed_gids: HashSet<String> = HashSet::new();

    // ~165 games * ~12 rows = ~2,000 SQL rows per batch flush
    const BATCH_GAMES: usize = 165;
    let mut batch: Vec<ParsedGameBundle> = Vec::with_capacity(BATCH_GAMES);

    let mut record = csv::StringRecord::new();
    while csv_rdr.read_record(&mut record)? {
        row_count += 1;
        let gid = cols.str(&record, "gameid");
        if gid.is_empty() {
            continue;
        }

        if completed_gids.contains(gid) {
            // Duplicate trailing rows for an already-completed 12-row game; mark malformed drop
            tracing::warn!(game_id = gid, "extra row found after 12-row game already completed");
            dropped_games += 1;
            continue;
        }

        if active_gid.as_deref() != Some(gid) {
            if let Some(prev_id) = active_gid.take() {
                let prev_bucket = std::mem::take(&mut active_bucket);
                if prev_bucket.is_complete_12() {
                    match build_game_bundle(&prev_id, source_year, prev_bucket, &cols) {
                        Some(bundle) => {
                            completed_gids.insert(prev_id);
                            batch.push(bundle);
                            game_count += 1;
                            if batch.len() >= BATCH_GAMES {
                                on_batch(&batch).map_err(CsvStreamError::Sink)?;
                                batch.clear();
                            }
                        }
                        None => dropped_games += 1,
                    }
                } else {
                    pending_non_contiguous.insert(prev_id, prev_bucket);
                }
            }
            active_gid = Some(gid.to_string());
            active_bucket = pending_non_contiguous.remove(gid).unwrap_or_default();
        }

        push_record_to_bucket(&mut active_bucket, &record, &cols);
        if active_bucket.is_complete_12() {
            let finished_id = active_gid.take().unwrap();
            let finished_bucket = std::mem::take(&mut active_bucket);
            match build_game_bundle(&finished_id, source_year, finished_bucket, &cols) {
                Some(bundle) => {
                    completed_gids.insert(finished_id);
                    batch.push(bundle);
                    game_count += 1;
                    if batch.len() >= BATCH_GAMES {
                        on_batch(&batch).map_err(CsvStreamError::Sink)?;
                        batch.clear();
                    }
                }
                None => dropped_games += 1,
            }
        }
    }

    if let Some(last_id) = active_gid.take() {
        if active_bucket.is_complete_12() {
            match build_game_bundle(&last_id, source_year, active_bucket, &cols) {
                Some(bundle) => {
                    batch.push(bundle);
                    game_count += 1;
                }
                None => dropped_games += 1,
            }
        } else {
            dropped_games += 1;
        }
    }

    for (gid, bucket) in pending_non_contiguous {
        if bucket.is_complete_12() {
            match build_game_bundle(&gid, source_year, bucket, &cols) {
                Some(bundle) => {
                    batch.push(bundle);
                    game_count += 1;
                }
                None => dropped_games += 1,
            }
        } else {
            tracing::warn!(
                game_id = %gid,
                players = bucket.players.len(),
                has_blue = bucket.blue_team.is_some(),
                has_red = bucket.red_team.is_some(),
                "dropping incomplete/truncated game"
            );
            dropped_games += 1;
        }
    }

    if !batch.is_empty() {
        on_batch(&batch).map_err(CsvStreamError::Sink)?;
        batch.clear();
    }

    if game_count == 0 {
        return Err(CsvStreamError::EmptyDataset { dropped_games });
    }
    let total = game_count + dropped_games;
    if dropped_games > 5 && (dropped_games as f64) > 0.02 * (total as f64) {
        return Err(CsvStreamError::TooManyDroppedGames {
            dropped_games,
            valid_games: game_count,
        });
    }

    Ok(CsvParseSummary {
        row_count,
        game_count,
        dropped_games,
    })
}

fn push_record_to_bucket(bucket: &mut RawGameBucket, record: &csv::StringRecord, cols: &ColMap) {
    let pos = cols.str(record, "position");
    let side_raw = cols.str(record, "side").to_ascii_lowercase();
    let pid = cols.opt_i64(record, "participantid").unwrap_or(-1) as i32;

    if pos.eq_ignore_ascii_case("team") || pid == 100 || pid == 200 {
        if side_raw == "blue" || pid == 100 {
            if bucket.blue_team.is_some() {
                bucket.malformed = true;
            } else {
                bucket.blue_team = Some(record.clone());
            }
        } else if side_raw == "red" || pid == 200 {
            if bucket.red_team.is_some() {
                bucket.malformed = true;
            } else {
                bucket.red_team = Some(record.clone());
            }
        } else {
            bucket.malformed = true;
        }
    } else if (1..=10).contains(&pid) {
        if bucket.players.iter().any(|(existing_pid, _)| *existing_pid == pid) {
            bucket.malformed = true;
        } else {
            bucket.players.push((pid, record.clone()));
        }
    } else {
        bucket.malformed = true;
    }
}

fn build_game_bundle(
    game_id: &str,
    source_year: i32,
    mut bucket: RawGameBucket,
    cols: &ColMap,
) -> Option<ParsedGameBundle> {
    if !bucket.is_complete_12() {
        return None;
    }
    let blue = bucket.blue_team.take()?;
    let red = bucket.red_team.take()?;
    bucket.players.sort_by_key(|(pid, _)| *pid);

    let league = cols.str(&blue, "league").to_string();
    let league_norm = normalize_name(&league);
    if league.is_empty() || league_norm.is_empty() {
        return None;
    }

    let season_year = cols
        .opt_i64(&blue, "year")
        .map(|y| y as i32)
        .unwrap_or(source_year);
    let split = cols.opt_str(&blue, "split");
    let playoffs = cols.opt_i64(&blue, "playoffs").unwrap_or(0) as i32;
    let game_number = cols.opt_i64(&blue, "game");
    let date_utc = normalize_date_utc(cols.str(&blue, "date"))?;

    let patch_raw = cols.str(&blue, "patch").to_string();
    let mut patch_prefix = canonical_patch_prefix(&patch_raw);
    if patch_prefix.is_empty() && !patch_raw.is_empty() {
        patch_prefix = patch_raw.clone();
    }

    let duration_sec = cols.opt_i64(&blue, "gamelength").unwrap_or(0);
    if duration_sec <= 0 {
        return None;
    }

    let datacompleteness = cols
        .opt_str(&blue, "datacompleteness")
        .unwrap_or_else(|| "unknown".to_string())
        .to_ascii_lowercase();
    let is_complete = datacompleteness == "complete";

    let url = cols
        .opt_str(&blue, "url")
        .or_else(|| cols.opt_str(&red, "url"));
    let riot_platform_game_id = extract_riot_platform_game_id(game_id);

    let blue_team = cols.str(&blue, "teamname").to_string();
    let red_team = cols.str(&red, "teamname").to_string();
    if blue_team.is_empty() || red_team.is_empty() {
        return None;
    }
    let blue_team_norm = normalize_name(&blue_team);
    let red_team_norm = normalize_name(&red_team);
    let blue_team_id = cols.opt_str(&blue, "teamid");
    let red_team_id = cols.opt_str(&red, "teamid");

    let blue_won = cols.opt_i64(&blue, "result") == Some(1);
    let red_won = cols.opt_i64(&red, "result") == Some(1);
    let winner_side = if blue_won {
        "blue".to_string()
    } else if red_won {
        "red".to_string()
    } else {
        "unknown".to_string()
    };

    let mut label_parts = vec![league.as_str()];
    let year_str = season_year.to_string();
    label_parts.push(&year_str);
    if let Some(ref s) = split {
        if !s.is_empty() {
            label_parts.push(s.as_str());
        }
    }
    if playoffs == 1 {
        label_parts.push("Playoffs");
    }
    let tournament_label = label_parts.join(" ");

    let blue_kills = cols
        .opt_i64(&blue, "teamkills")
        .or_else(|| cols.opt_i64(&blue, "kills"));
    let red_kills = cols
        .opt_i64(&red, "teamkills")
        .or_else(|| cols.opt_i64(&red, "kills"));
    let blue_deaths = cols
        .opt_i64(&blue, "teamdeaths")
        .or_else(|| cols.opt_i64(&blue, "deaths"));
    let red_deaths = cols
        .opt_i64(&red, "teamdeaths")
        .or_else(|| cols.opt_i64(&red, "deaths"));

    let blue_gold = cols.opt_i64(&blue, "totalgold");
    let red_gold = cols.opt_i64(&red, "totalgold");
    let blue_dragons = cols.opt_i64(&blue, "dragons");
    let red_dragons = cols.opt_i64(&red, "dragons");
    let blue_elemental_drakes = cols.opt_i64(&blue, "elementaldrakes");
    let red_elemental_drakes = cols.opt_i64(&red, "elementaldrakes");
    let blue_elders = cols.opt_i64(&blue, "elders");
    let red_elders = cols.opt_i64(&red, "elders");
    let blue_heralds = cols.opt_i64(&blue, "heralds");
    let red_heralds = cols.opt_i64(&red, "heralds");
    let blue_void_grubs = cols.opt_i64(&blue, "void_grubs");
    let red_void_grubs = cols.opt_i64(&red, "void_grubs");
    let blue_atakhans = cols.opt_i64(&blue, "atakhans");
    let red_atakhans = cols.opt_i64(&red, "atakhans");
    let blue_barons = cols.opt_i64(&blue, "barons");
    let red_barons = cols.opt_i64(&red, "barons");
    let blue_towers = cols.opt_i64(&blue, "towers");
    let red_towers = cols.opt_i64(&red, "towers");
    let blue_turret_plates = cols.opt_i64(&blue, "turretplates");
    let red_turret_plates = cols.opt_i64(&red, "turretplates");
    let blue_inhibitors = cols.opt_i64(&blue, "inhibitors");
    let red_inhibitors = cols.opt_i64(&red, "inhibitors");

    let fb_blue = cols.opt_i64(&blue, "firstblood");
    let fb_red = cols.opt_i64(&red, "firstblood");
    let ft_blue = cols.opt_i64(&blue, "firsttower");
    let ft_red = cols.opt_i64(&red, "firsttower");
    let fmid_blue = cols.opt_i64(&blue, "firstmidtower");
    let fmid_red = cols.opt_i64(&red, "firstmidtower");
    let f3t_blue = cols.opt_i64(&blue, "firsttothreetowers");
    let f3t_red = cols.opt_i64(&red, "firsttothreetowers");
    let fd_blue = cols.opt_i64(&blue, "firstdragon");
    let fd_red = cols.opt_i64(&red, "firstdragon");
    let fh_blue = cols.opt_i64(&blue, "firstherald");
    let fh_red = cols.opt_i64(&red, "firstherald");

    let mut fbaron_blue = cols.opt_i64(&blue, "firstbaron");
    let mut fbaron_red = cols.opt_i64(&red, "firstbaron");
    if is_complete {
        if let (Some(bb), Some(rb)) = (blue_barons, red_barons) {
            if bb + rb == 0 {
                if fbaron_blue.is_none() {
                    fbaron_blue = Some(0);
                }
                if fbaron_red.is_none() {
                    fbaron_red = Some(0);
                }
            }
        }
    }

    let kills_at_10_blue = cols.opt_i64(&blue, "killsat10");
    let kills_at_10_red = cols.opt_i64(&red, "killsat10");
    let deaths_at_10_blue = cols.opt_i64(&blue, "deathsat10");
    let deaths_at_10_red = cols.opt_i64(&red, "deathsat10");
    let gold_at_10_blue = cols.opt_i64(&blue, "goldat10");
    let gold_at_10_red = cols.opt_i64(&red, "goldat10");
    let gold_diff_at_10_blue = cols.opt_i64(&blue, "golddiffat10");
    let gold_diff_at_10_red = cols.opt_i64(&red, "golddiffat10");

    let kills_at_15_blue = cols.opt_i64(&blue, "killsat15");
    let kills_at_15_red = cols.opt_i64(&red, "killsat15");
    let deaths_at_15_blue = cols.opt_i64(&blue, "deathsat15");
    let deaths_at_15_red = cols.opt_i64(&red, "deathsat15");
    let gold_at_15_blue = cols.opt_i64(&blue, "goldat15");
    let gold_at_15_red = cols.opt_i64(&red, "goldat15");
    let gold_diff_at_15_blue = cols.opt_i64(&blue, "golddiffat15");
    let gold_diff_at_15_red = cols.opt_i64(&red, "golddiffat15");
    let xp_diff_at_15_blue = cols.opt_i64(&blue, "xpdiffat15");
    let xp_diff_at_15_red = cols.opt_i64(&red, "xpdiffat15");
    let cs_diff_at_15_blue = cols.opt_i64(&blue, "csdiffat15");
    let cs_diff_at_15_red = cols.opt_i64(&red, "csdiffat15");

    let has_early_stats = if gold_at_10_blue.is_some()
        || gold_diff_at_10_blue.is_some()
        || kills_at_10_blue.is_some()
        || gold_at_15_blue.is_some()
        || gold_diff_at_15_blue.is_some()
        || kills_at_15_blue.is_some()
    {
        1
    } else {
        0
    };

    let mut player_rows = Vec::with_capacity(10);
    let mut blue_player_champs: Vec<Option<String>> = Vec::with_capacity(5);
    let mut red_player_champs: Vec<Option<String>> = Vec::with_capacity(5);

    for (pid, prec) in &bucket.players {
        let pside_raw = cols.str(prec, "side").to_ascii_lowercase();
        let pside = if pside_raw == "blue" || *pid <= 5 {
            "blue"
        } else {
            "red"
        };
        let pteam = {
            let t = cols.str(prec, "teamname");
            if t.is_empty() {
                if pside == "blue" {
                    blue_team.clone()
                } else {
                    red_team.clone()
                }
            } else {
                t.to_string()
            }
        };
        let pteam_norm = normalize_name(&pteam);
        let player_name = cols.str(prec, "playername").to_string();
        let player_norm = normalize_name(&player_name);
        let champ_opt = clean_champion(cols.str(prec, "champion"));
        let champion = champ_opt.clone().unwrap_or_default();
        let champion_norm = normalize_name(&champion);

        if pside == "blue" {
            blue_player_champs.push(champ_opt);
        } else {
            red_player_champs.push(champ_opt);
        }

        let pwon = cols
            .opt_i64(prec, "result")
            .map(|v| i32::from(v == 1))
            .unwrap_or_else(|| {
                if pside == "blue" {
                    i32::from(blue_won)
                } else {
                    i32::from(red_won)
                }
            });

        player_rows.push(ParsedPlayerRow {
            source_year,
            game_id: game_id.to_string(),
            participant_id: *pid,
            league: league.clone(),
            league_norm: league_norm.clone(),
            patch_prefix: patch_prefix.clone(),
            date_utc: date_utc.clone(),
            datacompleteness: datacompleteness.clone(),
            team_name: pteam,
            team_norm: pteam_norm,
            player_id: cols.opt_str(prec, "playerid"),
            player_name,
            player_norm,
            side: pside.to_string(),
            position: map_role(cols.str(prec, "position")).to_string(),
            champion,
            champion_norm,
            won: pwon,
            kills: cols.opt_i64(prec, "kills"),
            deaths: cols.opt_i64(prec, "deaths"),
            assists: cols.opt_i64(prec, "assists"),
            total_cs: cols.opt_i64(prec, "total cs"),
            cspm: cols.opt_f64(prec, "cspm"),
            total_gold: cols.opt_i64(prec, "totalgold"),
            damage_to_champions: cols.opt_i64(prec, "damagetochampions"),
            dpm: cols.opt_f64(prec, "dpm"),
            damage_share: cols.opt_f64(prec, "damageshare"),
            vision_score: cols.opt_i64(prec, "visionscore"),
            wards_placed: cols.opt_i64(prec, "wardsplaced"),
            wards_killed: cols.opt_i64(prec, "wardskilled"),
            control_wards_bought: cols.opt_i64(prec, "controlwardsbought"),
            kills_at_10: cols.opt_i64(prec, "killsat10"),
            deaths_at_10: cols.opt_i64(prec, "deathsat10"),
            gold_at_10: cols.opt_i64(prec, "goldat10"),
            gold_diff_at_10: cols.opt_i64(prec, "golddiffat10"),
            kills_at_15: cols.opt_i64(prec, "killsat15"),
            deaths_at_15: cols.opt_i64(prec, "deathsat15"),
            gold_at_15: cols.opt_i64(prec, "goldat15"),
            gold_diff_at_15: cols.opt_i64(prec, "golddiffat15"),
            xp_diff_at_15: cols.opt_i64(prec, "xpdiffat15"),
            cs_diff_at_15: cols.opt_i64(prec, "csdiffat15"),
        });
    }

    let mut drafts = Vec::with_capacity(20);
    let (blue_bans, mut b_ban_drafts) = extract_draft_slots(
        &blue,
        bucket.players.first().map(|(_, r)| r),
        cols,
        "ban",
        &[],
        source_year,
        game_id,
        &league_norm,
        &patch_prefix,
        &date_utc,
        "blue",
        i32::from(blue_won),
    );
    drafts.append(&mut b_ban_drafts);

    let (red_bans, mut r_ban_drafts) = extract_draft_slots(
        &red,
        bucket.players.get(5).map(|(_, r)| r),
        cols,
        "ban",
        &[],
        source_year,
        game_id,
        &league_norm,
        &patch_prefix,
        &date_utc,
        "red",
        i32::from(red_won),
    );
    drafts.append(&mut r_ban_drafts);

    let (blue_picks, mut b_pick_drafts) = extract_draft_slots(
        &blue,
        None,
        cols,
        "pick",
        &blue_player_champs,
        source_year,
        game_id,
        &league_norm,
        &patch_prefix,
        &date_utc,
        "blue",
        i32::from(blue_won),
    );
    drafts.append(&mut b_pick_drafts);

    let (red_picks, mut r_pick_drafts) = extract_draft_slots(
        &red,
        None,
        cols,
        "pick",
        &red_player_champs,
        source_year,
        game_id,
        &league_norm,
        &patch_prefix,
        &date_utc,
        "red",
        i32::from(red_won),
    );
    drafts.append(&mut r_pick_drafts);

    let blue_picks_json = serde_json::to_string(&blue_picks).unwrap_or_else(|_| "[]".to_string());
    let red_picks_json = serde_json::to_string(&red_picks).unwrap_or_else(|_| "[]".to_string());
    let blue_bans_json = serde_json::to_string(&blue_bans).unwrap_or_else(|_| "[]".to_string());
    let red_bans_json = serde_json::to_string(&red_bans).unwrap_or_else(|_| "[]".to_string());

    let game_row = ParsedGameRow {
        game_id: game_id.to_string(),
        source_year,
        season_year,
        league: league.clone(),
        league_norm: league_norm.clone(),
        split: split.clone(),
        playoffs,
        tournament_label,
        game_number,
        date_utc: date_utc.clone(),
        patch_raw,
        patch_prefix: patch_prefix.clone(),
        duration_sec,
        datacompleteness: datacompleteness.clone(),
        has_early_stats,
        riot_platform_game_id,
        url,
        blue_team: blue_team.clone(),
        blue_team_norm: blue_team_norm.clone(),
        blue_team_id: blue_team_id.clone(),
        red_team: red_team.clone(),
        red_team_norm: red_team_norm.clone(),
        red_team_id: red_team_id.clone(),
        winner_side,
        blue_kills,
        red_kills,
        blue_gold,
        red_gold,
        blue_dragons,
        red_dragons,
        blue_elemental_drakes,
        red_elemental_drakes,
        blue_elders,
        red_elders,
        blue_heralds,
        red_heralds,
        blue_void_grubs,
        red_void_grubs,
        blue_atakhans,
        red_atakhans,
        blue_barons,
        red_barons,
        blue_towers,
        red_towers,
        blue_turret_plates,
        red_turret_plates,
        blue_inhibitors,
        red_inhibitors,
        first_blood_side: resolve_first_side(fb_blue, fb_red),
        first_tower_side: resolve_first_side(ft_blue, ft_red),
        first_midtower_side: resolve_first_side(fmid_blue, fmid_red),
        first_to_three_towers_side: resolve_first_side(f3t_blue, f3t_red),
        first_dragon_side: resolve_first_side(fd_blue, fd_red),
        first_herald_side: resolve_first_side(fh_blue, fh_red),
        first_baron_side: resolve_first_side(fbaron_blue, fbaron_red),
        kills_at_10_blue,
        kills_at_10_red,
        deaths_at_10_blue,
        deaths_at_10_red,
        gold_at_10_blue,
        gold_at_10_red,
        gold_diff_at_10_blue,
        kills_at_15_blue,
        kills_at_15_red,
        deaths_at_15_blue,
        deaths_at_15_red,
        gold_at_15_blue,
        gold_at_15_red,
        gold_diff_at_15_blue,
        xp_diff_at_15_blue,
        cs_diff_at_15_blue,
        blue_picks_json,
        red_picks_json,
        blue_bans_json,
        red_bans_json,
    };

    let blue_team_row = ParsedTeamRow {
        game_id: game_id.to_string(),
        side: "blue".to_string(),
        source_year,
        season_year,
        league: league.clone(),
        league_norm: league_norm.clone(),
        split: split.clone(),
        playoffs,
        patch_prefix: patch_prefix.clone(),
        date_utc: date_utc.clone(),
        duration_sec,
        datacompleteness: datacompleteness.clone(),
        has_early_stats,
        team_id: blue_team_id,
        team_name: blue_team.clone(),
        team_norm: blue_team_norm.clone(),
        opponent_name: red_team.clone(),
        opponent_norm: red_team_norm.clone(),
        won: i32::from(blue_won),
        kills: blue_kills,
        deaths: blue_deaths,
        total_gold: blue_gold,
        dragons: blue_dragons,
        elemental_drakes: blue_elemental_drakes,
        elders: blue_elders,
        heralds: blue_heralds,
        void_grubs: blue_void_grubs,
        atakhans: blue_atakhans,
        barons: blue_barons,
        towers: blue_towers,
        turret_plates: blue_turret_plates,
        inhibitors: blue_inhibitors,
        first_blood: fb_blue,
        first_tower: ft_blue,
        first_midtower: fmid_blue,
        first_to_three_towers: f3t_blue,
        first_dragon: fd_blue,
        first_herald: fh_blue,
        first_baron: fbaron_blue,
        kills_at_10: kills_at_10_blue,
        deaths_at_10: deaths_at_10_blue,
        gold_at_10: gold_at_10_blue,
        gold_diff_at_10: gold_diff_at_10_blue,
        kills_at_15: kills_at_15_blue,
        deaths_at_15: deaths_at_15_blue,
        gold_at_15: gold_at_15_blue,
        gold_diff_at_15: gold_diff_at_15_blue,
        xp_diff_at_15: xp_diff_at_15_blue,
        cs_diff_at_15: cs_diff_at_15_blue,
    };

    let red_team_row = ParsedTeamRow {
        game_id: game_id.to_string(),
        side: "red".to_string(),
        source_year,
        season_year,
        league,
        league_norm,
        split,
        playoffs,
        patch_prefix,
        date_utc,
        duration_sec,
        datacompleteness,
        has_early_stats,
        team_id: red_team_id,
        team_name: red_team,
        team_norm: red_team_norm,
        opponent_name: blue_team,
        opponent_norm: blue_team_norm,
        won: i32::from(red_won),
        kills: red_kills,
        deaths: red_deaths,
        total_gold: red_gold,
        dragons: red_dragons,
        elemental_drakes: red_elemental_drakes,
        elders: red_elders,
        heralds: red_heralds,
        void_grubs: red_void_grubs,
        atakhans: red_atakhans,
        barons: red_barons,
        towers: red_towers,
        turret_plates: red_turret_plates,
        inhibitors: red_inhibitors,
        first_blood: fb_red,
        first_tower: ft_red,
        first_midtower: fmid_red,
        first_to_three_towers: f3t_red,
        first_dragon: fd_red,
        first_herald: fh_red,
        first_baron: fbaron_red,
        kills_at_10: kills_at_10_red,
        deaths_at_10: deaths_at_10_red,
        gold_at_10: gold_at_10_red,
        gold_diff_at_10: gold_diff_at_10_red,
        kills_at_15: kills_at_15_red,
        deaths_at_15: deaths_at_15_red,
        gold_at_15: gold_at_15_red,
        gold_diff_at_15: gold_diff_at_15_red,
        xp_diff_at_15: xp_diff_at_15_red,
        cs_diff_at_15: cs_diff_at_15_red,
    };

    Some(ParsedGameBundle {
        game: game_row,
        teams: [blue_team_row, red_team_row],
        players: player_rows,
        drafts,
    })
}

#[allow(clippy::too_many_arguments)]
fn extract_draft_slots(
    team_rec: &csv::StringRecord,
    fallback_rec: Option<&csv::StringRecord>,
    cols: &ColMap,
    action: &str,
    player_champ_fallback: &[Option<String>],
    source_year: i32,
    game_id: &str,
    league_norm: &str,
    patch_prefix: &str,
    date_utc: &str,
    side: &str,
    won: i32,
) -> (Vec<String>, Vec<ParsedDraftRow>) {
    let col_names = match action {
        "ban" => ["ban1", "ban2", "ban3", "ban4", "ban5"],
        _ => ["pick1", "pick2", "pick3", "pick4", "pick5"],
    };

    let mut slots: [Option<String>; 5] = std::array::from_fn(|i| {
        clean_champion(cols.str(team_rec, col_names[i]))
    });

    if slots.iter().all(Option::is_none) {
        if let Some(fb) = fallback_rec {
            slots = std::array::from_fn(|i| clean_champion(cols.str(fb, col_names[i])));
        }
    }
    if slots.iter().all(Option::is_none) && !player_champ_fallback.is_empty() {
        for (i, ch) in player_champ_fallback.iter().take(5).enumerate() {
            slots[i] = ch.clone();
        }
    }

    let mut compact_list = Vec::with_capacity(5);
    let mut rows = Vec::with_capacity(5);
    for (idx, opt_champ) in slots.into_iter().enumerate() {
        if let Some(champ) = opt_champ {
            let champ_norm = normalize_name(&champ);
            if !champ_norm.is_empty() {
                compact_list.push(champ.clone());
                rows.push(ParsedDraftRow {
                    source_year,
                    game_id: game_id.to_string(),
                    league_norm: league_norm.to_string(),
                    patch_prefix: patch_prefix.to_string(),
                    date_utc: date_utc.to_string(),
                    side: side.to_string(),
                    action: action.to_string(),
                    slot: (idx + 1) as i32,
                    champion: champ,
                    champion_norm: champ_norm,
                    won,
                });
            }
        }
    }
    (compact_list, rows)
}
