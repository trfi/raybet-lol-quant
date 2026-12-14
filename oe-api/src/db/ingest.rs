use std::collections::HashMap;
use std::fs;
use std::path::Path;

use chrono::{DateTime, Utc};
use rusqlite::{params, Connection, OpenFlags};

use crate::db::{ratings, schema, Db};
use crate::error::ApiError;
use crate::normalize::build_acronyms_padded;
use crate::sync::csv_stream::{
    self, CsvParseSummary, CsvStreamError, ParsedGameBundle,
};

pub const MATURE_YEAR_MIN_GAMES: usize = 100;

#[derive(Debug, Clone)]
pub struct IngestMeta {
    pub source_year: i32,
    pub drive_file_id: Option<String>,
    pub file_name: String,
    pub modified_time: Option<String>,
    pub sha256: String,
    pub file_size: i64,
    pub source_mode: String,
    pub is_frozen: bool,
    pub force: bool,
    pub rolling_window: Option<usize>,
}

#[derive(Debug, Clone, Copy)]
pub struct IngestOutcome {
    pub source_year: i32,
    pub row_count: usize,
    pub game_count: usize,
    pub dropped_games: usize,
    pub conflict_rows: usize,
    pub pruned_years_count: usize,
}

#[derive(Debug, thiserror::Error)]
pub enum IngestError {
    #[error(transparent)]
    Csv(#[from] CsvStreamError),
    #[error("SQLite staging error: {0}")]
    Sqlite(#[from] rusqlite::Error),
    #[error("API DB error: {0}")]
    Db(#[from] ApiError),
    #[error(
        "Refusing abnormal game count drop for year {source_year}: new={new_count} < 50% of old={old_count} (pass force=true to override)"
    )]
    AbnormalGameCountDrop {
        source_year: i32,
        old_count: i64,
        new_count: usize,
    },
    #[error("Blocking task join error: {0}")]
    Join(String),
}

pub async fn ingest_csv_file(
    db: &Db,
    csv_path: &Path,
    unlink_csv_before_swap: bool,
    meta: IngestMeta,
    now: DateTime<Utc>,
) -> Result<IngestOutcome, IngestError> {
    let staging_path = db
        .tmp_dir()
        .join(format!("staging_{}.sqlite3", meta.source_year));
    let _ = fs::remove_file(&staging_path);

    let csv_path_owned = csv_path.to_path_buf();
    let staging_for_parse = staging_path.clone();
    let source_year = meta.source_year;

    let parse_res = tokio::task::spawn_blocking(move || {
        stage_csv_to_sqlite(&csv_path_owned, &staging_for_parse, source_year)
    })
    .await
    .map_err(|e| IngestError::Join(e.to_string()))?;

    let summary = match parse_res {
        Ok(s) => s,
        Err(err) => {
            let _ = fs::remove_file(&staging_path);
            if unlink_csv_before_swap {
                let _ = fs::remove_file(csv_path);
            }
            return Err(IngestError::Csv(err));
        }
    };

    if unlink_csv_before_swap {
        let _ = fs::remove_file(csv_path);
    }

    let (old_count, existing_year_counts): (Option<i64>, Vec<(i32, i64)>) = db
        .read(move |conn| {
            let old: Option<i64> = conn
                .query_row(
                    "SELECT game_count FROM sync_files WHERE source_year = ?1",
                    params![source_year],
                    |r| r.get(0),
                )
                .ok();
            let mut stmt =
                conn.prepare("SELECT source_year, game_count FROM sync_files ORDER BY source_year DESC")?;
            let rows = stmt
                .query_map([], |r| Ok((r.get::<_, i32>(0)?, r.get::<_, i64>(1)?)))?
                .collect::<Result<Vec<_>, _>>()?;
            Ok((old, rows))
        })
        .await?;

    if !meta.force {
        if let Some(prev) = old_count {
            if prev > 0 && (summary.game_count as f64) < 0.5 * (prev as f64) {
                let _ = fs::remove_file(&staging_path);
                return Err(IngestError::AbnormalGameCountDrop {
                    source_year,
                    old_count: prev,
                    new_count: summary.game_count,
                });
            }
        }
    }

    let pruned_years = match meta.rolling_window {
        Some(n) => compute_rolling_pruned_years(&existing_year_counts, source_year, summary.game_count, n),
        None => Vec::new(),
    };

    let mut excluded_years = Vec::with_capacity(1 + pruned_years.len());
    excluded_years.push(source_year);
    for &py in &pruned_years {
        if !excluded_years.contains(&py) {
            excluded_years.push(py);
        }
    }

    let staging_for_dir = staging_path.clone();
    let live_db_path = db.db_path().to_path_buf();
    let synced_at = now.format("%Y-%m-%d %H:%M:%S").to_string();
    let synced_at_for_pre = synced_at.clone();
    let precompute_res = tokio::task::spawn_blocking(move || {
        precompute_derived_tables_in_staging(
            &staging_for_dir,
            &live_db_path,
            &excluded_years,
            &synced_at_for_pre,
        )
    })
    .await
    .map_err(|e| IngestError::Join(e.to_string()))?;

    if let Err(err) = precompute_res {
        let _ = fs::remove_file(&staging_path);
        return Err(IngestError::Sqlite(err));
    }

    let staging_for_swap = staging_path.clone();
    let pruned_for_swap = pruned_years.clone();
    let meta_clone = meta.clone();

    let swap_res = db
        .write(move |conn| {
            swap_staging_into_main(
                conn,
                &staging_for_swap,
                &meta_clone,
                summary,
                &pruned_for_swap,
                &synced_at,
            )
            .map_err(ApiError::from)
        })
        .await;

    let _ = fs::remove_file(&staging_path);
    let conflict_rows = swap_res?;

    db.checkpoint_and_shrink().await?;
    db.refresh_health_on_success(true, now).await?;

    Ok(IngestOutcome {
        source_year,
        row_count: summary.row_count,
        game_count: summary.game_count,
        dropped_games: summary.dropped_games,
        conflict_rows,
        pruned_years_count: pruned_years.len(),
    })
}

pub fn compute_rolling_pruned_years(
    existing_year_counts: &[(i32, i64)],
    updated_year: i32,
    updated_game_count: usize,
    rolling_n: usize,
) -> Vec<i32> {
    let mut map: HashMap<i32, usize> = existing_year_counts
        .iter()
        .map(|&(y, c)| (y, c.max(0) as usize))
        .collect();
    map.insert(updated_year, updated_game_count);

    let mut years_desc: Vec<(i32, usize)> = map.into_iter().collect();
    years_desc.sort_by_key(|a| std::cmp::Reverse(a.0));

    let mut mature_kept = 0usize;
    let mut pruned = Vec::new();
    for (year, count) in years_desc {
        if mature_kept < rolling_n {
            if count >= MATURE_YEAR_MIN_GAMES {
                mature_kept += 1;
            }
        } else {
            pruned.push(year);
        }
    }
    pruned
}

pub async fn prune_rolling_years_if_needed(
    db: &Db,
    rolling_n: usize,
    now: DateTime<Utc>,
) -> Result<Vec<i32>, IngestError> {
    let existing: Vec<(i32, i64)> = db
        .read(|conn| {
            let mut stmt = conn
                .prepare("SELECT source_year, game_count FROM sync_files ORDER BY source_year DESC")?;
            let rows = stmt
                .query_map([], |r| Ok((r.get::<_, i32>(0)?, r.get::<_, i64>(1)?)))?
                .collect::<Result<Vec<_>, _>>()?;
            Ok(rows)
        })
        .await?;

    let mut mature_kept = 0usize;
    let mut to_prune = Vec::new();
    for (year, count) in existing {
        if mature_kept < rolling_n {
            if (count.max(0) as usize) >= MATURE_YEAR_MIN_GAMES {
                mature_kept += 1;
            }
        } else {
            to_prune.push(year);
        }
    }
    if to_prune.is_empty() {
        return Ok(Vec::new());
    }

    let staging_dir_path = db.tmp_dir().join("staging_prune_dir.sqlite3");
    let _ = fs::remove_file(&staging_dir_path);
    {
        let c = Connection::open(&staging_dir_path)?;
        c.execute_batch(schema::FACT_TABLES_SQL)?;
    }

    let live_db_path = db.db_path().to_path_buf();
    let staging_for_dir = staging_dir_path.clone();
    let excluded = to_prune.clone();
    let updated_at = now.format("%Y-%m-%d %H:%M:%S").to_string();
    tokio::task::spawn_blocking(move || {
        precompute_derived_tables_in_staging(&staging_for_dir, &live_db_path, &excluded, &updated_at)
    })
    .await
    .map_err(|e| IngestError::Join(e.to_string()))??;

    let staging_for_swap = staging_dir_path.clone();
    let pruned_clone = to_prune.clone();
    let res = db
        .write(move |conn| {
            conn.execute(
                "ATTACH DATABASE ?1 AS staging",
                params![staging_for_swap.to_string_lossy().as_ref()],
            )?;
            let tx_res = (|| -> rusqlite::Result<()> {
                let tx = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
                for &y in &pruned_clone {
                    tx.execute("DELETE FROM games WHERE source_year = ?1", params![y])?;
                    tx.execute("DELETE FROM team_game_stats WHERE source_year = ?1", params![y])?;
                    tx.execute("DELETE FROM player_game_stats WHERE source_year = ?1", params![y])?;
                    tx.execute("DELETE FROM game_drafts WHERE source_year = ?1", params![y])?;
                    tx.execute("DELETE FROM sync_files WHERE source_year = ?1", params![y])?;
                }
                tx.execute("DELETE FROM entity_directory", [])?;
                tx.execute(
                    "INSERT INTO entity_directory SELECT * FROM staging.entity_directory",
                    [],
                )?;
                tx.execute("DELETE FROM team_ratings", [])?;
                tx.execute(
                    "INSERT INTO team_ratings SELECT * FROM staging.team_ratings",
                    [],
                )?;
                tx.commit()?;
                Ok(())
            })();
            let _ = conn.execute("DETACH DATABASE staging", []);
            tx_res.map_err(ApiError::from)
        })
        .await;

    let _ = fs::remove_file(&staging_dir_path);
    res?;
    db.checkpoint_and_shrink().await?;
    db.refresh_health_on_success(true, now).await?;
    Ok(to_prune)
}

fn stage_csv_to_sqlite(
    csv_path: &Path,
    staging_path: &Path,
    source_year: i32,
) -> Result<CsvParseSummary, CsvStreamError> {
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
        | OpenFlags::SQLITE_OPEN_CREATE
        | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let mut conn = Connection::open_with_flags(staging_path, flags)
        .map_err(|e| CsvStreamError::Sink(e.to_string()))?;

    conn.execute_batch(
        "PRAGMA journal_mode = OFF;
         PRAGMA synchronous = OFF;
         PRAGMA temp_store = MEMORY;
         PRAGMA cache_size = -16000;
         PRAGMA foreign_keys = OFF;",
    )
    .map_err(|e| CsvStreamError::Sink(e.to_string()))?;

    conn.execute_batch(schema::FACT_TABLES_SQL)
        .map_err(|e| CsvStreamError::Sink(e.to_string()))?;

    stream_csv_to_conn(csv_path, source_year, &mut conn)
}

fn stream_csv_to_conn(
    csv_path: &Path,
    source_year: i32,
    conn: &mut Connection,
) -> Result<CsvParseSummary, CsvStreamError> {
    csv_stream::stream_csv_path(csv_path, source_year, |batch| {
        insert_bundle_batch(conn, batch).map_err(|e| e.to_string())
    })
}

fn insert_bundle_batch(conn: &mut Connection, batch: &[ParsedGameBundle]) -> rusqlite::Result<()> {
    let tx = conn.transaction()?;
    {
        let mut game_stmt = tx.prepare_cached(
            "INSERT OR REPLACE INTO games (
                game_id, source_year, season_year, league, league_norm, split, playoffs,
                tournament_label, game_number, date_utc, patch_raw, patch_prefix, duration_sec,
                datacompleteness, has_early_stats, riot_platform_game_id, url,
                blue_team, blue_team_norm, blue_team_id, red_team, red_team_norm, red_team_id,
                winner_side, blue_kills, red_kills, blue_gold, red_gold,
                blue_dragons, red_dragons, blue_elemental_drakes, red_elemental_drakes,
                blue_elders, red_elders, blue_heralds, red_heralds,
                blue_void_grubs, red_void_grubs, blue_atakhans, red_atakhans,
                blue_barons, red_barons, blue_towers, red_towers,
                blue_turret_plates, red_turret_plates, blue_inhibitors, red_inhibitors,
                first_blood_side, first_tower_side, first_midtower_side,
                first_to_three_towers_side, first_dragon_side, first_herald_side, first_baron_side,
                kills_at_10_blue, kills_at_10_red, deaths_at_10_blue, deaths_at_10_red,
                gold_at_10_blue, gold_at_10_red, gold_diff_at_10_blue,
                kills_at_15_blue, kills_at_15_red, deaths_at_15_blue, deaths_at_15_red,
                gold_at_15_blue, gold_at_15_red, gold_diff_at_15_blue,
                xp_diff_at_15_blue, cs_diff_at_15_blue,
                blue_picks_json, red_picks_json, blue_bans_json, red_bans_json
            ) VALUES (
                ?1, ?2, ?3, ?4, ?5, ?6, ?7,
                ?8, ?9, ?10, ?11, ?12, ?13,
                ?14, ?15, ?16, ?17,
                ?18, ?19, ?20, ?21, ?22, ?23,
                ?24, ?25, ?26, ?27, ?28,
                ?29, ?30, ?31, ?32,
                ?33, ?34, ?35, ?36,
                ?37, ?38, ?39, ?40,
                ?41, ?42, ?43, ?44,
                ?45, ?46, ?47, ?48,
                ?49, ?50, ?51,
                ?52, ?53, ?54, ?55,
                ?56, ?57, ?58, ?59,
                ?60, ?61, ?62,
                ?63, ?64, ?65, ?66,
                ?67, ?68, ?69,
                ?70, ?71,
                ?72, ?73, ?74, ?75
            )",
        )?;

        let mut team_stmt = tx.prepare_cached(
            "INSERT OR REPLACE INTO team_game_stats (
                game_id, side, source_year, season_year, league, league_norm, split, playoffs,
                patch_prefix, date_utc, duration_sec, datacompleteness, has_early_stats,
                team_id, team_name, team_norm, opponent_name, opponent_norm, won,
                kills, deaths, total_gold, dragons, elemental_drakes, elders, heralds,
                void_grubs, atakhans, barons, towers, turret_plates, inhibitors,
                first_blood, first_tower, first_midtower, first_to_three_towers,
                first_dragon, first_herald, first_baron,
                kills_at_10, deaths_at_10, gold_at_10, gold_diff_at_10,
                kills_at_15, deaths_at_15, gold_at_15, gold_diff_at_15, xp_diff_at_15, cs_diff_at_15
            ) VALUES (
                ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8,
                ?9, ?10, ?11, ?12, ?13,
                ?14, ?15, ?16, ?17, ?18, ?19,
                ?20, ?21, ?22, ?23, ?24, ?25, ?26,
                ?27, ?28, ?29, ?30, ?31, ?32,
                ?33, ?34, ?35, ?36,
                ?37, ?38, ?39,
                ?40, ?41, ?42, ?43,
                ?44, ?45, ?46, ?47, ?48, ?49
            )",
        )?;

