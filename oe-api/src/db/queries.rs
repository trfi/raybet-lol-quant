use std::collections::{BTreeSet, HashMap, HashSet};

use chrono::{Duration, NaiveDate, NaiveDateTime, Utc};
use rusqlite::types::Value as SqlValue;
use rusqlite::{params_from_iter, Connection, OptionalExtension, Row};

use crate::db::{Db, HealthSnapshot};
use crate::error::ApiError;
use crate::models::{
    ChampionMetaEntryDto, ChampionRoleBreakdownDto, ChampionsMetaQuery, ChampionsMetaResponseDto,
    GameDetailDto, GamesFilterQuery, H2hGameEntryDto, LeagueSummaryDto, MetricStatsDto,
    PaginationMeta, PatchChampionPriorEntryDto, PatchChampionPriorsDto, PatchSummaryDto,
    PlayerChampionEntryDto, PlayerChampionPoolDto, PlayerChampionPoolQuery, PlayerFormDto,
    PlayerFormQuery, PlayerFormWindowDto, PlayerGameStatDto, RaybetBacktestGamesQuery,
    RaybetGameRecordDto, RaybetMatchBundleRequest, RaybetMatchBundleResponse, RaybetPlayerStatDto,
    ResponseMeta, SearchHitDto, SearchQuery, SyncFileRecordDto, SyncRunRecordDto,
    TeamDirectoryEntryDto, TeamGamesQuery, TeamH2hDto, TeamH2hQuery, TeamRatingSummaryDto,
    TeamSummaryDto, TeamSummaryQuery, TeamsListQuery,
};
use crate::normalize::{canonical_patch_prefix, normalize_aliases, normalize_name};

pub fn build_response_meta(
    snap: &HealthSnapshot,
    complete_only: bool,
    pagination: Option<PaginationMeta>,
) -> ResponseMeta {
    ResponseMeta {
        data_as_of: snap.data_as_of.clone(),
        sync_updated_at: snap.last_synced_at.clone(),
        sync_version: snap.sync_version,
        complete_only,
        pagination,
    }
}

fn parse_date_bounds(
    from: Option<&str>,
    to: Option<&str>,
) -> Result<(Option<String>, Option<String>), ApiError> {
    let from_date = match from.map(str::trim).filter(|s| !s.is_empty()) {
        Some(raw) => Some(
            NaiveDate::parse_from_str(raw, "%Y-%m-%d").map_err(|_| {
                ApiError::bad_request(
                    "INVALID_DATE",
                    format!("Invalid 'from' date '{raw}'; expected YYYY-MM-DD."),
                )
            })?,
        ),
        None => None,
    };

    let to_date = match to.map(str::trim).filter(|s| !s.is_empty()) {
        Some(raw) => Some(
            NaiveDate::parse_from_str(raw, "%Y-%m-%d").map_err(|_| {
                ApiError::bad_request(
                    "INVALID_DATE",
                    format!("Invalid 'to' date '{raw}'; expected YYYY-MM-DD."),
                )
            })?,
        ),
        None => None,
    };

    if let (Some(f), Some(t)) = (from_date, to_date) {
        if f > t {
            return Err(ApiError::bad_request(
                "INVALID_DATE_RANGE",
                "Parameter 'from' cannot be after 'to'.",
            ));
        }
    }

    let from_bound = from_date.map(|d| format!("{} 00:00:00", d.format("%Y-%m-%d")));
    let to_exclusive = match to_date {
        Some(d) => {
            let next_day = d.succ_opt().ok_or_else(|| {
                ApiError::bad_request("INVALID_DATE", "Parameter 'to' overflows date range.")
            })?;
            Some(format!("{} 00:00:00", next_day.format("%Y-%m-%d")))
        }
        None => None,
    };

    Ok((from_bound, to_exclusive))
}

fn collect_league_norms(single: Option<&str>, multi: &[String]) -> Vec<String> {
    let mut raw_list: Vec<String> = Vec::new();
    if let Some(s) = single {
        for part in s.split(',') {
            let trimmed = part.trim();
            if !trimmed.is_empty() {
                raw_list.push(trimmed.to_string());
            }
        }
    }
    raw_list.extend(multi.iter().cloned());
    normalize_aliases(&raw_list)
}

fn collect_entity_norms(primary: Option<&str>, aliases: &[String]) -> Vec<String> {
    let mut raw_list = Vec::with_capacity(aliases.len() + 1);
    if let Some(p) = primary {
        let trimmed = p.trim();
        if !trimmed.is_empty() {
            raw_list.push(trimmed.to_string());
        }
    }
    raw_list.extend(aliases.iter().cloned());
    normalize_aliases(&raw_list)
}

fn normalize_patch_filter(patch: Option<&str>) -> Option<(bool, String)> {
    let trimmed = patch.map(str::trim).filter(|s| !s.is_empty())?;
    let canon = canonical_patch_prefix(trimmed);
    if !canon.is_empty() {
        Some((true, canon))
    } else {
        Some((false, trimmed.to_string()))
    }
}

fn sql_placeholders(count: usize) -> String {
    std::iter::repeat_n("?", count)
        .collect::<Vec<_>>()
        .join(", ")
}

fn escape_like(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        if matches!(ch, '%' | '_' | '\\') {
            out.push('\\');
        }
        out.push(ch);
    }
    out
}

