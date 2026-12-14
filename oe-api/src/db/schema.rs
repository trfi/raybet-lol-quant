pub const SCHEMA_USER_VERSION: i32 = 3;

pub const BASE_V2_TABLES: &[&str] = &[
    "games",
    "team_game_stats",
    "player_game_stats",
    "game_drafts",
    "entity_directory",
    "sync_files",
    "sync_runs",
];

pub const REQUIRED_TABLES: &[&str] = &[
    "games",
    "team_game_stats",
    "player_game_stats",
    "game_drafts",
    "entity_directory",
    "team_ratings",
    "sync_files",
    "sync_runs",
];

pub const FACT_TABLES_SQL: &str = r#"
CREATE TABLE IF NOT EXISTS games (
    game_id TEXT PRIMARY KEY,
    source_year INT NOT NULL,
    season_year INT NOT NULL,
    league TEXT NOT NULL,
    league_norm TEXT NOT NULL,
    split TEXT,
    playoffs INT NOT NULL,
    tournament_label TEXT NOT NULL,
    game_number INT,
    date_utc TEXT NOT NULL,
    patch_raw TEXT NOT NULL,
    patch_prefix TEXT NOT NULL,
    duration_sec INT NOT NULL,
    datacompleteness TEXT NOT NULL,
    has_early_stats INT NOT NULL,
    riot_platform_game_id TEXT,
    url TEXT,
    blue_team TEXT NOT NULL,
    blue_team_norm TEXT NOT NULL,
    blue_team_id TEXT,
    red_team TEXT NOT NULL,
    red_team_norm TEXT NOT NULL,
    red_team_id TEXT,
    winner_side TEXT NOT NULL,
    blue_kills INT,
    red_kills INT,
    blue_gold INT,
    red_gold INT,
    blue_dragons INT,
    red_dragons INT,
    blue_elemental_drakes INT,
    red_elemental_drakes INT,
    blue_elders INT,
    red_elders INT,
    blue_heralds INT,
    red_heralds INT,
    blue_void_grubs INT,
    red_void_grubs INT,
    blue_atakhans INT,
    red_atakhans INT,
    blue_barons INT,
    red_barons INT,
    blue_towers INT,
    red_towers INT,
    blue_turret_plates INT,
    red_turret_plates INT,
    blue_inhibitors INT,
    red_inhibitors INT,
    first_blood_side TEXT NOT NULL,
    first_tower_side TEXT NOT NULL,
    first_midtower_side TEXT NOT NULL,
    first_to_three_towers_side TEXT NOT NULL,
    first_dragon_side TEXT NOT NULL,
    first_herald_side TEXT NOT NULL,
    first_baron_side TEXT NOT NULL,
    kills_at_10_blue INT,
    kills_at_10_red INT,
    deaths_at_10_blue INT,
    deaths_at_10_red INT,
    gold_at_10_blue INT,
    gold_at_10_red INT,
    gold_diff_at_10_blue INT,
    kills_at_15_blue INT,
    kills_at_15_red INT,
    deaths_at_15_blue INT,
    deaths_at_15_red INT,
    gold_at_15_blue INT,
    gold_at_15_red INT,
    gold_diff_at_15_blue INT,
    xp_diff_at_15_blue INT,
    cs_diff_at_15_blue INT,
    blue_picks_json TEXT NOT NULL,
    red_picks_json TEXT NOT NULL,
    blue_bans_json TEXT NOT NULL,
    red_bans_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_game_stats (
    game_id TEXT NOT NULL,
    side TEXT NOT NULL,
    source_year INT NOT NULL,
    season_year INT NOT NULL,
    league TEXT NOT NULL,
    league_norm TEXT NOT NULL,
    split TEXT,
    playoffs INT NOT NULL,
    patch_prefix TEXT NOT NULL,
    date_utc TEXT NOT NULL,
    duration_sec INT NOT NULL,
    datacompleteness TEXT NOT NULL,
    has_early_stats INT NOT NULL,
    team_id TEXT,
    team_name TEXT NOT NULL,
    team_norm TEXT NOT NULL,
    opponent_name TEXT NOT NULL,
    opponent_norm TEXT NOT NULL,
    won INT NOT NULL,
    kills INT,
    deaths INT,
    total_gold INT,
    dragons INT,
    elemental_drakes INT,
    elders INT,
    heralds INT,
    void_grubs INT,
    atakhans INT,
    barons INT,
    towers INT,
    turret_plates INT,
    inhibitors INT,
    first_blood INT,
    first_tower INT,
    first_midtower INT,
    first_to_three_towers INT,
    first_dragon INT,
    first_herald INT,
    first_baron INT,
    kills_at_10 INT,
    deaths_at_10 INT,
    gold_at_10 INT,
    gold_diff_at_10 INT,
    kills_at_15 INT,
    deaths_at_15 INT,
    gold_at_15 INT,
    gold_diff_at_15 INT,
    xp_diff_at_15 INT,
    cs_diff_at_15 INT,
    PRIMARY KEY (game_id, side)
);

CREATE TABLE IF NOT EXISTS player_game_stats (
    source_year INT NOT NULL,
    game_id TEXT NOT NULL,
    participant_id INT NOT NULL,
    league TEXT NOT NULL,
    league_norm TEXT NOT NULL,
    patch_prefix TEXT NOT NULL,
    date_utc TEXT NOT NULL,
    datacompleteness TEXT NOT NULL,
    team_name TEXT NOT NULL,
    team_norm TEXT NOT NULL,
    player_id TEXT,
    player_name TEXT NOT NULL,
    player_norm TEXT NOT NULL,
    side TEXT NOT NULL,
    position TEXT NOT NULL,
    champion TEXT NOT NULL,
    champion_norm TEXT NOT NULL,
    won INT NOT NULL,
    kills INT,
    deaths INT,
    assists INT,
    total_cs INT,
    cspm REAL,
    total_gold INT,
    damage_to_champions INT,
    dpm REAL,
    damage_share REAL,
    vision_score INT,
    wards_placed INT,
    wards_killed INT,
    control_wards_bought INT,
    kills_at_10 INT,
    deaths_at_10 INT,
    gold_at_10 INT,
    gold_diff_at_10 INT,
    kills_at_15 INT,
    deaths_at_15 INT,
    gold_at_15 INT,
    gold_diff_at_15 INT,
    xp_diff_at_15 INT,
    cs_diff_at_15 INT,
    PRIMARY KEY (game_id, participant_id)
);

CREATE TABLE IF NOT EXISTS game_drafts (
    source_year INT NOT NULL,
    game_id TEXT NOT NULL,
    league_norm TEXT NOT NULL,
    patch_prefix TEXT NOT NULL,
    date_utc TEXT NOT NULL,
    side TEXT NOT NULL,
    action TEXT NOT NULL,
    slot INT NOT NULL,
    champion TEXT NOT NULL,
    champion_norm TEXT NOT NULL,
    won INT NOT NULL,
    PRIMARY KEY (game_id, side, action, slot)
);

CREATE TABLE IF NOT EXISTS entity_directory (
    entity_type TEXT NOT NULL,
    norm_name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    external_id TEXT,
    acronyms_padded TEXT NOT NULL,
    primary_league TEXT,
    leagues_json TEXT NOT NULL,
    games_count INT NOT NULL,
    latest_date_utc TEXT NOT NULL,
    PRIMARY KEY (entity_type, norm_name)
);

CREATE TABLE IF NOT EXISTS team_ratings (
    team_norm TEXT PRIMARY KEY,
    team_name TEXT NOT NULL,
    global_elo REAL NOT NULL,
    global_rd REAL NOT NULL,
    global_vol REAL NOT NULL,
    games_rated INTEGER NOT NULL,
    last_game_date TEXT NOT NULL,
    win_rate_ahead_15 REAL,
    comeback_rate_behind_15 REAL,
    ahead_15_games INTEGER NOT NULL,
    behind_15_games INTEGER NOT NULL,
    avg_gd15 REAL,
    avg_gd10 REAL,
    avg_xpd15 REAL,
    avg_csd15 REAL,
    first_herald_rate REAL,
    avg_void_grubs REAL,
    avg_turret_plates REAL,
    avg_inhibitors_for REAL,
    avg_inhibitors_against REAL,
    avg_elemental_drakes REAL,
    avg_elders REAL,
    updated_at TEXT NOT NULL
);
"#;

pub const OPS_TABLES_AND_INDEXES_SQL: &str = r#"
CREATE TABLE IF NOT EXISTS sync_files (
    source_year INT PRIMARY KEY,
    drive_file_id TEXT,
    file_name TEXT NOT NULL,
    modified_time TEXT,
    sha256 TEXT NOT NULL,
    file_size INT NOT NULL,
    row_count INT NOT NULL,
    game_count INT NOT NULL,
    dropped_games INT NOT NULL,
    conflict_rows INT NOT NULL,
    is_frozen INT NOT NULL DEFAULT 0,
    source_mode TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    content_changed_at TEXT
);

CREATE TABLE IF NOT EXISTS sync_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    years_checked TEXT NOT NULL,
    years_updated TEXT NOT NULL,
    dropped_games INT NOT NULL DEFAULT 0,
    conflict_rows INT NOT NULL DEFAULT 0,
    duration_ms INT NOT NULL DEFAULT 0,
    error_message TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_games_date ON games (date_utc DESC, game_id DESC);
CREATE INDEX IF NOT EXISTS idx_games_source_year ON games (source_year);
CREATE INDEX IF NOT EXISTS idx_games_league_date ON games (league_norm, date_utc DESC);
CREATE INDEX IF NOT EXISTS idx_games_patch_date ON games (patch_prefix, date_utc DESC);

CREATE INDEX IF NOT EXISTS idx_tgs_source_year ON team_game_stats (source_year);
CREATE INDEX IF NOT EXISTS idx_tgs_team_date ON team_game_stats (team_norm, date_utc DESC, game_id DESC);
CREATE INDEX IF NOT EXISTS idx_tgs_h2h ON team_game_stats (team_norm, opponent_norm, date_utc DESC);
CREATE INDEX IF NOT EXISTS idx_tgs_league_patch ON team_game_stats (league_norm, patch_prefix, date_utc DESC);

CREATE INDEX IF NOT EXISTS idx_pgs_source_year ON player_game_stats (source_year);
CREATE INDEX IF NOT EXISTS idx_pgs_game ON player_game_stats (game_id);
CREATE INDEX IF NOT EXISTS idx_pgs_player_date ON player_game_stats (player_norm, date_utc DESC);
CREATE INDEX IF NOT EXISTS idx_pgs_team_date ON player_game_stats (team_norm, date_utc DESC);
CREATE INDEX IF NOT EXISTS idx_pgs_champ_patch ON player_game_stats (champion_norm, patch_prefix);

CREATE INDEX IF NOT EXISTS idx_drafts_source_year ON game_drafts (source_year);
CREATE INDEX IF NOT EXISTS idx_drafts_meta_cover ON game_drafts (patch_prefix, action, champion_norm, won, game_id);
CREATE INDEX IF NOT EXISTS idx_drafts_league_cover ON game_drafts (league_norm, date_utc DESC, action, champion_norm, won, game_id);
CREATE INDEX IF NOT EXISTS idx_drafts_game ON game_drafts (game_id);

CREATE INDEX IF NOT EXISTS idx_ent_type_games ON entity_directory (entity_type, games_count DESC);
CREATE INDEX IF NOT EXISTS idx_ent_latest ON entity_directory (entity_type, latest_date_utc DESC);
"#;

pub fn full_schema_sql() -> String {
    format!(
        "{FACT_TABLES_SQL}\n{OPS_TABLES_AND_INDEXES_SQL}\nPRAGMA user_version = {SCHEMA_USER_VERSION};\n"
    )
}