        let mut player_stmt = tx.prepare_cached(
            "INSERT OR REPLACE INTO player_game_stats (
                source_year, game_id, participant_id, league, league_norm, patch_prefix,
                date_utc, datacompleteness, team_name, team_norm, player_id, player_name,
                player_norm, side, position, champion, champion_norm, won,
                kills, deaths, assists, total_cs, cspm, total_gold,
                damage_to_champions, dpm, damage_share, vision_score,
                wards_placed, wards_killed, control_wards_bought,
                kills_at_10, deaths_at_10, gold_at_10, gold_diff_at_10,
                kills_at_15, deaths_at_15, gold_at_15, gold_diff_at_15, xp_diff_at_15, cs_diff_at_15
            ) VALUES (
                ?1, ?2, ?3, ?4, ?5, ?6,
                ?7, ?8, ?9, ?10, ?11, ?12,
                ?13, ?14, ?15, ?16, ?17, ?18,
                ?19, ?20, ?21, ?22, ?23, ?24,
                ?25, ?26, ?27, ?28,
                ?29, ?30, ?31,
                ?32, ?33, ?34, ?35,
                ?36, ?37, ?38, ?39, ?40, ?41
            )",
        )?;

        let mut draft_stmt = tx.prepare_cached(
            "INSERT OR REPLACE INTO game_drafts (
                source_year, game_id, league_norm, patch_prefix, date_utc,
                side, action, slot, champion, champion_norm, won
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
        )?;

        for bundle in batch {
            let g = &bundle.game;
            game_stmt.execute(params![
                g.game_id,
                g.source_year,
                g.season_year,
                g.league,
                g.league_norm,
                g.split,
                g.playoffs,
                g.tournament_label,
                g.game_number,
                g.date_utc,
                g.patch_raw,
                g.patch_prefix,
                g.duration_sec,
                g.datacompleteness,
                g.has_early_stats,
                g.riot_platform_game_id,
                g.url,
                g.blue_team,
                g.blue_team_norm,
                g.blue_team_id,
                g.red_team,
                g.red_team_norm,
                g.red_team_id,
                g.winner_side,
                g.blue_kills,
                g.red_kills,
                g.blue_gold,
                g.red_gold,
                g.blue_dragons,
                g.red_dragons,
                g.blue_elemental_drakes,
                g.red_elemental_drakes,
                g.blue_elders,
                g.red_elders,
                g.blue_heralds,
                g.red_heralds,
                g.blue_void_grubs,
                g.red_void_grubs,
                g.blue_atakhans,
                g.red_atakhans,
                g.blue_barons,
                g.red_barons,
                g.blue_towers,
                g.red_towers,
                g.blue_turret_plates,
                g.red_turret_plates,
                g.blue_inhibitors,
                g.red_inhibitors,
                g.first_blood_side,
                g.first_tower_side,
                g.first_midtower_side,
                g.first_to_three_towers_side,
                g.first_dragon_side,
                g.first_herald_side,
                g.first_baron_side,
                g.kills_at_10_blue,
                g.kills_at_10_red,
                g.deaths_at_10_blue,
                g.deaths_at_10_red,
                g.gold_at_10_blue,
                g.gold_at_10_red,
                g.gold_diff_at_10_blue,
                g.kills_at_15_blue,
                g.kills_at_15_red,
                g.deaths_at_15_blue,
                g.deaths_at_15_red,
                g.gold_at_15_blue,
                g.gold_at_15_red,
                g.gold_diff_at_15_blue,
                g.xp_diff_at_15_blue,
                g.cs_diff_at_15_blue,
                g.blue_picks_json,
                g.red_picks_json,
                g.blue_bans_json,
                g.red_bans_json,
            ])?;

            for t in &bundle.teams {
                team_stmt.execute(params![
                    t.game_id,
                    t.side,
                    t.source_year,
                    t.season_year,
                    t.league,
                    t.league_norm,
                    t.split,
                    t.playoffs,
                    t.patch_prefix,
                    t.date_utc,
                    t.duration_sec,
                    t.datacompleteness,
                    t.has_early_stats,
                    t.team_id,
                    t.team_name,
                    t.team_norm,
                    t.opponent_name,
                    t.opponent_norm,
                    t.won,
                    t.kills,
                    t.deaths,
                    t.total_gold,
                    t.dragons,
                    t.elemental_drakes,
                    t.elders,
                    t.heralds,
                    t.void_grubs,
                    t.atakhans,
                    t.barons,
                    t.towers,
                    t.turret_plates,
                    t.inhibitors,
                    t.first_blood,
                    t.first_tower,
                    t.first_midtower,
                    t.first_to_three_towers,
                    t.first_dragon,
                    t.first_herald,
                    t.first_baron,
                    t.kills_at_10,
                    t.deaths_at_10,
                    t.gold_at_10,
                    t.gold_diff_at_10,
                    t.kills_at_15,
                    t.deaths_at_15,
                    t.gold_at_15,
                    t.gold_diff_at_15,
                    t.xp_diff_at_15,
                    t.cs_diff_at_15,
                ])?;
            }

            for p in &bundle.players {
                player_stmt.execute(params![
                    p.source_year,
                    p.game_id,
                    p.participant_id,
                    p.league,
                    p.league_norm,
                    p.patch_prefix,
                    p.date_utc,
                    p.datacompleteness,
                    p.team_name,
                    p.team_norm,
                    p.player_id,
                    p.player_name,
                    p.player_norm,
                    p.side,
                    p.position,
                    p.champion,
                    p.champion_norm,
                    p.won,
                    p.kills,
                    p.deaths,
                    p.assists,
                    p.total_cs,
                    p.cspm,
                    p.total_gold,
                    p.damage_to_champions,
                    p.dpm,
                    p.damage_share,
                    p.vision_score,
                    p.wards_placed,
                    p.wards_killed,
                    p.control_wards_bought,
                    p.kills_at_10,
                    p.deaths_at_10,
                    p.gold_at_10,
                    p.gold_diff_at_10,
                    p.kills_at_15,
                    p.deaths_at_15,
                    p.gold_at_15,
                    p.gold_diff_at_15,
                    p.xp_diff_at_15,
                    p.cs_diff_at_15,
                ])?;
            }

            for d in &bundle.drafts {
                draft_stmt.execute(params![
                    d.source_year,
                    d.game_id,
                    d.league_norm,
                    d.patch_prefix,
                    d.date_utc,
                    d.side,
                    d.action,
                    d.slot,
                    d.champion,
                    d.champion_norm,
                    d.won,
                ])?;
            }
        }
    }
    tx.commit()
}