fn parse_json_strings(raw: &str) -> Vec<String> {
    serde_json::from_str::<Vec<String>>(raw)
        .unwrap_or_default()
        .into_iter()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

fn sanitize_raybet_side(raw: &str) -> String {
    match raw.trim().to_ascii_lowercase().as_str() {
        "blue" => "blue".to_string(),
        "red" => "red".to_string(),
        _ => "unknown".to_string(),
    }
}

fn sanitize_raybet_role(raw: &str) -> String {
    match raw.trim().to_ascii_uppercase().as_str() {
        "TOP" => "TOP".to_string(),
        "JNG" | "JUNGLE" => "JUNGLE".to_string(),
        "MID" | "MIDDLE" => "MID".to_string(),
        "BOT" | "BOTTOM" | "ADC" => "BOT".to_string(),
        "SUP" | "SUPPORT" | "UTILITY" => "SUPPORT".to_string(),
        _ => "UNKNOWN".to_string(),
    }
}

fn validate_limit(
    requested: Option<usize>,
    default_val: usize,
    max_cap: usize,
) -> Result<usize, ApiError> {
    match requested {
        Some(0) => Err(ApiError::bad_request(
            "INVALID_LIMIT",
            "Parameter 'limit' must be >= 1.",
        )),
        Some(v) => Ok(v.min(max_cap)),
        None => Ok(default_val.min(max_cap)),
    }
}

fn push_in_clause(
    clauses: &mut Vec<String>,
    params: &mut Vec<SqlValue>,
    column: &str,
    values: &[String],
) {
    if values.is_empty() {
        return;
    }
    if values.len() == 1 {
        clauses.push(format!("{column} = ?"));
        params.push(SqlValue::Text(values[0].clone()));
    } else {
        clauses.push(format!("{column} IN ({})", sql_placeholders(values.len())));
        for v in values {
            params.push(SqlValue::Text(v.clone()));
        }
    }
}

const GAME_SELECT_COLUMNS: &str = "
    g.game_id, g.source_year, g.season_year, g.league, g.split, g.playoffs,
    g.tournament_label, g.game_number, g.date_utc, g.patch_raw, g.patch_prefix,
    g.duration_sec, g.datacompleteness, g.has_early_stats, g.riot_platform_game_id, g.url,
    g.blue_team, g.blue_team_id, g.red_team, g.red_team_id, g.winner_side,
    g.blue_kills, g.red_kills, g.blue_gold, g.red_gold,
    g.blue_dragons, g.red_dragons, g.blue_elemental_drakes, g.red_elemental_drakes,
    g.blue_elders, g.red_elders, g.blue_heralds, g.red_heralds,
    g.blue_void_grubs, g.red_void_grubs, g.blue_atakhans, g.red_atakhans,
    g.blue_barons, g.red_barons, g.blue_towers, g.red_towers,
    g.blue_turret_plates, g.red_turret_plates, g.blue_inhibitors, g.red_inhibitors,
    g.first_blood_side, g.first_tower_side, g.first_midtower_side, g.first_to_three_towers_side,
    g.first_dragon_side, g.first_herald_side, g.first_baron_side,
    g.kills_at_10_blue, g.kills_at_10_red, g.deaths_at_10_blue, g.deaths_at_10_red,
    g.gold_at_10_blue, g.gold_at_10_red, g.gold_diff_at_10_blue,
    g.kills_at_15_blue, g.kills_at_15_red, g.deaths_at_15_blue, g.deaths_at_15_red,
    g.gold_diff_at_15_blue, g.xp_diff_at_15_blue, g.cs_diff_at_15_blue,
    g.blue_picks_json, g.red_picks_json, g.blue_bans_json, g.red_bans_json
";

const RAYBET_GAME_SELECT_COLUMNS: &str = "
    g.game_id, g.tournament_label, g.league, g.date_utc, g.patch_prefix,
    g.blue_team, g.red_team, g.winner_side, g.duration_sec,
    g.blue_kills, g.red_kills, g.blue_gold, g.red_gold,
    g.blue_dragons, g.red_dragons, g.blue_barons, g.red_barons,
    g.blue_towers, g.red_towers,
    g.blue_inhibitors, g.red_inhibitors,
    g.blue_elemental_drakes, g.red_elemental_drakes,
    g.blue_elders, g.red_elders,
    g.blue_heralds, g.red_heralds,
    g.blue_void_grubs, g.red_void_grubs,
    g.blue_turret_plates, g.red_turret_plates,
    g.kills_at_10_blue, g.kills_at_10_red,
    g.deaths_at_10_blue, g.deaths_at_10_red,
    g.gold_diff_at_10_blue,
    g.kills_at_15_blue, g.kills_at_15_red,
    g.deaths_at_15_blue, g.deaths_at_15_red,
    g.gold_diff_at_15_blue,
    g.xp_diff_at_15_blue, g.cs_diff_at_15_blue,
    g.first_blood_side, g.first_tower_side, g.first_dragon_side, g.first_baron_side,
    g.first_herald_side, g.first_midtower_side, g.first_to_three_towers_side,
    g.blue_picks_json, g.red_picks_json, g.blue_bans_json, g.red_bans_json,
    g.riot_platform_game_id
";

const PLAYER_SELECT_COLUMNS: &str = "
    game_id, participant_id, player_id, player_name, team_name, side, position, champion, won,
    kills, deaths, assists, total_cs, cspm, total_gold, damage_to_champions, dpm, damage_share,
    vision_score, wards_placed, wards_killed, control_wards_bought,
    kills_at_10, deaths_at_10, gold_at_10, kills_at_15, deaths_at_15,
    gold_diff_at_15, xp_diff_at_15, cs_diff_at_15
";

const RAYBET_PLAYER_SELECT_COLUMNS: &str = "
    game_id, player_name, team_name, position, side, champion,
    kills, deaths, assists, total_cs, total_gold, damage_to_champions, won,
    dpm, damage_share, cspm, vision_score, kills_at_10, gold_diff_at_15
";

fn map_game_detail_row(row: &Row<'_>) -> rusqlite::Result<GameDetailDto> {
    let mut i = 0usize;
    let mut next = || {
        let cur = i;
        i += 1;
        cur
    };

    let game_id: String = row.get(next())?;
    let source_year: i32 = row.get(next())?;
    let season_year: i32 = row.get(next())?;
    let league: String = row.get(next())?;
    let split: Option<String> = row.get(next())?;
    let playoffs: bool = row.get::<_, i64>(next())? != 0;
    let tournament_label: String = row.get(next())?;
    let game_number: Option<i64> = row.get(next())?;
    let date_utc: String = row.get(next())?;
    let patch_raw: String = row.get(next())?;
    let patch_prefix: String = row.get(next())?;
    let duration_sec: i64 = row.get(next())?;
    let datacompleteness: String = row.get(next())?;
    let has_early_stats: bool = row.get::<_, i64>(next())? != 0;
    let riot_platform_game_id: Option<String> = row.get(next())?;
    let url: Option<String> = row.get(next())?;
    let blue_team: String = row.get(next())?;
    let blue_team_id: Option<String> = row.get(next())?;
    let red_team: String = row.get(next())?;
    let red_team_id: Option<String> = row.get(next())?;
    let winner_side: String = row.get(next())?;
    let blue_kills: Option<i64> = row.get(next())?;
    let red_kills: Option<i64> = row.get(next())?;
    let blue_gold: Option<i64> = row.get(next())?;
    let red_gold: Option<i64> = row.get(next())?;
    let blue_dragons: Option<i64> = row.get(next())?;
    let red_dragons: Option<i64> = row.get(next())?;
    let blue_elemental_drakes: Option<i64> = row.get(next())?;
    let red_elemental_drakes: Option<i64> = row.get(next())?;
    let blue_elders: Option<i64> = row.get(next())?;
    let red_elders: Option<i64> = row.get(next())?;
    let blue_heralds: Option<i64> = row.get(next())?;
    let red_heralds: Option<i64> = row.get(next())?;
    let blue_void_grubs: Option<i64> = row.get(next())?;
    let red_void_grubs: Option<i64> = row.get(next())?;
    let blue_atakhans: Option<i64> = row.get(next())?;
    let red_atakhans: Option<i64> = row.get(next())?;
    let blue_barons: Option<i64> = row.get(next())?;
    let red_barons: Option<i64> = row.get(next())?;
    let blue_towers: Option<i64> = row.get(next())?;
    let red_towers: Option<i64> = row.get(next())?;
    let blue_turret_plates: Option<i64> = row.get(next())?;
    let red_turret_plates: Option<i64> = row.get(next())?;
    let blue_inhibitors: Option<i64> = row.get(next())?;
    let red_inhibitors: Option<i64> = row.get(next())?;
    let first_blood_side: String = row.get(next())?;
    let first_tower_side: String = row.get(next())?;
    let first_midtower_side: String = row.get(next())?;
    let first_to_three_towers_side: String = row.get(next())?;
    let first_dragon_side: String = row.get(next())?;
    let first_herald_side: String = row.get(next())?;
    let first_baron_side: String = row.get(next())?;
    let kills_at_10_blue: Option<i64> = row.get(next())?;
    let kills_at_10_red: Option<i64> = row.get(next())?;
    let deaths_at_10_blue: Option<i64> = row.get(next())?;
    let deaths_at_10_red: Option<i64> = row.get(next())?;
    let gold_at_10_blue: Option<i64> = row.get(next())?;
    let gold_at_10_red: Option<i64> = row.get(next())?;
    let gold_diff_at_10_blue: Option<i64> = row.get(next())?;
    let kills_at_15_blue: Option<i64> = row.get(next())?;
    let kills_at_15_red: Option<i64> = row.get(next())?;
    let deaths_at_15_blue: Option<i64> = row.get(next())?;
    let deaths_at_15_red: Option<i64> = row.get(next())?;
    let gold_diff_at_15_blue: Option<i64> = row.get(next())?;
    let xp_diff_at_15_blue: Option<i64> = row.get(next())?;
    let cs_diff_at_15_blue: Option<i64> = row.get(next())?;
    let blue_picks_raw: String = row.get(next())?;
    let red_picks_raw: String = row.get(next())?;
    let blue_bans_raw: String = row.get(next())?;
    let red_bans_raw: String = row.get(next())?;

    Ok(GameDetailDto {
        game_id,
        source_year,
        season_year,
        league,
        split,
        playoffs,
        tournament_label,
        game_number,
        date_utc,
        patch_raw,
        patch_prefix,
        duration_sec,
        duration_min: duration_sec as f64 / 60.0,
        datacompleteness,
        has_early_stats,
        riot_platform_game_id,
        url,
        blue_team,
        blue_team_id,
        red_team,
        red_team_id,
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
        first_blood_side,
        first_tower_side,
        first_midtower_side,
        first_to_three_towers_side,
        first_dragon_side,
        first_herald_side,
        first_baron_side,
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
        gold_diff_at_15_blue,
        xp_diff_at_15_blue,
        cs_diff_at_15_blue,
        blue_picks: parse_json_strings(&blue_picks_raw),
        red_picks: parse_json_strings(&red_picks_raw),
        blue_bans: parse_json_strings(&blue_bans_raw),
        red_bans: parse_json_strings(&red_bans_raw),
        players: Vec::new(),
    })
}

fn map_player_stat_row(row: &Row<'_>) -> rusqlite::Result<PlayerGameStatDto> {
    let mut i = 0usize;
    let mut next = || {
        let cur = i;
        i += 1;
        cur
    };

    Ok(PlayerGameStatDto {
        game_id: row.get(next())?,
        participant_id: row.get(next())?,
        player_id: row.get(next())?,
        player_name: row.get(next())?,
        team_name: row.get(next())?,
        side: row.get(next())?,
        position: row.get(next())?,
        champion: row.get(next())?,
        won: row.get::<_, i64>(next())? != 0,
        kills: row.get(next())?,
        deaths: row.get(next())?,
        assists: row.get(next())?,
        total_cs: row.get(next())?,
        cspm: row.get(next())?,
        total_gold: row.get(next())?,
        damage_to_champions: row.get(next())?,
        dpm: row.get(next())?,
        damage_share: row.get(next())?,
        vision_score: row.get(next())?,
        wards_placed: row.get(next())?,
        wards_killed: row.get(next())?,
        control_wards_bought: row.get(next())?,
        kills_at_10: row.get(next())?,
        deaths_at_10: row.get(next())?,
        gold_at_10: row.get(next())?,
        kills_at_15: row.get(next())?,
        deaths_at_15: row.get(next())?,
        gold_diff_at_15: row.get(next())?,
        xp_diff_at_15: row.get(next())?,
        cs_diff_at_15: row.get(next())?,
    })
}

fn map_raybet_game_row(row: &Row<'_>) -> rusqlite::Result<RaybetGameRecordDto> {
    let mut i = 0usize;
    let mut next = || {
        let cur = i;
        i += 1;
        cur
    };

    let game_id: String = row.get(next())?;
    let tournament: String = row.get(next())?;
    let league: String = row.get(next())?;
    let date_utc: String = row.get(next())?;
    let patch: String = row.get(next())?;
    let blue_team: String = row.get(next())?;
    let red_team: String = row.get(next())?;
    let winner_side_raw: String = row.get(next())?;
    let duration_sec: i64 = row.get(next())?;
    let blue_kills: Option<i64> = row.get(next())?;
    let red_kills: Option<i64> = row.get(next())?;
    let blue_gold: Option<i64> = row.get(next())?;
    let red_gold: Option<i64> = row.get(next())?;
    let blue_dragons: Option<i64> = row.get(next())?;
    let red_dragons: Option<i64> = row.get(next())?;
    let blue_barons: Option<i64> = row.get(next())?;
    let red_barons: Option<i64> = row.get(next())?;
    let blue_towers: Option<i64> = row.get(next())?;
    let red_towers: Option<i64> = row.get(next())?;
    let blue_inhibitors: Option<i64> = row.get(next())?;
    let red_inhibitors: Option<i64> = row.get(next())?;
    let blue_elemental_drakes: Option<i64> = row.get(next())?;
    let red_elemental_drakes: Option<i64> = row.get(next())?;
    let blue_elders: Option<i64> = row.get(next())?;
    let red_elders: Option<i64> = row.get(next())?;
    let blue_heralds: Option<i64> = row.get(next())?;
    let red_heralds: Option<i64> = row.get(next())?;
    let blue_void_grubs: Option<i64> = row.get(next())?;
    let red_void_grubs: Option<i64> = row.get(next())?;
    let blue_turret_plates: Option<i64> = row.get(next())?;
    let red_turret_plates: Option<i64> = row.get(next())?;
    let kills_at_10_blue: Option<i64> = row.get(next())?;
    let kills_at_10_red: Option<i64> = row.get(next())?;
    let deaths_at_10_blue: Option<i64> = row.get(next())?;
    let deaths_at_10_red: Option<i64> = row.get(next())?;
    let gold_diff_at_10_blue: Option<i64> = row.get(next())?;
    let kills_at_15_blue: Option<i64> = row.get(next())?;
    let kills_at_15_red: Option<i64> = row.get(next())?;
    let deaths_at_15_blue: Option<i64> = row.get(next())?;
    let deaths_at_15_red: Option<i64> = row.get(next())?;
    let gold_diff_at_15_blue: Option<i64> = row.get(next())?;
    let xp_diff_at_15_blue: Option<i64> = row.get(next())?;
    let cs_diff_at_15_blue: Option<i64> = row.get(next())?;
    let first_blood_raw: String = row.get(next())?;
    let first_tower_raw: String = row.get(next())?;
    let first_dragon_raw: String = row.get(next())?;
    let first_baron_raw: String = row.get(next())?;
    let first_herald_raw: String = row.get(next())?;
    let first_midtower_raw: String = row.get(next())?;
    let first_to_three_towers_raw: String = row.get(next())?;
    let blue_picks_raw: String = row.get(next())?;
    let red_picks_raw: String = row.get(next())?;
    let blue_bans_raw: String = row.get(next())?;
    let red_bans_raw: String = row.get(next())?;
    let riot_platform_game_id: Option<String> = row.get(next())?;

    Ok(RaybetGameRecordDto {
        game_id,
        source: "oracles_elixir".to_string(),
        tournament,
        league,
        date_utc,
        patch,
        best_of: 1,
        blue_team,
        red_team,
        winner_side: sanitize_raybet_side(&winner_side_raw),
        blue_kills: blue_kills.unwrap_or(0),
        red_kills: red_kills.unwrap_or(0),
        duration_min: duration_sec as f64 / 60.0,
        blue_gold: blue_gold.unwrap_or(0),
        red_gold: red_gold.unwrap_or(0),
        blue_dragons: blue_dragons.unwrap_or(0),
        red_dragons: red_dragons.unwrap_or(0),
        blue_barons: blue_barons.unwrap_or(0),
        red_barons: red_barons.unwrap_or(0),
        blue_towers: blue_towers.unwrap_or(0),
        red_towers: red_towers.unwrap_or(0),
        blue_inhibitors,
        red_inhibitors,
        blue_elemental_drakes,
        red_elemental_drakes,
        blue_elders,
        red_elders,
        blue_heralds,
        red_heralds,
        blue_void_grubs,
        red_void_grubs,
        blue_turret_plates,
        red_turret_plates,
        kills_at_10_blue,
        kills_at_10_red,
        deaths_at_10_blue,
        deaths_at_10_red,
        gold_diff_at_10_blue,
        kills_at_15_blue,
        kills_at_15_red,
        deaths_at_15_blue,
        deaths_at_15_red,
        gold_diff_at_15_blue,
        xp_diff_at_15_blue,
        cs_diff_at_15_blue,
        first_blood_side: sanitize_raybet_side(&first_blood_raw),
        first_tower_side: sanitize_raybet_side(&first_tower_raw),
        first_dragon_side: sanitize_raybet_side(&first_dragon_raw),
        first_baron_side: sanitize_raybet_side(&first_baron_raw),
        first_herald_side: sanitize_raybet_side(&first_herald_raw),
        first_midtower_side: sanitize_raybet_side(&first_midtower_raw),
        first_to_three_towers_side: sanitize_raybet_side(&first_to_three_towers_raw),
        blue_picks: parse_json_strings(&blue_picks_raw),
        red_picks: parse_json_strings(&red_picks_raw),
        blue_bans: parse_json_strings(&blue_bans_raw),
        red_bans: parse_json_strings(&red_bans_raw),
        riot_platform_game_id,
        players: Vec::new(),
    })
}

fn map_raybet_player_row(row: &Row<'_>) -> rusqlite::Result<RaybetPlayerStatDto> {
    let mut i = 0usize;
    let mut next = || {
        let cur = i;
        i += 1;
        cur
    };

    let game_id: String = row.get(next())?;
    let player_name: String = row.get(next())?;
    let team: String = row.get(next())?;
    let role_raw: String = row.get(next())?;
    let side_raw: String = row.get(next())?;
    let champion: String = row.get(next())?;
    let kills: Option<i64> = row.get(next())?;
    let deaths: Option<i64> = row.get(next())?;
    let assists: Option<i64> = row.get(next())?;
    let cs: Option<i64> = row.get(next())?;
    let gold: Option<i64> = row.get(next())?;
    let damage: Option<i64> = row.get(next())?;
    let won: i64 = row.get(next())?;
    let dpm: Option<f64> = row.get(next())?;
    let damage_share: Option<f64> = row.get(next())?;
    let cspm: Option<f64> = row.get(next())?;
    let vision_score: Option<f64> = row.get::<_, Option<i64>>(next())?.map(|v| v as f64);
    let kills_at_10: Option<i64> = row.get(next())?;
    let gold_diff_at_15: Option<i64> = row.get(next())?;

    Ok(RaybetPlayerStatDto {
        game_id,
        player_name,
        team,
        role: sanitize_raybet_role(&role_raw),
        side: sanitize_raybet_side(&side_raw),
        champion,
        kills: kills.unwrap_or(0),
        deaths: deaths.unwrap_or(0),
        assists: assists.unwrap_or(0),
        cs: cs.unwrap_or(0),
        gold: gold.unwrap_or(0),
        damage: damage.unwrap_or(0),
        won: won != 0,
        dpm,
        damage_share,
        cspm,
        vision_score,
        kills_at_10,
        gold_diff_at_15,
    })
}

fn fetch_team_rating_for_norms(
    conn: &Connection,
    team_norms: &[String],
) -> Result<Option<TeamRatingSummaryDto>, ApiError> {
    if team_norms.is_empty() {
        return Ok(None);
    }
    let sql = format!(
        "SELECT team_norm, team_name, global_elo, global_rd, games_rated, last_game_date,
                win_rate_ahead_15, comeback_rate_behind_15, ahead_15_games, behind_15_games,
                avg_gd15, avg_gd10, avg_xpd15, avg_csd15,
                first_herald_rate, avg_void_grubs, avg_turret_plates,
                avg_inhibitors_for, avg_inhibitors_against, avg_elemental_drakes, avg_elders
         FROM team_ratings
         WHERE team_norm IN ({})
         ORDER BY last_game_date DESC, games_rated DESC
         LIMIT 1",
        sql_placeholders(team_norms.len())
    );
    let params: Vec<SqlValue> = team_norms.iter().cloned().map(SqlValue::Text).collect();
    let rating = conn
        .query_row(&sql, params_from_iter(params.iter()), |row| {
            let last_raw: String = row.get(5)?;
            let last_game_date = if last_raw.trim().is_empty() {
                None
            } else {
                Some(last_raw)
            };
            Ok(TeamRatingSummaryDto {
                team_norm: row.get(0)?,
                team_name: row.get(1)?,
                global_elo: row.get(2)?,
                global_rd: row.get(3)?,
                games_rated: row.get(4)?,
                last_game_date,
                win_rate_ahead_15: row.get(6)?,
                comeback_rate_behind_15: row.get(7)?,
                ahead_15_games: row.get(8)?,
                behind_15_games: row.get(9)?,
                avg_gd15: row.get(10)?,
                avg_gd10: row.get(11)?,
                avg_xpd15: row.get(12)?,
                avg_csd15: row.get(13)?,
                first_herald_rate: row.get(14)?,
                avg_void_grubs: row.get(15)?,
                avg_turret_plates: row.get(16)?,
                avg_inhibitors_for: row.get(17)?,
                avg_inhibitors_against: row.get(18)?,
                avg_elemental_drakes: row.get(19)?,
                avg_elders: row.get(20)?,
            })
        })
        .optional()?;
    Ok(rating)
}

fn fetch_players_for_games(
    conn: &Connection,
    game_ids: &[String],
) -> Result<HashMap<String, Vec<PlayerGameStatDto>>, ApiError> {
    if game_ids.is_empty() {
        return Ok(HashMap::new());
    }
    let mut map: HashMap<String, Vec<PlayerGameStatDto>> = HashMap::with_capacity(game_ids.len());
    for chunk in game_ids.chunks(500) {
        let sql = format!(
            "SELECT {PLAYER_SELECT_COLUMNS}
             FROM player_game_stats
             WHERE game_id IN ({})
             ORDER BY game_id ASC, participant_id ASC",
            sql_placeholders(chunk.len())
        );
        let params: Vec<SqlValue> = chunk.iter().cloned().map(SqlValue::Text).collect();
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(params.iter()), map_player_stat_row)?;
        for row in rows {
            let p = row?;
            map.entry(p.game_id.clone()).or_default().push(p);
        }
    }
    Ok(map)
}