struct EntityAcc {
    display_name: String,
    external_id: Option<String>,
    games_count: i64,
    latest_date_utc: String,
    league_counts: HashMap<String, (i64, String)>,
}

impl EntityAcc {
    fn observe(
        &mut self,
        display_name: &str,
        external_id: Option<&str>,
        league: &str,
        date_utc: &str,
        count_delta: i64,
    ) {
        self.games_count += count_delta;
        if date_utc >= self.latest_date_utc.as_str() {
            if !display_name.is_empty() {
                self.display_name = display_name.to_string();
            }
            if let Some(ext) = external_id {
                if !ext.is_empty() {
                    self.external_id = Some(ext.to_string());
                }
            }
            if date_utc > self.latest_date_utc.as_str() {
                self.latest_date_utc = date_utc.to_string();
            }
        } else if self.external_id.is_none() {
            if let Some(ext) = external_id {
                if !ext.is_empty() {
                    self.external_id = Some(ext.to_string());
                }
            }
        }

        if !league.is_empty() {
            let entry = self
                .league_counts
                .entry(league.to_string())
                .or_insert_with(|| (0, date_utc.to_string()));
            entry.0 += count_delta;
            if date_utc > entry.1.as_str() {
                entry.1 = date_utc.to_string();
            }
        }
    }
}