fn fetch_raybet_players_for_games(
    conn: &Connection,
    game_ids: &[String],
) -> Result<HashMap<String, Vec<RaybetPlayerStatDto>>, ApiError> {
    if game_ids.is_empty() {
        return Ok(HashMap::new());
    }
    let mut map: HashMap<String, Vec<RaybetPlayerStatDto>> = HashMap::with_capacity(game_ids.len());
    for chunk in game_ids.chunks(500) {
        let sql = format!(
            "SELECT {RAYBET_PLAYER_SELECT_COLUMNS}
             FROM player_game_stats
             WHERE game_id IN ({})
             ORDER BY game_id ASC, participant_id ASC",
            sql_placeholders(chunk.len())
        );
        let params: Vec<SqlValue> = chunk.iter().cloned().map(SqlValue::Text).collect();
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(params.iter()), map_raybet_player_row)?;
        for row in rows {
            let p = row?;
            map.entry(p.game_id.clone()).or_default().push(p);
        }
    }
    Ok(map)
}

// ---------------------------------------------------------------------------
// 1. /api/v1/sync/status
// ---------------------------------------------------------------------------

pub async fn query_sync_files_and_runs(
    db: &Db,
) -> Result<(Vec<SyncFileRecordDto>, Vec<SyncRunRecordDto>), ApiError> {
    db.read(|conn| {
        let mut files_stmt = conn.prepare(
            "SELECT source_year, drive_file_id, file_name, modified_time, sha256, file_size,
                    row_count, game_count, dropped_games, conflict_rows, is_frozen, source_mode, synced_at
             FROM sync_files
             ORDER BY source_year DESC",
        )?;
        let files = files_stmt
            .query_map([], |row| {
                Ok(SyncFileRecordDto {
                    source_year: row.get(0)?,
                    drive_file_id: row.get(1)?,
                    file_name: row.get(2)?,
                    modified_time: row.get(3)?,
                    sha256: row.get(4)?,
                    file_size: row.get(5)?,
                    row_count: row.get(6)?,
                    game_count: row.get(7)?,
                    dropped_games: row.get(8)?,
                    conflict_rows: row.get(9)?,
                    is_frozen: row.get::<_, i64>(10)? != 0,
                    source_mode: row.get(11)?,
                    synced_at: row.get(12)?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        let mut runs_stmt = conn.prepare(
            "SELECT run_id, trigger, status, years_checked, years_updated, dropped_games,
                    conflict_rows, duration_ms, error_message, started_at, finished_at
             FROM sync_runs
             ORDER BY run_id DESC
             LIMIT 10",
        )?;
        let runs = runs_stmt
            .query_map([], |row| {
                let years_checked: Option<String> = row.get(3)?;
                let years_updated: Option<String> = row.get(4)?;
                Ok(SyncRunRecordDto {
                    run_id: row.get(0)?,
                    trigger: row.get(1)?,
                    status: row.get(2)?,
                    years_checked,
                    years_updated,
                    dropped_games: row.get(5)?,
                    conflict_rows: row.get(6)?,
                    duration_ms: row.get(7)?,
                    error_message: row.get(8)?,
                    started_at: row.get(9)?,
                    finished_at: row.get(10)?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        Ok((files, runs))
    })
    .await
}

// ---------------------------------------------------------------------------
// 2. /api/v1/lol/search
// ---------------------------------------------------------------------------

pub async fn query_search(db: &Db, query: &SearchQuery) -> Result<Vec<SearchHitDto>, ApiError> {
    let raw_q = query
        .q
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| {
            ApiError::bad_request("MISSING_QUERY", "Query parameter 'q' is required.")
        })?;
    let limit = validate_limit(query.limit, 15, 100)?;

    let mut allowed_types: Vec<String> = Vec::new();
    for t in &query.entity_types {
        let lower = t.trim().to_ascii_lowercase();
        match lower.as_str() {
            "team" | "player" | "league" | "champion" => {
                if !allowed_types.contains(&lower) {
                    allowed_types.push(lower);
                }
            }
            "" => {}
            other => {
                return Err(ApiError::bad_request(
                    "INVALID_ENTITY_TYPE",
                    format!(
                        "Unsupported entity type '{other}'; expected one of: team, player, league, champion."
                    ),
                ));
            }
        }
    }

    let q_norm = normalize_name(raw_q);
    if q_norm.is_empty() {
        return Ok(Vec::new());
    }

    db.read(move |conn| {
        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        if !allowed_types.is_empty() {
            push_in_clause(&mut clauses, &mut params, "entity_type", &allowed_types);
        }

        let escaped = escape_like(&q_norm);
        let acronym_pat = format!("% {escaped} %");
        let substr_pat = format!("%{escaped}%");
        clauses.push(
            "(norm_name = ? OR acronyms_padded LIKE ? ESCAPE '\\' OR norm_name LIKE ? ESCAPE '\\')"
                .to_string(),
        );
        params.push(SqlValue::Text(q_norm.clone()));
        params.push(SqlValue::Text(acronym_pat));
        params.push(SqlValue::Text(substr_pat));

        let sql = format!(
            "SELECT entity_type, norm_name, display_name, external_id, acronyms_padded,
                    primary_league, leagues_json, games_count, latest_date_utc
             FROM entity_directory
             WHERE {}",
            clauses.join(" AND ")
        );

        let padded_needle = format!(" {q_norm} ");
        let mut stmt = conn.prepare(&sql)?;
        let mut hits: Vec<SearchHitDto> = Vec::new();
        let rows = stmt.query_map(params_from_iter(params.iter()), |row| {
            let entity_type: String = row.get(0)?;
            let norm_name: String = row.get(1)?;
            let display_name: String = row.get(2)?;
            let external_id: Option<String> = row.get(3)?;
            let acronyms_padded: String = row.get(4)?;
            let primary_league: Option<String> = row.get(5)?;
            let leagues_raw: String = row.get(6)?;
            let games_count: i64 = row.get(7)?;
            let latest_date_utc: Option<String> = row.get(8)?;
            Ok((
                entity_type,
                norm_name,
                display_name,
                external_id,
                acronyms_padded,
                primary_league,
                leagues_raw,
                games_count,
                latest_date_utc,
            ))
        })?;

        for row in rows {
            let (
                entity_type,
                norm_name,
                display_name,
                external_id,
                acronyms_padded,
                primary_league,
                leagues_raw,
                games_count,
                latest_date_utc,
            ) = row?;

            let score = if norm_name == q_norm {
                1.0
            } else if acronyms_padded.contains(&padded_needle) {
                0.92
            } else if norm_name.starts_with(&q_norm) {
                0.85
            } else if norm_name.contains(&q_norm) {
                0.72
            } else {
                continue;
            };

            hits.push(SearchHitDto {
                entity_type,
                display_name,
                norm_name,
                external_id,
                primary_league,
                leagues: parse_json_strings(&leagues_raw),
                games_count,
                latest_date_utc,
                score,
            });
        }

        hits.sort_by(|a, b| {
            b.score
                .total_cmp(&a.score)
                .then_with(|| b.latest_date_utc.cmp(&a.latest_date_utc))
                .then_with(|| b.games_count.cmp(&a.games_count))
                .then_with(|| a.norm_name.cmp(&b.norm_name))
        });
        hits.truncate(limit);
        Ok(hits)
    })
    .await
}

// ---------------------------------------------------------------------------
// 3. /api/v1/lol/leagues
// ---------------------------------------------------------------------------

pub async fn query_leagues(db: &Db) -> Result<Vec<LeagueSummaryDto>, ApiError> {
    db.read(|conn| {
        let mut years_map: HashMap<String, BTreeSet<i32>> = HashMap::new();
        let mut splits_map: HashMap<String, BTreeSet<String>> = HashMap::new();

        {
            let mut stmt = conn.prepare(
                "SELECT DISTINCT league_norm, season_year, split
                 FROM games",
            )?;
            let rows = stmt.query_map([], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, i32>(1)?,
                    row.get::<_, Option<String>>(2)?,
                ))
            })?;
            for row in rows {
                let (league_norm, year, split) = row?;
                years_map.entry(league_norm.clone()).or_default().insert(year);
                if let Some(sp) = split {
                    let trimmed = sp.trim();
                    if !trimmed.is_empty() {
                        splits_map
                            .entry(league_norm)
                            .or_default()
                            .insert(trimmed.to_string());
                    }
                }
            }
        }

        let mut stmt = conn.prepare(
            "SELECT league_norm,
                    MAX(league) AS display_league,
                    COUNT(*) AS games_count,
                    SUM(CASE WHEN datacompleteness = 'complete' THEN 1 ELSE 0 END) AS complete_games,
                    MAX(date_utc) AS latest_date_utc
             FROM games
             GROUP BY league_norm
             ORDER BY games_count DESC, display_league ASC",
        )?;
        let rows = stmt.query_map([], |row| {
            let league_norm: String = row.get(0)?;
            let league: String = row.get(1)?;
            let games_count: i64 = row.get(2)?;
            let complete_games_count: i64 = row.get(3)?;
            let latest_date_utc: String = row.get(4)?;
            Ok((
                league_norm,
                league,
                games_count,
                complete_games_count,
                latest_date_utc,
            ))
        })?;

        let mut out = Vec::new();
        for row in rows {
            let (league_norm, league, games_count, complete_games_count, latest_date_utc) = row?;
            let complete_ratio = if games_count > 0 {
                ((complete_games_count as f64 / games_count as f64) * 10_000.0).round() / 10_000.0
            } else {
                0.0
            };
            let years = years_map
                .remove(&league_norm)
                .map(|s| s.into_iter().collect())
                .unwrap_or_default();
            let splits = splits_map
                .remove(&league_norm)
                .map(|s| s.into_iter().collect())
                .unwrap_or_default();
            out.push(LeagueSummaryDto {
                league,
                league_norm,
                years,
                splits,
                games_count,
                complete_games_count,
                complete_ratio,
                latest_date_utc,
            });
        }

        Ok(out)
    })
    .await
}

// ---------------------------------------------------------------------------
// 4. /api/v1/lol/patches
// ---------------------------------------------------------------------------

pub async fn query_patches(db: &Db) -> Result<Vec<PatchSummaryDto>, ApiError> {
    db.read(|conn| {
        let mut stmt = conn.prepare(
            "SELECT patch_prefix,
                    MAX(patch_raw) AS patch_raw,
                    COUNT(*) AS games_count,
                    MIN(date_utc) AS first_date,
                    MAX(date_utc) AS last_date
             FROM games
             WHERE patch_prefix != ''
             GROUP BY patch_prefix
             ORDER BY last_date DESC, patch_prefix DESC",
        )?;
        let rows = stmt
            .query_map([], |row| {
                Ok(PatchSummaryDto {
                    patch_prefix: row.get(0)?,
                    patch_raw: row.get(1)?,
                    games_count: row.get(2)?,
                    first_date: row.get(3)?,
                    last_date: row.get(4)?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(rows)
    })
    .await
}

// ---------------------------------------------------------------------------
// 5 & 6. /api/v1/lol/games & /api/v1/lol/games/{game_id}
// ---------------------------------------------------------------------------

pub async fn query_games(
    db: &Db,
    query: &GamesFilterQuery,
) -> Result<(Vec<GameDetailDto>, PaginationMeta), ApiError> {
    let include_players = query.include_players.unwrap_or(false);
    let max_cap = if include_players { 200 } else { 1000 };
    let limit = validate_limit(query.limit, 50, max_cap)?;
    let offset = query.offset.unwrap_or(0);
    let complete_only = query.complete_only.unwrap_or(false);

    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &query.leagues);
    let team_norms = collect_entity_norms(query.team.as_deref(), &query.aliases);
    let patch_filter = normalize_patch_filter(query.patch.as_deref());
    let split = query
        .split
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let year = query.year;
    let source_year = query.source_year;
    let playoffs = query.playoffs;

    db.read(move |conn| {
        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        push_in_clause(&mut clauses, &mut params, "g.league_norm", &league_norms);
        if let Some(y) = year {
            clauses.push("g.season_year = ?".to_string());
            params.push(SqlValue::Integer(y as i64));
        }
        if let Some(sy) = source_year {
            clauses.push("g.source_year = ?".to_string());
            params.push(SqlValue::Integer(sy as i64));
        }
        if let Some(sp) = split {
            clauses.push("LOWER(COALESCE(g.split, '')) = LOWER(?)".to_string());
            params.push(SqlValue::Text(sp));
        }
        if let Some(po) = playoffs {
            clauses.push("g.playoffs = ?".to_string());
            params.push(SqlValue::Integer(if po { 1 } else { 0 }));
        }
        if let Some((is_canon, val)) = patch_filter {
            if is_canon {
                clauses.push("g.patch_prefix = ?".to_string());
            } else {
                clauses.push("g.patch_raw = ?".to_string());
            }
            params.push(SqlValue::Text(val));
        }
        if !team_norms.is_empty() {
            let ph = sql_placeholders(team_norms.len());
            clauses.push(format!("(g.blue_team_norm IN ({ph}) OR g.red_team_norm IN ({ph}))"));
            for t in &team_norms {
                params.push(SqlValue::Text(t.clone()));
            }
            for t in &team_norms {
                params.push(SqlValue::Text(t.clone()));
            }
        }
        if let Some(fb) = from_bound {
            clauses.push("g.date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb));
        }
        if let Some(te) = to_exclusive {
            clauses.push("g.date_utc < ?".to_string());
            params.push(SqlValue::Text(te));
        }
        if complete_only {
            clauses.push("g.datacompleteness = 'complete'".to_string());
        }

        let where_sql = if clauses.is_empty() {
            String::new()
        } else {
            format!("WHERE {}", clauses.join(" AND "))
        };

        let count_sql = format!("SELECT COUNT(*) FROM games g {where_sql}");
        let total: i64 =
            conn.query_row(&count_sql, params_from_iter(params.iter()), |r| r.get(0))?;

        let mut list_params = params;
        list_params.push(SqlValue::Integer(limit as i64));
        list_params.push(SqlValue::Integer(offset as i64));

        let data_sql = format!(
            "SELECT {GAME_SELECT_COLUMNS}
             FROM games g
             {where_sql}
             ORDER BY g.date_utc DESC, g.game_id DESC
             LIMIT ? OFFSET ?"
        );
        let mut stmt = conn.prepare(&data_sql)?;
        let mut games = stmt
            .query_map(params_from_iter(list_params.iter()), map_game_detail_row)?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        if include_players && !games.is_empty() {
            let ids: Vec<String> = games.iter().map(|g| g.game_id.clone()).collect();
            let mut by_game = fetch_players_for_games(conn, &ids)?;
            for g in &mut games {
                if let Some(ps) = by_game.remove(&g.game_id) {
                    g.players = ps;
                }
            }
        }

        let page = PaginationMeta::offset_page(limit, offset, games.len(), total.max(0) as usize);
        Ok((games, page))
    })
    .await
}

pub async fn query_game_by_id(db: &Db, game_id: &str) -> Result<GameDetailDto, ApiError> {
    let gid = game_id.trim().to_string();
    if gid.is_empty() {
        return Err(ApiError::bad_request(
            "INVALID_GAME_ID",
            "Path parameter 'game_id' cannot be empty.",
        ));
    }

    db.read(move |conn| {
        let sql = format!(
            "SELECT {GAME_SELECT_COLUMNS}
             FROM games g
             WHERE g.game_id = ?1"
        );
        let game = conn
            .query_row(&sql, rusqlite::params![gid], map_game_detail_row)
            .optional()?;
        let mut game = match game {
            Some(g) => g,
            None => {
                return Err(ApiError::not_found(
                    "GAME_NOT_FOUND",
                    format!("Game '{gid}' not found."),
                ));
            }
        };

        let mut by_game = fetch_players_for_games(conn, std::slice::from_ref(&game.game_id))?;
        if let Some(ps) = by_game.remove(&game.game_id) {
            game.players = ps;
        }
        Ok(game)
    })
    .await
}

// ---------------------------------------------------------------------------
// 7. /api/v1/lol/teams
// ---------------------------------------------------------------------------

pub async fn query_teams_directory(
    db: &Db,
    query: &TeamsListQuery,
) -> Result<(Vec<TeamDirectoryEntryDto>, PaginationMeta), ApiError> {
    let limit = validate_limit(query.limit, 500, 5000)?;
    let offset = query.offset.unwrap_or(0);
    let league_filter = query
        .league
        .as_deref()
        .map(normalize_name)
        .filter(|s| !s.is_empty());
    let q_filter = query
        .q
        .as_deref()
        .map(normalize_name)
        .filter(|s| !s.is_empty());

    db.read(move |conn| {
        let mut stmt = conn.prepare(
            "SELECT norm_name, display_name, external_id, acronyms_padded,
                    primary_league, leagues_json, games_count, latest_date_utc
             FROM entity_directory
             WHERE entity_type = 'team'
             ORDER BY games_count DESC, norm_name ASC",
        )?;

        let padded_q = q_filter.as_ref().map(|q| format!(" {q} "));
        let rows = stmt.query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, Option<String>>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, Option<String>>(4)?,
                row.get::<_, String>(5)?,
                row.get::<_, i64>(6)?,
                row.get::<_, Option<String>>(7)?,
            ))
        })?;

        let mut filtered: Vec<TeamDirectoryEntryDto> = Vec::new();
        for row in rows {
            let (
                norm_name,
                display_name,
                external_id,
                acronyms_padded,
                primary_league,
                leagues_raw,
                games_count,
                latest_date_utc,
            ) = row?;

            let leagues = parse_json_strings(&leagues_raw);

            if let Some(ref target_league) = league_filter {
                let primary_match = primary_league
                    .as_deref()
                    .map(normalize_name)
                    .as_deref()
                    == Some(target_league.as_str());
                let any_match =
                    primary_match || leagues.iter().any(|l| normalize_name(l) == *target_league);
                if !any_match {
                    continue;
                }
            }

            if let Some(ref q) = q_filter {
                let matches_q = norm_name == *q
                    || padded_q
                        .as_deref()
                        .map(|needle| acronyms_padded.contains(needle))
                        .unwrap_or(false)
                    || norm_name.contains(q.as_str());
                if !matches_q {
                    continue;
                }
            }

            let acronyms: Vec<String> = acronyms_padded
                .split_whitespace()
                .map(str::to_string)
                .collect();

            filtered.push(TeamDirectoryEntryDto {
                team_name: display_name.clone(),
                display_name,
                norm_name,
                external_id,
                acronyms,
                primary_league,
                leagues,
                games_count,
                latest_date_utc,
            });
        }

        let total = filtered.len();
        let page_items: Vec<TeamDirectoryEntryDto> =
            filtered.into_iter().skip(offset).take(limit).collect();
        let page = PaginationMeta::offset_page(limit, offset, page_items.len(), total);
        Ok((page_items, page))
    })
    .await
}

// ---------------------------------------------------------------------------
// 8. /api/v1/lol/teams/{team}/games
// ---------------------------------------------------------------------------

pub async fn query_team_games(
    db: &Db,
    team: &str,
    query: &TeamGamesQuery,
) -> Result<(Vec<GameDetailDto>, PaginationMeta), ApiError> {
    let include_players = query.include_players.unwrap_or(false);
    let max_cap = if include_players { 200 } else { 1000 };
    let limit = validate_limit(query.limit, 50, max_cap)?;
    let offset = query.offset.unwrap_or(0);
    let complete_only = query.complete_only.unwrap_or(false);

    let team_norms = collect_entity_norms(Some(team), &query.aliases);
    if team_norms.is_empty() {
        return Err(ApiError::bad_request(
            "INVALID_TEAM",
            "Team identifier normalized to empty string.",
        ));
    }

    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &query.leagues);
    let patch_filter = normalize_patch_filter(query.patch.as_deref());
    let split = query
        .split
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let year = query.year;
    let source_year = query.source_year;
    let playoffs = query.playoffs;

    db.read(move |conn| {
        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        push_in_clause(&mut clauses, &mut params, "tgs.team_norm", &team_norms);
        push_in_clause(&mut clauses, &mut params, "tgs.league_norm", &league_norms);
        if let Some(y) = year {
            clauses.push("tgs.season_year = ?".to_string());
            params.push(SqlValue::Integer(y as i64));
        }
        if let Some(sy) = source_year {
            clauses.push("tgs.source_year = ?".to_string());
            params.push(SqlValue::Integer(sy as i64));
        }
        if let Some(sp) = split {
            clauses.push("LOWER(COALESCE(tgs.split, '')) = LOWER(?)".to_string());
            params.push(SqlValue::Text(sp));
        }
        if let Some(po) = playoffs {
            clauses.push("tgs.playoffs = ?".to_string());
            params.push(SqlValue::Integer(if po { 1 } else { 0 }));
        }
        if let Some((is_canon, val)) = patch_filter {
            if is_canon {
                clauses.push("tgs.patch_prefix = ?".to_string());
            } else {
                clauses.push("g.patch_raw = ?".to_string());
            }
            params.push(SqlValue::Text(val));
        }
        if let Some(fb) = from_bound {
            clauses.push("tgs.date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb));
        }
        if let Some(te) = to_exclusive {
            clauses.push("tgs.date_utc < ?".to_string());
            params.push(SqlValue::Text(te));
        }
        if complete_only {
            clauses.push("tgs.datacompleteness = 'complete'".to_string());
        }

        let where_sql = format!("WHERE {}", clauses.join(" AND "));
        let count_sql = format!(
            "SELECT COUNT(DISTINCT tgs.game_id)
             FROM team_game_stats tgs
             JOIN games g ON g.game_id = tgs.game_id
             {where_sql}"
        );
        let total: i64 =
            conn.query_row(&count_sql, params_from_iter(params.iter()), |r| r.get(0))?;

        let mut list_params = params;
        list_params.push(SqlValue::Integer(limit as i64));
        list_params.push(SqlValue::Integer(offset as i64));

        let data_sql = if team_norms.len() == 1 {
            format!(
                "SELECT {GAME_SELECT_COLUMNS}
                 FROM team_game_stats tgs
                 JOIN games g ON g.game_id = tgs.game_id
                 {where_sql}
                 ORDER BY tgs.date_utc DESC, tgs.game_id DESC
                 LIMIT ? OFFSET ?"
            )
        } else {
            format!(
                "SELECT {GAME_SELECT_COLUMNS}
                 FROM games g
                 WHERE g.game_id IN (
                     SELECT DISTINCT tgs.game_id
                     FROM team_game_stats tgs
                     JOIN games g2 ON g2.game_id = tgs.game_id
                     {where_sql_alias}
                 )
                 ORDER BY g.date_utc DESC, g.game_id DESC
                 LIMIT ? OFFSET ?",
                where_sql_alias = where_sql.replace("g.patch_raw", "g2.patch_raw")
            )
        };

        let mut stmt = conn.prepare(&data_sql)?;
        let mut games = stmt
            .query_map(params_from_iter(list_params.iter()), map_game_detail_row)?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        if include_players && !games.is_empty() {
            let ids: Vec<String> = games.iter().map(|g| g.game_id.clone()).collect();
            let mut by_game = fetch_players_for_games(conn, &ids)?;
            for g in &mut games {
                if let Some(ps) = by_game.remove(&g.game_id) {
                    g.players = ps;
                }
            }
        }

        let page = PaginationMeta::offset_page(limit, offset, games.len(), total.max(0) as usize);
        Ok((games, page))
    })
    .await
}

// ---------------------------------------------------------------------------
// 9. /api/v1/lol/teams/{team}/summary
// ---------------------------------------------------------------------------

pub async fn query_team_summary(
    db: &Db,
    team: &str,
    query: &TeamSummaryQuery,
) -> Result<Option<TeamSummaryDto>, ApiError> {
    let team_raw = team.trim().to_string();
    let team_norms = collect_entity_norms(Some(&team_raw), &query.aliases);
    if team_norms.is_empty() {
        return Err(ApiError::unknown_entity("team", &team_raw));
    }

    if query.last == Some(0) {
        return Err(ApiError::bad_request(
            "INVALID_LIMIT",
            "Parameter 'last' must be >= 1.",
        ));
    }
    let last_limit = query.last.map(|v| v.min(500));
    let complete_only = query.complete_only.unwrap_or(false);
    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &query.leagues);
    let patch_filter = normalize_patch_filter(query.patch.as_deref());
    let split = query
        .split
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let year = query.year;
    let source_year = query.source_year;
    let playoffs = query.playoffs;

    db.read(move |conn| {
        let dir_sql = format!(
            "SELECT display_name, norm_name
             FROM entity_directory
             WHERE entity_type = 'team' AND norm_name IN ({})
             ORDER BY games_count DESC, latest_date_utc DESC",
            sql_placeholders(team_norms.len())
        );
        let dir_params: Vec<SqlValue> = team_norms.iter().cloned().map(SqlValue::Text).collect();
        let mut dir_stmt = conn.prepare(&dir_sql)?;
        let matched: Vec<(String, String)> = dir_stmt
            .query_map(params_from_iter(dir_params.iter()), |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        if matched.is_empty() {
            return Err(ApiError::unknown_entity("team", &team_raw));
        }

        let canonical_name = matched[0].0.clone();
        let matched_norms: Vec<String> = matched.into_iter().map(|(_, n)| n).collect();

        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        push_in_clause(&mut clauses, &mut params, "team_norm", &matched_norms);
        push_in_clause(&mut clauses, &mut params, "league_norm", &league_norms);
        if let Some(y) = year {
            clauses.push("season_year = ?".to_string());
            params.push(SqlValue::Integer(y as i64));
        }
        if let Some(sy) = source_year {
            clauses.push("source_year = ?".to_string());
            params.push(SqlValue::Integer(sy as i64));
        }
        if let Some(sp) = split {
            clauses.push("LOWER(COALESCE(split, '')) = LOWER(?)".to_string());
            params.push(SqlValue::Text(sp));
        }
        if let Some(po) = playoffs {
            clauses.push("playoffs = ?".to_string());
            params.push(SqlValue::Integer(if po { 1 } else { 0 }));
        }
        if let Some((_is_canon, val)) = patch_filter {
            clauses.push("patch_prefix = ?".to_string());
            params.push(SqlValue::Text(val));
        }
        if let Some(fb) = from_bound {
            clauses.push("date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb));
        }
        if let Some(te) = to_exclusive {
            clauses.push("date_utc < ?".to_string());
            params.push(SqlValue::Text(te));
        }
        if complete_only {
            clauses.push("datacompleteness = 'complete'".to_string());
        }

        let where_sql = format!("WHERE {}", clauses.join(" AND "));
        let source_table = if let Some(last_n) = last_limit {
            params.push(SqlValue::Integer(last_n as i64));
            format!(
                "(SELECT * FROM team_game_stats {where_sql} ORDER BY date_utc DESC, game_id DESC LIMIT ?)"
            )
        } else {
            format!("(SELECT * FROM team_game_stats {where_sql})")
        };

        let rating = fetch_team_rating_for_norms(conn, &matched_norms)?;

        let agg_sql = format!(
            "SELECT
                COUNT(*) AS games_played,
                COALESCE(SUM(s.won), 0) AS wins,
                SUM(CASE WHEN s.side = 'blue' THEN 1 ELSE 0 END) AS blue_games,
                COALESCE(SUM(CASE WHEN s.side = 'blue' THEN s.won ELSE 0 END), 0) AS blue_wins,
                SUM(CASE WHEN s.side = 'red' THEN 1 ELSE 0 END) AS red_games,
                COALESCE(SUM(CASE WHEN s.side = 'red' THEN s.won ELSE 0 END), 0) AS red_wins,
                SUM(CASE WHEN s.datacompleteness = 'complete' THEN 1 ELSE 0 END) AS complete_games,
                COALESCE(SUM(s.has_early_stats), 0) AS early_stats_sample_games,
                COALESCE(AVG(CAST(s.duration_sec AS REAL)), 0.0) AS avg_duration_sec,
                AVG(CAST(s.kills AS REAL)),
                AVG(CAST(s.deaths AS REAL)),
                AVG(CAST(s.total_gold AS REAL)),
                AVG(CAST(s.first_blood AS REAL)),
                AVG(CAST(s.first_tower AS REAL)),
                AVG(CAST(s.first_midtower AS REAL)),
                AVG(CAST(s.first_to_three_towers AS REAL)),
                AVG(CAST(s.first_dragon AS REAL)),
                AVG(CAST(s.first_herald AS REAL)),
                AVG(CAST(s.first_baron AS REAL)),
                AVG(CAST(s.dragons AS REAL)),
                AVG(CAST(s.elemental_drakes AS REAL)),
                AVG(CAST(s.elders AS REAL)),
                AVG(CAST(s.heralds AS REAL)),
                AVG(CAST(s.void_grubs AS REAL)),
                AVG(CAST(s.atakhans AS REAL)),
                AVG(CAST(s.barons AS REAL)),
                AVG(CAST(s.towers AS REAL)),
                AVG(CAST(s.turret_plates AS REAL)),
                AVG(CAST(s.inhibitors AS REAL)),
                AVG(CAST(CASE WHEN s.side = 'blue' THEN g.red_inhibitors ELSE g.blue_inhibitors END AS REAL)),
                AVG(CAST(s.kills_at_10 AS REAL)),
                AVG(CAST(s.deaths_at_10 AS REAL)),
                AVG(CAST(s.gold_at_10 AS REAL)),
                AVG(CAST(s.gold_diff_at_10 AS REAL)),
                AVG(CAST(s.kills_at_15 AS REAL)),
                AVG(CAST(s.deaths_at_15 AS REAL)),
                AVG(CAST(s.gold_at_15 AS REAL)),
                AVG(CAST(s.gold_diff_at_15 AS REAL)),
                AVG(CAST(s.xp_diff_at_15 AS REAL)),
                AVG(CAST(s.cs_diff_at_15 AS REAL)),
                COALESCE(SUM(CASE WHEN s.gold_diff_at_15 > 0 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN s.gold_diff_at_15 > 0 AND s.won = 1 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN s.gold_diff_at_15 < 0 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN s.gold_diff_at_15 < 0 AND s.won = 1 THEN 1 ELSE 0 END), 0)
             FROM {source_table} s
             LEFT JOIN games g ON g.game_id = s.game_id"
        );

        let summary = conn.query_row(&agg_sql, params_from_iter(params.iter()), |row| {
            let mut i = 0usize;
            let mut next = || {
                let c = i;
                i += 1;
                c
            };

            let games_played: i64 = row.get(next())?;
            if games_played == 0 {
                return Ok(None);
            }
            let wins: i64 = row.get(next())?;
            let blue_games: i64 = row.get::<_, Option<i64>>(next())?.unwrap_or(0);
            let blue_wins: i64 = row.get(next())?;
            let red_games: i64 = row.get::<_, Option<i64>>(next())?.unwrap_or(0);
            let red_wins: i64 = row.get(next())?;
            let complete_games: i64 = row.get::<_, Option<i64>>(next())?.unwrap_or(0);
            let early_stats_sample_games: i64 = row.get(next())?;
            let avg_duration_sec: f64 = row.get(next())?;
            let avg_kills: Option<f64> = row.get(next())?;
            let avg_deaths: Option<f64> = row.get(next())?;
            let avg_total_gold: Option<f64> = row.get(next())?;
            let first_blood_rate: Option<f64> = row.get(next())?;
            let first_tower_rate: Option<f64> = row.get(next())?;
            let first_midtower_rate: Option<f64> = row.get(next())?;
            let first_to_three_towers_rate: Option<f64> = row.get(next())?;
            let first_dragon_rate: Option<f64> = row.get(next())?;
            let first_herald_rate: Option<f64> = row.get(next())?;
            let first_baron_rate: Option<f64> = row.get(next())?;
            let avg_dragons: Option<f64> = row.get(next())?;
            let avg_elemental_drakes: Option<f64> = row.get(next())?;
            let avg_elders: Option<f64> = row.get(next())?;
            let avg_heralds: Option<f64> = row.get(next())?;
            let avg_void_grubs: Option<f64> = row.get(next())?;
            let avg_atakhans: Option<f64> = row.get(next())?;
            let avg_barons: Option<f64> = row.get(next())?;
            let avg_towers: Option<f64> = row.get(next())?;
            let avg_turret_plates: Option<f64> = row.get(next())?;
            let avg_inhibitors: Option<f64> = row.get(next())?;
            let avg_inhibitors_against: Option<f64> = row.get(next())?;
            let avg_kills_at_10: Option<f64> = row.get(next())?;
            let avg_deaths_at_10: Option<f64> = row.get(next())?;
            let avg_gold_at_10: Option<f64> = row.get(next())?;
            let avg_gold_diff_at_10: Option<f64> = row.get(next())?;
            let avg_kills_at_15: Option<f64> = row.get(next())?;
            let avg_deaths_at_15: Option<f64> = row.get(next())?;
            let avg_gold_at_15: Option<f64> = row.get(next())?;
            let avg_gold_diff_at_15: Option<f64> = row.get(next())?;
            let avg_xp_diff_at_15: Option<f64> = row.get(next())?;
            let avg_cs_diff_at_15: Option<f64> = row.get(next())?;
            let ahead_15_games: i64 = row.get(next())?;
            let ahead_15_wins: i64 = row.get(next())?;
            let behind_15_games: i64 = row.get(next())?;
            let behind_15_wins: i64 = row.get(next())?;

            let win_rate_ahead_15 = if ahead_15_games > 0 {
                Some(ahead_15_wins as f64 / ahead_15_games as f64)
            } else {
                None
            };
            let comeback_rate_behind_15 = if behind_15_games > 0 {
                Some(behind_15_wins as f64 / behind_15_games as f64)
            } else {
                None
            };

            Ok(Some(TeamSummaryDto {
                team_name: canonical_name.clone(),
                matched_norms: matched_norms.clone(),
                games_played,
                wins,
                losses: games_played - wins,
                win_rate: wins as f64 / games_played as f64,
                blue_games,
                blue_wins,
                blue_win_rate: if blue_games > 0 {
                    Some(blue_wins as f64 / blue_games as f64)
                } else {
                    None
                },
                red_games,
                red_wins,
                red_win_rate: if red_games > 0 {
                    Some(red_wins as f64 / red_games as f64)
                } else {
                    None
                },
                complete_games,
                early_stats_sample_games,
                avg_duration_sec,
                avg_duration_min: avg_duration_sec / 60.0,
                avg_kills,
                avg_deaths,
                avg_total_gold,
                first_blood_rate,
                first_tower_rate,
                first_midtower_rate,
                first_to_three_towers_rate,
                first_dragon_rate,
                first_herald_rate,
                first_baron_rate,
                avg_dragons,
                avg_elemental_drakes,
                avg_elders,
                avg_heralds,
                avg_void_grubs,
                avg_atakhans,
                avg_barons,
                avg_towers,
                avg_turret_plates,
                avg_inhibitors,
                avg_inhibitors_for: avg_inhibitors,
                avg_inhibitors_against,
                avg_kills_at_10,
                avg_deaths_at_10,
                avg_gold_at_10,
                avg_gold_diff_at_10,
                avg_kills_at_15,
                avg_deaths_at_15,
                avg_gold_at_15,
                avg_gold_diff_at_15,
                avg_xp_diff_at_15,
                avg_cs_diff_at_15,
                global_elo: rating.as_ref().map(|r| r.global_elo),
                global_rd: rating.as_ref().map(|r| r.global_rd),
                games_rated: rating.as_ref().map(|r| r.games_rated),
                win_rate_ahead_15,
                comeback_rate_behind_15,
                ahead_15_games,
                behind_15_games,
                avg_gd15: avg_gold_diff_at_15,
                avg_gd10: avg_gold_diff_at_10,
                avg_xpd15: avg_xp_diff_at_15,
                avg_csd15: avg_cs_diff_at_15,
            }))
        })?;

        Ok(summary)
    })
    .await
}

// ---------------------------------------------------------------------------
// 10. /api/v1/lol/teams/{team}/h2h/{opponent}
// ---------------------------------------------------------------------------

pub async fn query_team_h2h(
    db: &Db,
    team: &str,
    opponent: &str,
    query: &TeamH2hQuery,
) -> Result<TeamH2hDto, ApiError> {
    let team_raw = team.trim().to_string();
    let opp_raw = opponent.trim().to_string();
    let team_norms = collect_entity_norms(Some(&team_raw), &query.team_aliases);
    let opp_norms = collect_entity_norms(Some(&opp_raw), &query.opponent_aliases);
    if team_norms.is_empty() || opp_norms.is_empty() {
        return Err(ApiError::bad_request(
            "INVALID_TEAM",
            "Both team and opponent must be non-empty.",
        ));
    }

    let limit = validate_limit(query.limit, 30, 200)?;
    let complete_only = query.complete_only.unwrap_or(false);
    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &[]);
    let patch_filter = normalize_patch_filter(query.patch.as_deref());
    let year = query.year;

    db.read(move |conn| {
        let lookup_display = |norms: &[String], fallback: &str| -> Result<String, ApiError> {
            let sql = format!(
                "SELECT display_name FROM entity_directory
                 WHERE entity_type = 'team' AND norm_name IN ({})
                 ORDER BY games_count DESC LIMIT 1",
                sql_placeholders(norms.len())
            );
            let p: Vec<SqlValue> = norms.iter().cloned().map(SqlValue::Text).collect();
            let found: Option<String> = conn
                .query_row(&sql, params_from_iter(p.iter()), |r| r.get(0))
                .optional()?;
            Ok(found.unwrap_or_else(|| fallback.to_string()))
        };

        let team_display = lookup_display(&team_norms, &team_raw)?;
        let opp_display = lookup_display(&opp_norms, &opp_raw)?;

        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        push_in_clause(&mut clauses, &mut params, "team_norm", &team_norms);
        push_in_clause(&mut clauses, &mut params, "opponent_norm", &opp_norms);
        push_in_clause(&mut clauses, &mut params, "league_norm", &league_norms);
        if let Some(y) = year {
            clauses.push("season_year = ?".to_string());
            params.push(SqlValue::Integer(y as i64));
        }
        if let Some((_is_canon, val)) = patch_filter {
            clauses.push("patch_prefix = ?".to_string());
            params.push(SqlValue::Text(val));
        }
        if let Some(fb) = from_bound {
            clauses.push("date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb));
        }
        if let Some(te) = to_exclusive {
            clauses.push("date_utc < ?".to_string());
            params.push(SqlValue::Text(te));
        }
        if complete_only {
            clauses.push("datacompleteness = 'complete'".to_string());
        }

        params.push(SqlValue::Integer(limit as i64));
        let sql = format!(
            "SELECT game_id, date_utc, league, split, playoffs, patch_prefix, duration_sec,
                    team_name, opponent_name, side, won, kills, deaths, gold_diff_at_15
             FROM team_game_stats
             WHERE {}
             ORDER BY date_utc DESC, game_id DESC
             LIMIT ?",
            clauses.join(" AND ")
        );

        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(params.iter()), |row| {
            let duration_sec: i64 = row.get(6)?;
            Ok(H2hGameEntryDto {
                game_id: row.get(0)?,
                date_utc: row.get(1)?,
                league: row.get(2)?,
                split: row.get(3)?,
                playoffs: row.get::<_, i64>(4)? != 0,
                patch_prefix: row.get(5)?,
                duration_min: duration_sec as f64 / 60.0,
                team_name: row.get(7)?,
                opponent_name: row.get(8)?,
                side: row.get(9)?,
                won: row.get::<_, i64>(10)? != 0,
                kills: row.get(11)?,
                deaths: row.get(12)?,
                gold_diff_at_15: row.get(13)?,
            })
        })?;

        let mut seen = HashSet::new();
        let mut games = Vec::new();
        for row in rows {
            let g = row?;
            if seen.insert(g.game_id.clone()) {
                games.push(g);
            }
        }

        let total_games = games.len();
        let team_wins = games.iter().filter(|g| g.won).count();
        let opponent_wins = total_games.saturating_sub(team_wins);
        let team_win_rate = if total_games > 0 {
            Some(team_wins as f64 / total_games as f64)
        } else {
            None
        };

        Ok(TeamH2hDto {
            team: team_display,
            opponent: opp_display,
            total_games,
            team_wins,
            opponent_wins,
            team_win_rate,
            games,
        })
    })
    .await
}

// ---------------------------------------------------------------------------
// 11. /api/v1/lol/players/{player}/form
// ---------------------------------------------------------------------------

struct PlayerFormRow {
    team_name: String,
    position: String,
    won: bool,
    kills: Option<f64>,
    deaths: Option<f64>,
    assists: Option<f64>,
    cspm: Option<f64>,
    dpm: Option<f64>,
    damage_share: Option<f64>,
    vision_score: Option<f64>,
    kills_at_10: Option<f64>,
    deaths_at_10: Option<f64>,
    gold_at_10: Option<f64>,
    kills_at_15: Option<f64>,
    deaths_at_15: Option<f64>,
    gold_diff_at_15: Option<f64>,
    xp_diff_at_15: Option<f64>,
    cs_diff_at_15: Option<f64>,
}

fn compute_metric_stats<I>(iter: I) -> MetricStatsDto
where
    I: Iterator<Item = Option<f64>>,
{
    let values: Vec<f64> = iter.flatten().collect();
    let n = values.len();
    if n == 0 {
        return MetricStatsDto {
            avg: None,
            std: None,
            sample_size: 0,
        };
    }
    let mean = values.iter().sum::<f64>() / n as f64;
    let var = values.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n as f64;
    MetricStatsDto {
        avg: Some(mean),
        std: Some(var.sqrt()),
        sample_size: n,
    }
}

fn compute_form_window(window: usize, rows: &[PlayerFormRow]) -> PlayerFormWindowDto {
    let slice = &rows[..rows.len().min(window)];
    let sample_games = slice.len();
    let wins = slice.iter().filter(|r| r.won).count();
    let win_rate = if sample_games > 0 {
        Some(wins as f64 / sample_games as f64)
    } else {
        None
    };

    let early_stats_sample_games = slice
        .iter()
        .filter(|r| {
            r.kills_at_10.is_some()
                || r.gold_at_10.is_some()
                || r.gold_diff_at_15.is_some()
                || r.xp_diff_at_15.is_some()
        })
        .count();

    let (mut sum_k, mut sum_d, mut sum_a, mut kda_rows) = (0.0f64, 0.0f64, 0.0f64, 0usize);
    for r in slice {
        if let (Some(k), Some(d), Some(a)) = (r.kills, r.deaths, r.assists) {
            sum_k += k;
            sum_d += d;
            sum_a += a;
            kda_rows += 1;
        }
    }
    let aggregate_kda = if kda_rows > 0 {
        Some((sum_k + sum_a) / sum_d.max(1.0))
    } else {
        None
    };

    let per_game_kda = |r: &PlayerFormRow| -> Option<f64> {
        match (r.kills, r.deaths, r.assists) {
            (Some(k), Some(d), Some(a)) => Some((k + a) / d.max(1.0)),
            _ => None,
        }
    };

    PlayerFormWindowDto {
        window,
        sample_games,
        early_stats_sample_games,
        win_rate,
        aggregate_kda,
        kills: compute_metric_stats(slice.iter().map(|r| r.kills)),
        deaths: compute_metric_stats(slice.iter().map(|r| r.deaths)),
        assists: compute_metric_stats(slice.iter().map(|r| r.assists)),
        kda: compute_metric_stats(slice.iter().map(per_game_kda)),
        cspm: compute_metric_stats(slice.iter().map(|r| r.cspm)),
        dpm: compute_metric_stats(slice.iter().map(|r| r.dpm)),
        damage_share: compute_metric_stats(slice.iter().map(|r| r.damage_share)),
        vision_score: compute_metric_stats(slice.iter().map(|r| r.vision_score)),
        kills_at_10: compute_metric_stats(slice.iter().map(|r| r.kills_at_10)),
        deaths_at_10: compute_metric_stats(slice.iter().map(|r| r.deaths_at_10)),
        gold_at_10: compute_metric_stats(slice.iter().map(|r| r.gold_at_10)),
        kills_at_15: compute_metric_stats(slice.iter().map(|r| r.kills_at_15)),
        deaths_at_15: compute_metric_stats(slice.iter().map(|r| r.deaths_at_15)),
        gold_diff_at_15: compute_metric_stats(slice.iter().map(|r| r.gold_diff_at_15)),
        xp_diff_at_15: compute_metric_stats(slice.iter().map(|r| r.xp_diff_at_15)),
        cs_diff_at_15: compute_metric_stats(slice.iter().map(|r| r.cs_diff_at_15)),
    }
}

pub async fn query_player_form(
    db: &Db,
    player: &str,
    query: &PlayerFormQuery,
) -> Result<PlayerFormDto, ApiError> {
    let player_raw = player.trim().to_string();
    let player_norms = collect_entity_norms(Some(&player_raw), &query.aliases);
    if player_norms.is_empty() {
        return Err(ApiError::unknown_entity("player", &player_raw));
    }

    let mut windows: Vec<usize> = if query.windows.is_empty() {
        vec![10, 20, 50]
    } else {
        let mut out = Vec::with_capacity(query.windows.len());
        for &w in &query.windows {
            if w == 0 {
                return Err(ApiError::bad_request(
                    "INVALID_WINDOW",
                    "Window size in 'windows' must be >= 1.",
                ));
            }
            out.push(w.min(50));
        }
        out.sort_unstable();
        out.dedup();
        out
    };
    if windows.is_empty() {
        windows = vec![10, 20, 50];
    }
    let max_window = *windows.last().unwrap_or(&50);

    let complete_only = query.complete_only.unwrap_or(false);
    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &[]);
    let patch_filter = normalize_patch_filter(query.patch.as_deref());
    let position_filter = query
        .position
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(sanitize_raybet_role);

    db.read(move |conn| {
        let dir_sql = format!(
            "SELECT display_name, norm_name
             FROM entity_directory
             WHERE entity_type = 'player' AND norm_name IN ({})
             ORDER BY games_count DESC, latest_date_utc DESC",
            sql_placeholders(player_norms.len())
        );
        let dir_params: Vec<SqlValue> = player_norms.iter().cloned().map(SqlValue::Text).collect();
        let mut dir_stmt = conn.prepare(&dir_sql)?;
        let matched: Vec<(String, String)> = dir_stmt
            .query_map(params_from_iter(dir_params.iter()), |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if matched.is_empty() {
            return Err(ApiError::unknown_entity("player", &player_raw));
        }

        let canonical_name = matched[0].0.clone();
        let matched_norms: Vec<String> = matched.into_iter().map(|(_, n)| n).collect();

        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        push_in_clause(&mut clauses, &mut params, "player_norm", &matched_norms);
        push_in_clause(&mut clauses, &mut params, "league_norm", &league_norms);
        if let Some((_is_canon, val)) = patch_filter {
            clauses.push("patch_prefix = ?".to_string());
            params.push(SqlValue::Text(val));
        }
        if let Some(pos) = position_filter {
            clauses.push("position = ?".to_string());
            params.push(SqlValue::Text(pos));
        }
        if let Some(fb) = from_bound {
            clauses.push("date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb));
        }
        if let Some(te) = to_exclusive {
            clauses.push("date_utc < ?".to_string());
            params.push(SqlValue::Text(te));
        }
        if complete_only {
            clauses.push("datacompleteness = 'complete'".to_string());
        }

        params.push(SqlValue::Integer(max_window as i64));

        let sql = format!(
            "SELECT team_name, position, won, kills, deaths, assists,
                    cspm, dpm, damage_share, vision_score,
                    kills_at_10, deaths_at_10, gold_at_10,
                    kills_at_15, deaths_at_15, gold_diff_at_15, xp_diff_at_15, cs_diff_at_15
             FROM player_game_stats
             WHERE {}
             ORDER BY date_utc DESC, game_id DESC
             LIMIT ?",
            clauses.join(" AND ")
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows: Vec<PlayerFormRow> = stmt
            .query_map(params_from_iter(params.iter()), |row| {
                let to_opt_f64 = |idx: usize| -> rusqlite::Result<Option<f64>> {
                    Ok(row.get::<_, Option<i64>>(idx)?.map(|v| v as f64))
                };
                Ok(PlayerFormRow {
                    team_name: row.get(0)?,
                    position: row.get(1)?,
                    won: row.get::<_, i64>(2)? != 0,
                    kills: to_opt_f64(3)?,
                    deaths: to_opt_f64(4)?,
                    assists: to_opt_f64(5)?,
                    cspm: row.get(6)?,
                    dpm: row.get(7)?,
                    damage_share: row.get(8)?,
                    vision_score: to_opt_f64(9)?,
                    kills_at_10: to_opt_f64(10)?,
                    deaths_at_10: to_opt_f64(11)?,
                    gold_at_10: to_opt_f64(12)?,
                    kills_at_15: to_opt_f64(13)?,
                    deaths_at_15: to_opt_f64(14)?,
                    gold_diff_at_15: to_opt_f64(15)?,
                    xp_diff_at_15: to_opt_f64(16)?,
                    cs_diff_at_15: to_opt_f64(17)?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        let primary_team = rows.first().map(|r| r.team_name.clone());
        let primary_role = rows.first().map(|r| r.position.clone());
        let window_stats: Vec<PlayerFormWindowDto> = windows
            .iter()
            .map(|&w| compute_form_window(w, &rows))
            .collect();

        Ok(PlayerFormDto {
            player_name: canonical_name,
            primary_role,
            primary_team,
            max_window_fetched: max_window,
            total_fetched_games: rows.len(),
            windows: window_stats,
        })
    })
    .await
}

// ---------------------------------------------------------------------------
// 12. /api/v1/lol/players/{player}/champion-pool
// ---------------------------------------------------------------------------

pub async fn query_player_champion_pool(
    db: &Db,
    player: &str,
    query: &PlayerChampionPoolQuery,
) -> Result<PlayerChampionPoolDto, ApiError> {
    let player_raw = player.trim().to_string();
    let player_norms = collect_entity_norms(Some(&player_raw), &query.aliases);
    if player_norms.is_empty() {
        return Err(ApiError::unknown_entity("player", &player_raw));
    }

    let last = validate_limit(query.last, 30, 200)?;
    let complete_only = query.complete_only.unwrap_or(false);
    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &[]);
    let patch_filter = normalize_patch_filter(query.patch.as_deref());

    db.read(move |conn| {
        let dir_sql = format!(
            "SELECT display_name, norm_name
             FROM entity_directory
             WHERE entity_type = 'player' AND norm_name IN ({})
             ORDER BY games_count DESC, latest_date_utc DESC",
            sql_placeholders(player_norms.len())
        );
        let dir_params: Vec<SqlValue> = player_norms.iter().cloned().map(SqlValue::Text).collect();
        let mut dir_stmt = conn.prepare(&dir_sql)?;
        let matched: Vec<(String, String)> = dir_stmt
            .query_map(params_from_iter(dir_params.iter()), |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if matched.is_empty() {
            return Err(ApiError::unknown_entity("player", &player_raw));
        }

        let canonical_name = matched[0].0.clone();
        let matched_norms: Vec<String> = matched.into_iter().map(|(_, n)| n).collect();

        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        push_in_clause(&mut clauses, &mut params, "player_norm", &matched_norms);
        push_in_clause(&mut clauses, &mut params, "league_norm", &league_norms);
        if let Some((_is_canon, val)) = patch_filter {
            clauses.push("patch_prefix = ?".to_string());
            params.push(SqlValue::Text(val));
        }
        if let Some(fb) = from_bound {
            clauses.push("date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb));
        }
        if let Some(te) = to_exclusive {
            clauses.push("date_utc < ?".to_string());
            params.push(SqlValue::Text(te));
        }
        if complete_only {
            clauses.push("datacompleteness = 'complete'".to_string());
        }

        params.push(SqlValue::Integer(last as i64));
        let sql = format!(
            "SELECT champion, champion_norm, won, kills, deaths, assists,
                    cspm, dpm, damage_share, gold_diff_at_15, date_utc
             FROM player_game_stats
             WHERE {}
             ORDER BY date_utc DESC, game_id DESC
             LIMIT ?",
            clauses.join(" AND ")
        );

        #[derive(Default)]
        struct Acc {
            display: String,
            games: usize,
            wins: usize,
            kills_sum: f64,
            kills_n: usize,
            deaths_sum: f64,
            deaths_n: usize,
            assists_sum: f64,
            assists_n: usize,
            cspm_sum: f64,
            cspm_n: usize,
            dpm_sum: f64,
            dpm_n: usize,
            dmg_share_sum: f64,
            dmg_share_n: usize,
            gd15_sum: f64,
            gd15_n: usize,
            last_played_utc: String,
        }

        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(params_from_iter(params.iter()), |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, i64>(2)? != 0,
                row.get::<_, Option<i64>>(3)?,
                row.get::<_, Option<i64>>(4)?,
                row.get::<_, Option<i64>>(5)?,
                row.get::<_, Option<f64>>(6)?,
                row.get::<_, Option<f64>>(7)?,
                row.get::<_, Option<f64>>(8)?,
                row.get::<_, Option<i64>>(9)?,
                row.get::<_, String>(10)?,
            ))
        })?;

        let mut sample_games = 0usize;
        let mut by_champ: HashMap<String, Acc> = HashMap::new();
        for row in rows {
            let (
                champ,
                champ_norm,
                won,
                kills,
                deaths,
                assists,
                cspm,
                dpm,
                damage_share,
                gd15,
                date_utc,
            ) = row?;
            sample_games += 1;
            if champ_norm.is_empty() {
                continue;
            }
            let entry = by_champ.entry(champ_norm).or_insert_with(|| Acc {
                display: champ.clone(),
                last_played_utc: date_utc.clone(),
                ..Default::default()
            });
            entry.games += 1;
            if won {
                entry.wins += 1;
            }
            if date_utc > entry.last_played_utc {
                entry.last_played_utc = date_utc;
            }
            if let Some(v) = kills {
                entry.kills_sum += v as f64;
                entry.kills_n += 1;
            }
            if let Some(v) = deaths {
                entry.deaths_sum += v as f64;
                entry.deaths_n += 1;
            }
            if let Some(v) = assists {
                entry.assists_sum += v as f64;
                entry.assists_n += 1;
            }
            if let Some(v) = cspm {
                entry.cspm_sum += v;
                entry.cspm_n += 1;
            }
            if let Some(v) = dpm {
                entry.dpm_sum += v;
                entry.dpm_n += 1;
            }
            if let Some(v) = damage_share {
                entry.dmg_share_sum += v;
                entry.dmg_share_n += 1;
            }
            if let Some(v) = gd15 {
                entry.gd15_sum += v as f64;
                entry.gd15_n += 1;
            }
        }

        let avg = |sum: f64, n: usize| -> Option<f64> {
            if n > 0 {
                Some(sum / n as f64)
            } else {
                None
            }
        };

        let mut champions: Vec<PlayerChampionEntryDto> = by_champ
            .into_values()
            .map(|a| {
                let kda = if a.kills_n > 0 && a.deaths_n > 0 && a.assists_n > 0 {
                    Some((a.kills_sum + a.assists_sum) / a.deaths_sum.max(1.0))
                } else {
                    None
                };
                PlayerChampionEntryDto {
                    champion: a.display,
                    games: a.games,
                    wins: a.wins,
                    losses: a.games.saturating_sub(a.wins),
                    win_rate: if a.games > 0 {
                        a.wins as f64 / a.games as f64
                    } else {
                        0.0
                    },
                    avg_kills: avg(a.kills_sum, a.kills_n),
                    avg_deaths: avg(a.deaths_sum, a.deaths_n),
                    avg_assists: avg(a.assists_sum, a.assists_n),
                    kda,
                    avg_cspm: avg(a.cspm_sum, a.cspm_n),
                    avg_dpm: avg(a.dpm_sum, a.dpm_n),
                    avg_damage_share: avg(a.dmg_share_sum, a.dmg_share_n),
                    avg_gold_diff_at_15: avg(a.gd15_sum, a.gd15_n),
                    last_played_utc: a.last_played_utc,
                }
            })
            .collect();

        champions.sort_by(|a, b| {
            b.games
                .cmp(&a.games)
                .then_with(|| b.wins.cmp(&a.wins))
                .then_with(|| a.champion.cmp(&b.champion))
        });

        Ok(PlayerChampionPoolDto {
            player_name: canonical_name,
            sample_games,
            champions,
        })
    })
    .await
}

// ---------------------------------------------------------------------------
// 13. /api/v1/lol/champions/meta (Covering Index game_drafts)
// ---------------------------------------------------------------------------

pub async fn query_champions_meta(
    db: &Db,
    query: &ChampionsMetaQuery,
) -> Result<ChampionsMetaResponseDto, ApiError> {
    let limit = validate_limit(query.limit, 50, 300)?;
    let min_games = query.min_games.unwrap_or(3) as i64;
    let complete_only = query.complete_only.unwrap_or(false);
    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &query.leagues);
    let patch_filter = normalize_patch_filter(query.patch.as_deref());
    let split = query
        .split
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);

    db.read(move |conn| {
        let needs_games_join = split.is_some() || complete_only;
        let join_sql = if needs_games_join {
            "JOIN games g ON g.game_id = d.game_id"
        } else {
            ""
        };

        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        if let Some((_is_canon, ref val)) = patch_filter {
            clauses.push("d.patch_prefix = ?".to_string());
            params.push(SqlValue::Text(val.clone()));
        }
        push_in_clause(&mut clauses, &mut params, "d.league_norm", &league_norms);
        if let Some(ref fb) = from_bound {
            clauses.push("d.date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb.clone()));
        }
        if let Some(ref te) = to_exclusive {
            clauses.push("d.date_utc < ?".to_string());
            params.push(SqlValue::Text(te.clone()));
        }
        if let Some(ref sp) = split {
            clauses.push("LOWER(COALESCE(g.split, '')) = LOWER(?)".to_string());
            params.push(SqlValue::Text(sp.clone()));
        }
        if complete_only {
            clauses.push("g.datacompleteness = 'complete'".to_string());
        }

        let where_sql = if clauses.is_empty() {
            String::new()
        } else {
            format!("WHERE {}", clauses.join(" AND "))
        };

        let totals_sql = format!(
            "SELECT
                COUNT(DISTINCT d.game_id),
                COUNT(DISTINCT CASE WHEN d.action = 'pick' THEN d.game_id END),
                COUNT(DISTINCT CASE WHEN d.action = 'ban' THEN d.game_id END)
             FROM game_drafts d
             {join_sql}
             {where_sql}"
        );
        let (total_draft_games, total_pick_games, total_ban_games): (i64, i64, i64) = conn
            .query_row(&totals_sql, params_from_iter(params.iter()), |row| {
                Ok((row.get(0)?, row.get(1)?, row.get(2)?))
            })?;

        if total_draft_games == 0 {
            return Ok(ChampionsMetaResponseDto {
                total_draft_games: 0,
                total_pick_games: 0,
                total_ban_games: 0,
                champions: Vec::new(),
            });
        }

        let mut champ_params = params.clone();
        champ_params.push(SqlValue::Integer(min_games));
        champ_params.push(SqlValue::Integer(limit as i64));

        let champs_sql = format!(
            "SELECT
                d.champion_norm,
                MAX(d.champion) AS champion_display,
                COUNT(DISTINCT CASE WHEN d.action = 'pick' THEN d.game_id END) AS picks,
                COUNT(DISTINCT CASE WHEN d.action = 'ban' THEN d.game_id END) AS bans,
                COUNT(DISTINCT CASE WHEN d.action = 'pick' AND d.won = 1 THEN d.game_id END) AS wins,
                COUNT(DISTINCT d.game_id) AS presence_games
             FROM game_drafts d
             {join_sql}
             {where_sql}
             GROUP BY d.champion_norm
             HAVING COUNT(DISTINCT d.game_id) >= ?
             ORDER BY presence_games DESC, picks DESC, champion_display ASC
             LIMIT ?"
        );
        let mut stmt = conn.prepare(&champs_sql)?;
        let raw_champs = stmt
            .query_map(params_from_iter(champ_params.iter()), |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, i64>(2)?,
                    row.get::<_, i64>(3)?,
                    row.get::<_, i64>(4)?,
                    row.get::<_, i64>(5)?,
                ))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        let champ_norms: Vec<String> = raw_champs.iter().map(|c| c.0.clone()).collect();
        let mut role_map: HashMap<String, Vec<ChampionRoleBreakdownDto>> = HashMap::new();

        if !champ_norms.is_empty() {
            let mut r_clauses: Vec<String> = Vec::new();
            let mut r_params: Vec<SqlValue> = Vec::new();
            let p_join_sql = if split.is_some() {
                "JOIN games g ON g.game_id = p.game_id"
            } else {
                ""
            };

            push_in_clause(&mut r_clauses, &mut r_params, "p.champion_norm", &champ_norms);
            if let Some((_is_canon, ref val)) = patch_filter {
                r_clauses.push("p.patch_prefix = ?".to_string());
                r_params.push(SqlValue::Text(val.clone()));
            }
            push_in_clause(&mut r_clauses, &mut r_params, "p.league_norm", &league_norms);
            if let Some(ref fb) = from_bound {
                r_clauses.push("p.date_utc >= ?".to_string());
                r_params.push(SqlValue::Text(fb.clone()));
            }
            if let Some(ref te) = to_exclusive {
                r_clauses.push("p.date_utc < ?".to_string());
                r_params.push(SqlValue::Text(te.clone()));
            }
            if let Some(ref sp) = split {
                r_clauses.push("LOWER(COALESCE(g.split, '')) = LOWER(?)".to_string());
                r_params.push(SqlValue::Text(sp.clone()));
            }
            if complete_only {
                r_clauses.push("p.datacompleteness = 'complete'".to_string());
            }

            let role_sql = format!(
                "SELECT p.champion_norm, p.position, COUNT(*) AS picks, COALESCE(SUM(p.won), 0) AS wins
                 FROM player_game_stats p
                 {p_join_sql}
                 WHERE {}
                 GROUP BY p.champion_norm, p.position
                 ORDER BY picks DESC, p.position ASC",
                r_clauses.join(" AND ")
            );
            let mut role_stmt = conn.prepare(&role_sql)?;
            let role_rows = role_stmt.query_map(params_from_iter(r_params.iter()), |row| {
                let cnorm: String = row.get(0)?;
                let role: String = row.get(1)?;
                let picks: i64 = row.get(2)?;
                let wins: i64 = row.get(3)?;
                Ok((cnorm, role, picks, wins))
            })?;
            for r in role_rows {
                let (cnorm, role, picks, wins) = r?;
                role_map
                    .entry(cnorm)
                    .or_default()
                    .push(ChampionRoleBreakdownDto {
                        role,
                        picks,
                        wins,
                        win_rate: if picks > 0 {
                            wins as f64 / picks as f64
                        } else {
                            0.0
                        },
                    });
            }
        }

        let champions = raw_champs
            .into_iter()
            .map(|(cnorm, display, picks, bans, wins, presence_games)| {
                let pick_rate = if total_pick_games > 0 {
                    picks as f64 / total_pick_games as f64
                } else {
                    0.0
                };
                let ban_rate = if total_ban_games > 0 {
                    bans as f64 / total_ban_games as f64
                } else {
                    0.0
                };
                let presence_rate = if total_draft_games > 0 {
                    presence_games as f64 / total_draft_games as f64
                } else {
                    0.0
                };
                let win_rate = if picks > 0 {
                    Some(wins as f64 / picks as f64)
                } else {
                    None
                };
                ChampionMetaEntryDto {
                    champion: display,
                    picks,
                    bans,
                    wins,
                    presence_games,
                    pick_rate,
                    ban_rate,
                    presence_rate,
                    win_rate,
                    roles: role_map.remove(&cnorm).unwrap_or_default(),
                }
            })
            .collect();

        Ok(ChampionsMetaResponseDto {
            total_draft_games,
            total_pick_games,
            total_ban_games,
            champions,
        })
    })
    .await
}

// ---------------------------------------------------------------------------
// 14. POST /api/v1/raybet/match-bundle (1-Round-Trip Fast-Path)
// ---------------------------------------------------------------------------

fn fetch_raybet_games_for_team_norms(
    conn: &Connection,
    team_norms: &[String],
    limit: usize,
) -> Result<Vec<RaybetGameRecordDto>, ApiError> {
    if team_norms.is_empty() || limit == 0 {
        return Ok(Vec::new());
    }

    let mut params: Vec<SqlValue> = team_norms.iter().cloned().map(SqlValue::Text).collect();
    params.push(SqlValue::Integer(limit as i64));

    let sql = if team_norms.len() == 1 {
        format!(
            "SELECT {RAYBET_GAME_SELECT_COLUMNS}
             FROM team_game_stats tgs
             JOIN games g ON g.game_id = tgs.game_id
             WHERE tgs.team_norm = ?
             ORDER BY tgs.date_utc DESC, tgs.game_id DESC
             LIMIT ?"
        )
    } else {
        format!(
            "SELECT {RAYBET_GAME_SELECT_COLUMNS}
             FROM games g
             WHERE g.game_id IN (
                 SELECT DISTINCT tgs.game_id
                 FROM team_game_stats tgs
                 WHERE tgs.team_norm IN ({})
             )
             ORDER BY g.date_utc DESC, g.game_id DESC
             LIMIT ?",
            sql_placeholders(team_norms.len())
        )
    };

    let mut stmt = conn.prepare(&sql)?;
    let games = stmt
        .query_map(params_from_iter(params.iter()), map_raybet_game_row)?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(games)
}

fn fetch_patch_champion_priors(
    conn: &Connection,
    patch: &str,
) -> Result<PatchChampionPriorsDto, ApiError> {
    let (total_pick_games, total_ban_games): (i64, i64) = conn.query_row(
        "SELECT
            COUNT(DISTINCT CASE WHEN action = 'pick' THEN game_id END),
            COUNT(DISTINCT CASE WHEN action = 'ban' THEN game_id END)
         FROM game_drafts
         WHERE patch_prefix = ?1",
        rusqlite::params![patch],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;

    let mut stmt = conn.prepare(
        "SELECT
            MAX(champion) AS champion_display,
            COUNT(DISTINCT CASE WHEN action = 'pick' THEN game_id END) AS picks,
            COUNT(DISTINCT CASE WHEN action = 'ban' THEN game_id END) AS bans,
            COUNT(DISTINCT CASE WHEN action = 'pick' AND won = 1 THEN game_id END) AS wins
         FROM game_drafts
         WHERE patch_prefix = ?1
         GROUP BY champion_norm
         ORDER BY (picks + bans) DESC, picks DESC, champion_display ASC",
    )?;
    let champions = stmt
        .query_map(rusqlite::params![patch], |row| {
            Ok(PatchChampionPriorEntryDto {
                champion: row.get(0)?,
                picks: row.get(1)?,
                bans: row.get(2)?,
                wins: row.get(3)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;

    Ok(PatchChampionPriorsDto {
        patch: patch.to_string(),
        total_pick_games,
        total_ban_games,
        champions,
    })
}

fn resolve_bundle_patch(
    conn: &Connection,
    requested_patch: Option<&str>,
    tournament_games: &[RaybetGameRecordDto],
    team_a_games: &[RaybetGameRecordDto],
    team_b_games: &[RaybetGameRecordDto],
) -> Result<Option<String>, ApiError> {
    if let Some(raw) = requested_patch.map(str::trim).filter(|s| !s.is_empty()) {
        let canon = canonical_patch_prefix(raw);
        if !canon.is_empty() {
            return Ok(Some(canon));
        }
    }

    // 1. Mode of tournament_games[:12] (tie-broken by most recent occurrence)
    let mut counts: HashMap<&str, (usize, usize)> = HashMap::new();
    let mut seen_non_empty = 0usize;
    for g in tournament_games {
        let p = g.patch.trim();
        if p.is_empty() {
            continue;
        }
        let idx = seen_non_empty;
        seen_non_empty += 1;
        counts
            .entry(p)
            .and_modify(|(c, _)| *c += 1)
            .or_insert((1, idx));
        if seen_non_empty >= 12 {
            break;
        }
    }
    if let Some((best_patch, _)) = counts
        .into_iter()
        .max_by(|(_, (c1, first1)), (_, (c2, first2))| c1.cmp(c2).then_with(|| first2.cmp(first1)))
    {
        return Ok(Some(best_patch.to_string()));
    }

    // 2. Most recent non-empty patch across team_a_games & team_b_games
    let mut best_team_game: Option<(&str, &str)> = None;
    for g in team_a_games.iter().chain(team_b_games.iter()) {
        let p = g.patch.trim();
        if p.is_empty() {
            continue;
        }
        if best_team_game.is_none_or(|(d, _)| g.date_utc.as_str() > d) {
            best_team_game = Some((g.date_utc.as_str(), p));
        }
    }
    if let Some((_, p)) = best_team_game {
        return Ok(Some(p.to_string()));
    }

    // 3. Global latest patch in DB
    let global_latest: Option<String> = conn
        .query_row(
            "SELECT patch_prefix FROM games
             WHERE patch_prefix != ''
             ORDER BY date_utc DESC, game_id DESC
             LIMIT 1",
            [],
            |r| r.get(0),
        )
        .optional()?;
    Ok(global_latest)
}

pub async fn query_raybet_match_bundle(
    db: &Db,
    req: &RaybetMatchBundleRequest,
    data_as_of: Option<String>,
) -> Result<RaybetMatchBundleResponse, ApiError> {
    if req.limit_per_team == 0 {
        return Err(ApiError::bad_request(
            "INVALID_LIMIT",
            "Field 'limit_per_team' must be >= 1.",
        ));
    }
    if req.tournament_limit == 0 {
        return Err(ApiError::bad_request(
            "INVALID_LIMIT",
            "Field 'tournament_limit' must be >= 1.",
        ));
    }
    if req.tournament_lookback_days < 0 {
        return Err(ApiError::bad_request(
            "INVALID_LOOKBACK",
            "Field 'tournament_lookback_days' must be >= 0.",
        ));
    }

    let limit_per_team = req.limit_per_team.min(200);
    let tournament_limit = req.tournament_limit.min(300);
    let team_a_norms = normalize_aliases(&req.team_a_aliases);
    let team_b_norms = normalize_aliases(&req.team_b_aliases);
    let league_norms = req
        .league_codes
        .as_deref()
        .map(normalize_aliases)
        .unwrap_or_default();
    let split = req
        .split
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let playoffs = req.playoffs;
    let requested_patch = req.patch.clone();
    let lookback_days = req.tournament_lookback_days;
    let include_players = req.include_players;
    let include_tournament_games = req.include_tournament_games;
    let include_patch_priors = req.include_patch_priors;

    db.read(move |conn| {
        // 1. Team A & Team B games (NO lookback_days cutoff!)
        let mut team_a_games =
            fetch_raybet_games_for_team_norms(conn, &team_a_norms, limit_per_team)?;
        let mut team_b_games =
            fetch_raybet_games_for_team_norms(conn, &team_b_norms, limit_per_team)?;

        // 2. Single deduplicated batch player fetch for team_a_games & team_b_games
        if include_players && (!team_a_games.is_empty() || !team_b_games.is_empty()) {
            let mut unique_ids: Vec<String> = Vec::new();
            let mut seen_ids: HashSet<&str> = HashSet::new();
            for g in team_a_games.iter().chain(team_b_games.iter()) {
                if seen_ids.insert(g.game_id.as_str()) {
                    unique_ids.push(g.game_id.clone());
                }
            }
            let by_game = fetch_raybet_players_for_games(conn, &unique_ids)?;
            for g in &mut team_a_games {
                if let Some(ps) = by_game.get(&g.game_id) {
                    g.players = ps.clone();
                }
            }
            for g in &mut team_b_games {
                if let Some(ps) = by_game.get(&g.game_id) {
                    g.players = ps.clone();
                }
            }
        }

        // 3. Tournament games (players = [] ALWAYS; lookback_days ONLY applied here)
        let tournament_games = if include_tournament_games
            && (!league_norms.is_empty() || split.is_some())
        {
            let mut clauses: Vec<String> = Vec::new();
            let mut params: Vec<SqlValue> = Vec::new();

            push_in_clause(&mut clauses, &mut params, "g.league_norm", &league_norms);
            if let Some(ref sp) = split {
                clauses.push("LOWER(COALESCE(g.split, '')) = LOWER(?)".to_string());
                params.push(SqlValue::Text(sp.clone()));
            }
            if let Some(po) = playoffs {
                clauses.push("g.playoffs = ?".to_string());
                params.push(SqlValue::Integer(if po { 1 } else { 0 }));
            }
            if lookback_days > 0 {
                let ref_dt = data_as_of
                    .as_deref()
                    .and_then(|s| NaiveDateTime::parse_from_str(s.trim(), "%Y-%m-%d %H:%M:%S").ok())
                    .unwrap_or_else(|| Utc::now().naive_utc());
                let cutoff = (ref_dt - Duration::days(lookback_days))
                    .format("%Y-%m-%d %H:%M:%S")
                    .to_string();
                clauses.push("g.date_utc >= ?".to_string());
                params.push(SqlValue::Text(cutoff));
            }

            params.push(SqlValue::Integer(tournament_limit as i64));
            let sql = format!(
                "SELECT {RAYBET_GAME_SELECT_COLUMNS}
                 FROM games g
                 WHERE {}
                 ORDER BY g.date_utc DESC, g.game_id DESC
                 LIMIT ?",
                clauses.join(" AND ")
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt
                .query_map(params_from_iter(params.iter()), map_raybet_game_row)?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            rows
        } else {
            Vec::new()
        };

        // 4. Patch resolution: explicit -> tournament_games[:12] mode -> team games -> global latest
        let resolved_patch = resolve_bundle_patch(
            conn,
            requested_patch.as_deref(),
            &tournament_games,
            &team_a_games,
            &team_b_games,
        )?;

        // 5. Raw-count patch_champion_priors via covering index game_drafts
        let patch_champion_priors = if include_patch_priors {
            match resolved_patch.as_deref() {
                Some(patch) => Some(fetch_patch_champion_priors(conn, patch)?),
                None => None,
            }
        } else {
            None
        };

        // 6. Global Glicko-2 team ratings (SoS-adjusted + ahead@15 & objective summaries)
        let team_a_rating = fetch_team_rating_for_norms(conn, &team_a_norms)?;
        let team_b_rating = fetch_team_rating_for_norms(conn, &team_b_norms)?;

        Ok(RaybetMatchBundleResponse {
            team_a_games,
            team_b_games,
            tournament_games,
            resolved_patch,
            patch_champion_priors,
            team_a_rating,
            team_b_rating,
        })
    })
    .await
}

// ---------------------------------------------------------------------------
// 15. GET /api/v1/raybet/backtest-games (Cursor Pagination)
// ---------------------------------------------------------------------------

pub async fn query_raybet_backtest_games(
    db: &Db,
    query: &RaybetBacktestGamesQuery,
) -> Result<(Vec<RaybetGameRecordDto>, PaginationMeta), ApiError> {
    let limit = validate_limit(query.limit, 500, 2000)?;
    let include_players = query.include_players.unwrap_or(false);
    let complete_only = query.complete_only.unwrap_or(false);
    let (from_bound, to_exclusive) =
        parse_date_bounds(query.from.as_deref(), query.to.as_deref())?;
    let league_norms = collect_league_norms(query.league.as_deref(), &query.leagues);

    let cursor_date = query
        .cursor_date
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let cursor_game_id = query
        .cursor_game_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);

    let cursor = match (cursor_date, cursor_game_id) {
        (Some(d), Some(g)) => Some((d, g)),
        (None, None) => None,
        _ => {
            return Err(ApiError::bad_request(
                "INVALID_CURSOR",
                "Both 'cursor_date' and 'cursor_game_id' must be provided together.",
            ));
        }
    };

    db.read(move |conn| {
        let mut clauses: Vec<String> = Vec::new();
        let mut params: Vec<SqlValue> = Vec::new();

        push_in_clause(&mut clauses, &mut params, "g.league_norm", &league_norms);
        if let Some(fb) = from_bound {
            clauses.push("g.date_utc >= ?".to_string());
            params.push(SqlValue::Text(fb));
        }
        if let Some(te) = to_exclusive {
            clauses.push("g.date_utc < ?".to_string());
            params.push(SqlValue::Text(te));
        }
        if complete_only {
            clauses.push("g.datacompleteness = 'complete'".to_string());
        }
        if let Some((c_date, c_gid)) = cursor {
            clauses.push("(g.date_utc < ? OR (g.date_utc = ? AND g.game_id < ?))".to_string());
            params.push(SqlValue::Text(c_date.clone()));
            params.push(SqlValue::Text(c_date));
            params.push(SqlValue::Text(c_gid));
        }

        let where_sql = if clauses.is_empty() {
            String::new()
        } else {
            format!("WHERE {}", clauses.join(" AND "))
        };

        params.push(SqlValue::Integer((limit + 1) as i64));
        let sql = format!(
            "SELECT {RAYBET_GAME_SELECT_COLUMNS}
             FROM games g
             {where_sql}
             ORDER BY g.date_utc DESC, g.game_id DESC
             LIMIT ?"
        );
        let mut stmt = conn.prepare(&sql)?;
        let mut games = stmt
            .query_map(params_from_iter(params.iter()), map_raybet_game_row)?
            .collect::<rusqlite::Result<Vec<_>>>()?;

        let has_more = games.len() > limit;
        if has_more {
            games.truncate(limit);
        }

        if include_players && !games.is_empty() {
            let ids: Vec<String> = games.iter().map(|g| g.game_id.clone()).collect();
            let mut by_game = fetch_raybet_players_for_games(conn, &ids)?;
            for g in &mut games {
                if let Some(ps) = by_game.remove(&g.game_id) {
                    g.players = ps;
                }
            }
        }

        let (next_cursor_date, next_cursor_game_id) = if has_more {
            match games.last() {
                Some(last) => (Some(last.date_utc.clone()), Some(last.game_id.clone())),
                None => (None, None),
            }
        } else {
            (None, None)
        };

        let page = PaginationMeta::cursor_page(
            limit,
            games.len(),
            has_more,
            next_cursor_date,
            next_cursor_game_id,
        );
        Ok((games, page))
    })
    .await
}