fn precompute_derived_tables_in_staging(
    staging_path: &Path,
    live_db_path: &Path,
    excluded_source_years: &[i32],
    updated_at: &str,
) -> rusqlite::Result<()> {
    let mut conn = Connection::open(staging_path)?;
    conn.execute_batch(
        "PRAGMA journal_mode = OFF;
         PRAGMA synchronous = OFF;
         PRAGMA temp_store = FILE;
         PRAGMA cache_size = -16000;",
    )?;

    let has_live = live_db_path.exists();
    if has_live {
        conn.execute(
            "ATTACH DATABASE ?1 AS live_db",
            params![live_db_path.to_string_lossy().as_ref()],
        )?;
    }

    let excluded_csv = if excluded_source_years.is_empty() {
        "-1".to_string()
    } else {
        excluded_source_years
            .iter()
            .map(i32::to_string)
            .collect::<Vec<_>>()
            .join(",")
    };

    let build_res = (|| -> rusqlite::Result<()> {
        let mut leagues_map: HashMap<String, EntityAcc> = HashMap::new();
        let mut league_norm_to_display: HashMap<String, String> = HashMap::new();
        let mut teams_map: HashMap<String, EntityAcc> = HashMap::new();
        let mut players_map: HashMap<String, EntityAcc> = HashMap::new();
        let mut champs_map: HashMap<String, EntityAcc> = HashMap::new();

        // 1. Leagues
        let leagues_sql = if has_live {
            format!(
                "SELECT league_norm, league, MAX(date_utc), COUNT(*)
                 FROM (
                     SELECT league_norm, league, date_utc FROM main.games
                     UNION ALL
                     SELECT g.league_norm, g.league, g.date_utc
                     FROM live_db.games g
                     WHERE g.source_year NOT IN ({excluded_csv})
                       AND NOT EXISTS (SELECT 1 FROM main.games sg WHERE sg.game_id = g.game_id)
                 )
                 GROUP BY league_norm, league"
            )
        } else {
            "SELECT league_norm, league, MAX(date_utc), COUNT(*)
             FROM main.games GROUP BY league_norm, league"
                .to_string()
        };
        {
            let mut stmt = conn.prepare(&leagues_sql)?;
            let mut rows = stmt.query([])?;
            while let Some(r) = rows.next()? {
                let norm: String = r.get(0)?;
                if norm.is_empty() {
                    continue;
                }
                let disp: String = r.get(1)?;
                let max_dt: String = r.get(2)?;
                let cnt: i64 = r.get(3)?;
                league_norm_to_display
                    .entry(norm.clone())
                    .or_insert_with(|| disp.clone());
                let acc = leagues_map.entry(norm).or_insert_with(|| EntityAcc {
                    display_name: disp.clone(),
                    external_id: None,
                    games_count: 0,
                    latest_date_utc: String::new(),
                    league_counts: HashMap::new(),
                });
                acc.observe(&disp, None, &disp, &max_dt, cnt);
            }
        }

        // 2. Teams
        let teams_sql = if has_live {
            format!(
                "SELECT team_norm, team_name, team_id, league, MAX(date_utc), COUNT(*)
                 FROM (
                     SELECT team_norm, team_name, team_id, league, date_utc FROM main.team_game_stats
                     UNION ALL
                     SELECT t.team_norm, t.team_name, t.team_id, t.league, t.date_utc
                     FROM live_db.team_game_stats t
                     WHERE t.source_year NOT IN ({excluded_csv})
                       AND NOT EXISTS (SELECT 1 FROM main.games sg WHERE sg.game_id = t.game_id)
                 )
                 GROUP BY team_norm, team_name, team_id, league"
            )
        } else {
            "SELECT team_norm, team_name, team_id, league, MAX(date_utc), COUNT(*)
             FROM main.team_game_stats GROUP BY team_norm, team_name, team_id, league"
                .to_string()
        };
        {
            let mut stmt = conn.prepare(&teams_sql)?;
            let mut rows = stmt.query([])?;
            while let Some(r) = rows.next()? {
                let norm: String = r.get(0)?;
                if norm.is_empty() {
                    continue;
                }
                let disp: String = r.get(1)?;
                let ext: Option<String> = r.get(2)?;
                let league: String = r.get(3)?;
                let max_dt: String = r.get(4)?;
                let cnt: i64 = r.get(5)?;
                let acc = teams_map.entry(norm).or_insert_with(|| EntityAcc {
                    display_name: disp.clone(),
                    external_id: ext.clone(),
                    games_count: 0,
                    latest_date_utc: String::new(),
                    league_counts: HashMap::new(),
                });
                acc.observe(&disp, ext.as_deref(), &league, &max_dt, cnt);
            }
        }

        // 3. Players
        let players_sql = if has_live {
            format!(
                "SELECT player_norm, player_name, player_id, league, MAX(date_utc), COUNT(*)
                 FROM (
                     SELECT player_norm, player_name, player_id, league, date_utc FROM main.player_game_stats
                     UNION ALL
                     SELECT p.player_norm, p.player_name, p.player_id, p.league, p.date_utc
                     FROM live_db.player_game_stats p
                     WHERE p.source_year NOT IN ({excluded_csv})
                       AND NOT EXISTS (SELECT 1 FROM main.games sg WHERE sg.game_id = p.game_id)
                 )
                 GROUP BY player_norm, player_name, player_id, league"
            )
        } else {
            "SELECT player_norm, player_name, player_id, league, MAX(date_utc), COUNT(*)
             FROM main.player_game_stats GROUP BY player_norm, player_name, player_id, league"
                .to_string()
        };
        {
            let mut stmt = conn.prepare(&players_sql)?;
            let mut rows = stmt.query([])?;
            while let Some(r) = rows.next()? {
                let norm: String = r.get(0)?;
                if norm.is_empty() {
                    continue;
                }
                let disp: String = r.get(1)?;
                let ext: Option<String> = r.get(2)?;
                let league: String = r.get(3)?;
                let max_dt: String = r.get(4)?;
                let cnt: i64 = r.get(5)?;
                let acc = players_map.entry(norm).or_insert_with(|| EntityAcc {
                    display_name: disp.clone(),
                    external_id: ext.clone(),
                    games_count: 0,
                    latest_date_utc: String::new(),
                    league_counts: HashMap::new(),
                });
                acc.observe(&disp, ext.as_deref(), &league, &max_dt, cnt);
            }
        }

        // 4. Champions (distinct game appearances per league_norm)
        let champs_sql = if has_live {
            format!(
                "SELECT champion_norm, MAX(champion), league_norm, MAX(date_utc), COUNT(DISTINCT game_id)
                 FROM (
                     SELECT champion_norm, champion, league_norm, date_utc, game_id FROM main.game_drafts
                     UNION ALL
                     SELECT d.champion_norm, d.champion, d.league_norm, d.date_utc, d.game_id
                     FROM live_db.game_drafts d
                     WHERE d.source_year NOT IN ({excluded_csv})
                       AND NOT EXISTS (SELECT 1 FROM main.games sg WHERE sg.game_id = d.game_id)
                 )
                 GROUP BY champion_norm, league_norm"
            )
        } else {
            "SELECT champion_norm, MAX(champion), league_norm, MAX(date_utc), COUNT(DISTINCT game_id)
             FROM main.game_drafts GROUP BY champion_norm, league_norm"
                .to_string()
        };
        {
            let mut stmt = conn.prepare(&champs_sql)?;
            let mut rows = stmt.query([])?;
            while let Some(r) = rows.next()? {
                let norm: String = r.get(0)?;
                if norm.is_empty() {
                    continue;
                }
                let disp: String = r.get(1)?;
                let l_norm: String = r.get(2)?;
                let max_dt: String = r.get(3)?;
                let cnt: i64 = r.get(4)?;
                let league_disp = league_norm_to_display
                    .get(&l_norm)
                    .cloned()
                    .unwrap_or_else(|| l_norm.to_ascii_uppercase());
                let acc = champs_map.entry(norm).or_insert_with(|| EntityAcc {
                    display_name: disp.clone(),
                    external_id: None,
                    games_count: 0,
                    latest_date_utc: String::new(),
                    league_counts: HashMap::new(),
                });
                acc.observe(&disp, None, &league_disp, &max_dt, cnt);
            }
        }

        let rating_rows =
            ratings::compute_team_ratings_for_staging(&conn, has_live, &excluded_csv, updated_at)?;

        let tx = conn.transaction()?;
        tx.execute("DELETE FROM main.entity_directory", [])?;
        {
            let mut ins = tx.prepare(
                "INSERT INTO main.entity_directory (
                    entity_type, norm_name, display_name, external_id, acronyms_padded,
                    primary_league, leagues_json, games_count, latest_date_utc
                ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            )?;

            for (etype, map) in [
                ("league", leagues_map),
                ("team", teams_map),
                ("player", players_map),
                ("champion", champs_map),
            ] {
                for (norm_name, acc) in map {
                    let mut leagues_vec: Vec<(String, i64, String)> = acc
                        .league_counts
                        .into_iter()
                        .map(|(l, (c, dt))| (l, c, dt))
                        .collect();
                    leagues_vec.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| b.2.cmp(&a.2)));
                    let primary_league = leagues_vec.first().map(|x| x.0.clone());
                    let league_names: Vec<String> = leagues_vec.into_iter().map(|x| x.0).collect();
                    let leagues_json =
                        serde_json::to_string(&league_names).unwrap_or_else(|_| "[]".to_string());
                    let acronyms_padded = build_acronyms_padded(&acc.display_name);

                    ins.execute(params![
                        etype,
                        norm_name,
                        acc.display_name,
                        acc.external_id,
                        acronyms_padded,
                        primary_league,
                        leagues_json,
                        acc.games_count,
                        acc.latest_date_utc,
                    ])?;
                }
            }
        }
        ratings::replace_team_ratings(&tx, &rating_rows)?;
        tx.commit()?;
        Ok(())
    })();

    if has_live {
        let _ = conn.execute("DETACH DATABASE live_db", []);
    }
    build_res
}

fn swap_staging_into_main(
    conn: &mut Connection,
    staging_path: &Path,
    meta: &IngestMeta,
    summary: CsvParseSummary,
    pruned_years: &[i32],
    synced_at: &str,
) -> rusqlite::Result<usize> {
    conn.execute(
        "ATTACH DATABASE ?1 AS staging",
        params![staging_path.to_string_lossy().as_ref()],
    )?;

    let res = (|| -> rusqlite::Result<usize> {
        let tx = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        let sy = meta.source_year;

        let cross_year_conflicts: i64 = tx.query_row(
            "SELECT COUNT(*) FROM main.games
             WHERE source_year != ?1 AND game_id IN (SELECT game_id FROM staging.games)",
            params![sy],
            |r| r.get(0),
        )?;

        for tbl in ["games", "team_game_stats", "player_game_stats", "game_drafts"] {
            let del_sql = format!(
                "DELETE FROM main.{tbl}
                 WHERE source_year = ?1 OR game_id IN (SELECT game_id FROM staging.games)"
            );
            tx.execute(&del_sql, params![sy])?;
        }

        for &py in pruned_years {
            for tbl in [
                "games",
                "team_game_stats",
                "player_game_stats",
                "game_drafts",
                "sync_files",
            ] {
                let sql = format!("DELETE FROM main.{tbl} WHERE source_year = ?1");
                tx.execute(&sql, params![py])?;
            }
        }

        let mut conflict_rows: usize = cross_year_conflicts.max(0) as usize;
        for tbl in ["games", "team_game_stats", "player_game_stats", "game_drafts"] {
            let stg_count: i64 = tx.query_row(
                &format!("SELECT COUNT(*) FROM staging.{tbl}"),
                [],
                |r| r.get(0),
            )?;
            let ins_sql = format!(
                "INSERT INTO main.{tbl} SELECT * FROM staging.{tbl} WHERE 1=1 ON CONFLICT DO NOTHING"
            );
            let inserted = tx.execute(&ins_sql, [])?;
            let skipped = (stg_count.max(0) as usize).saturating_sub(inserted);
            conflict_rows += skipped;
        }

        tx.execute("DELETE FROM main.entity_directory", [])?;
        tx.execute(
            "INSERT INTO main.entity_directory SELECT * FROM staging.entity_directory",
            [],
        )?;

        tx.execute("DELETE FROM main.team_ratings", [])?;
        tx.execute(
            "INSERT INTO main.team_ratings SELECT * FROM staging.team_ratings",
            [],
        )?;

        tx.execute(
            "INSERT INTO main.sync_files (
                source_year, drive_file_id, file_name, modified_time, sha256,
                file_size, row_count, game_count, dropped_games, conflict_rows,
                is_frozen, source_mode, synced_at, content_changed_at
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?13)
            ON CONFLICT(source_year) DO UPDATE SET
                drive_file_id = excluded.drive_file_id,
                file_name = excluded.file_name,
                modified_time = excluded.modified_time,
                sha256 = excluded.sha256,
                file_size = excluded.file_size,
                row_count = excluded.row_count,
                game_count = excluded.game_count,
                dropped_games = excluded.dropped_games,
                conflict_rows = excluded.conflict_rows,
                is_frozen = excluded.is_frozen,
                source_mode = excluded.source_mode,
                synced_at = excluded.synced_at,
                content_changed_at = CASE
                    WHEN main.sync_files.sha256 != excluded.sha256 THEN excluded.content_changed_at
                    ELSE COALESCE(main.sync_files.content_changed_at, excluded.content_changed_at)
                END",
            params![
                sy,
                meta.drive_file_id,
                meta.file_name,
                meta.modified_time,
                meta.sha256,
                meta.file_size,
                summary.row_count as i64,
                summary.game_count as i64,
                summary.dropped_games as i64,
                conflict_rows as i64,
                i32::from(meta.is_frozen),
                meta.source_mode,
                synced_at,
            ],
        )?;

        tx.commit()?;
        Ok(conflict_rows)
    })();

    let _ = conn.execute("DETACH DATABASE staging", []);
    res
}
