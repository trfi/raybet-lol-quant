use std::collections::HashMap;
use std::f64::consts::PI;

use chrono::{NaiveDateTime, Utc};
use rusqlite::{params, Connection};

const GLICKO_MU0: f64 = 1500.0;
const GLICKO_RD0: f64 = 200.0;
const GLICKO_VOL0: f64 = 0.06;
const GLICKO_TAU: f64 = 0.5;
const GLICKO_SCALE: f64 = 173.7178;
const GLICKO_EPSILON: f64 = 1e-6;
const RECENT_STATS_WINDOW: usize = 40;
const INTERNATIONAL_BRIDGE_WEIGHT: f64 = 1.25;
const MAX_INACTIVITY_RD: f64 = 300.0;
const DAYS_PER_MONTH: f64 = 30.4375;

#[derive(Debug, Clone)]
pub struct TeamRatingRow {
    pub team_norm: String,
    pub team_name: String,
    pub global_elo: f64,
    pub global_rd: f64,
    pub global_vol: f64,
    pub games_rated: i64,
    pub last_game_date: String,
    pub win_rate_ahead_15: Option<f64>,
    pub comeback_rate_behind_15: Option<f64>,
    pub ahead_15_games: i64,
    pub behind_15_games: i64,
    pub avg_gd15: Option<f64>,
    pub avg_gd10: Option<f64>,
    pub avg_xpd15: Option<f64>,
    pub avg_csd15: Option<f64>,
    pub first_herald_rate: Option<f64>,
    pub avg_void_grubs: Option<f64>,
    pub avg_turret_plates: Option<f64>,
    pub avg_inhibitors_for: Option<f64>,
    pub avg_inhibitors_against: Option<f64>,
    pub avg_elemental_drakes: Option<f64>,
    pub avg_elders: Option<f64>,
    pub updated_at: String,
}

#[derive(Debug, Clone, Default)]
struct AvgAcc {
    sum: f64,
    count: i64,
}

impl AvgAcc {
    fn observe_i64(&mut self, val: Option<i64>) {
        if let Some(v) = val {
            self.sum += v as f64;
            self.count += 1;
        }
    }

    fn mean(&self) -> Option<f64> {
        if self.count > 0 {
            Some(self.sum / self.count as f64)
        } else {
            None
        }
    }
}

#[derive(Debug, Clone)]
struct TeamRatingState {
    team_name: String,
    mu: f64,
    phi: f64,
    sigma: f64,
    games_rated: i64,
    last_game_date: String,
    recent_games_seen: usize,
    ahead_15_games: i64,
    ahead_15_wins: i64,
    behind_15_games: i64,
    behind_15_wins: i64,
    gd15: AvgAcc,
    gd10: AvgAcc,
    xpd15: AvgAcc,
    csd15: AvgAcc,
    first_herald: AvgAcc,
    void_grubs: AvgAcc,
    turret_plates: AvgAcc,
    inhibitors_for: AvgAcc,
    inhibitors_against: AvgAcc,
    elemental_drakes: AvgAcc,
    elders: AvgAcc,
}

impl TeamRatingState {
    fn new(team_name: String) -> Self {
        Self {
            team_name,
            mu: 0.0,
            phi: GLICKO_RD0 / GLICKO_SCALE,
            sigma: GLICKO_VOL0,
            games_rated: 0,
            last_game_date: String::new(),
            recent_games_seen: 0,
            ahead_15_games: 0,
            ahead_15_wins: 0,
            behind_15_games: 0,
            behind_15_wins: 0,
            gd15: AvgAcc::default(),
            gd10: AvgAcc::default(),
            xpd15: AvgAcc::default(),
            csd15: AvgAcc::default(),
            first_herald: AvgAcc::default(),
            void_grubs: AvgAcc::default(),
            turret_plates: AvgAcc::default(),
            inhibitors_for: AvgAcc::default(),
            inhibitors_against: AvgAcc::default(),
            elemental_drakes: AvgAcc::default(),
            elders: AvgAcc::default(),
        }
    }
}

fn is_international_bridge_league(league: &str) -> bool {
    let up = league.trim().to_ascii_uppercase();
    matches!(up.as_str(), "MSI" | "WLDS" | "FST" | "EWC")
}

pub fn effective_score(won: f64, gd15: Option<i64>) -> f64 {
    match gd15 {
        Some(diff) => (won + 0.12 * (diff as f64 / 3500.0).tanh()).clamp(0.05, 0.95),
        None => won.clamp(0.05, 0.95),
    }
}

fn glicko_g(phi: f64) -> f64 {
    1.0 / (1.0 + 3.0 * phi * phi / (PI * PI)).sqrt()
}

fn glicko_e(mu: f64, opp_mu: f64, opp_phi: f64) -> f64 {
    1.0 / (1.0 + (-glicko_g(opp_phi) * (mu - opp_mu)).exp())
}

fn glicko2_step(
    mu: f64,
    phi: f64,
    sigma: f64,
    opp_mu: f64,
    opp_phi: f64,
    score: f64,
    weight: f64,
) -> (f64, f64, f64) {
    let g_j = glicko_g(opp_phi);
    let e_j = glicko_e(mu, opp_mu, opp_phi);
    let inv_v = (weight * g_j * g_j * e_j * (1.0 - e_j)).max(1e-12);
    let v = 1.0 / inv_v;
    let delta = v * weight * g_j * (score - e_j);

    let a = (sigma * sigma).ln();
    let tau_sq = GLICKO_TAU * GLICKO_TAU;
    let phi_sq = phi * phi;
    let delta_sq = delta * delta;

    let f = |x: f64| -> f64 {
        let ex = x.exp();
        let denom = phi_sq + v + ex;
        (ex * (delta_sq - phi_sq - v - ex)) / (2.0 * denom * denom) - (x - a) / tau_sq
    };

    let mut lo = a;
    let mut hi = if delta_sq > phi_sq + v {
        (delta_sq - phi_sq - v).ln()
    } else {
        let mut k = 1.0;
        while f(a - k * GLICKO_TAU) < 0.0 && k < 50.0 {
            k += 1.0;
        }
        a - k * GLICKO_TAU
    };

    let mut f_lo = f(lo);
    let mut f_hi = f(hi);
    for _ in 0..100 {
        if (hi - lo).abs() <= GLICKO_EPSILON {
            break;
        }
        let denom = f_hi - f_lo;
        if denom.abs() < 1e-15 {
            break;
        }
        let c = lo + (lo - hi) * f_lo / denom;
        let f_c = f(c);
        if f_c * f_hi <= 0.0 {
            lo = hi;
            f_lo = f_hi;
        } else {
            f_lo *= 0.5;
        }
        hi = c;
        f_hi = f_c;
    }

    let sigma_new = (lo / 2.0).exp().clamp(0.01, 0.25);
    let phi_star = (phi_sq + sigma_new * sigma_new).sqrt();
    let phi_new = 1.0 / (1.0 / (phi_star * phi_star) + inv_v).sqrt();
    let mu_new = mu + phi_new * phi_new * weight * g_j * (score - e_j);

    (mu_new, phi_new, sigma_new)
}

fn parse_utc_datetime(raw: &str) -> Option<NaiveDateTime> {
    NaiveDateTime::parse_from_str(raw.trim(), "%Y-%m-%d %H:%M:%S").ok()
}

fn inflate_phi_for_gap(
    phi: f64,
    games_rated: i64,
    last_game_date: &str,
    current_dt: Option<NaiveDateTime>,
) -> f64 {
    if games_rated <= 0 || last_game_date.is_empty() {
        return phi;
    }
    let (Some(cur_dt), Some(last_dt)) = (current_dt, parse_utc_datetime(last_game_date)) else {
        return phi;
    };
    let days_gap = cur_dt.signed_duration_since(last_dt).num_seconds().max(0) as f64 / 86_400.0;
    if days_gap <= 0.0 {
        return phi;
    }
    let months_gap = days_gap / DAYS_PER_MONTH;
    let c_phi = 12.0 / GLICKO_SCALE;
    let max_phi = MAX_INACTIVITY_RD / GLICKO_SCALE;
    phi.hypot(c_phi * months_gap.sqrt()).min(max_phi)
}

fn inflate_rd_for_inactivity(rd_raw: f64, last_game_date: &str, max_game_dt: Option<NaiveDateTime>) -> f64 {
    let Some(max_dt) = max_game_dt else {
        return rd_raw.min(MAX_INACTIVITY_RD);
    };
    let Some(last_dt) = parse_utc_datetime(last_game_date) else {
        return rd_raw.min(MAX_INACTIVITY_RD);
    };
    let days_inactive = max_dt.signed_duration_since(last_dt).num_seconds().max(0) as f64 / 86_400.0;
    let months_inactive = days_inactive / DAYS_PER_MONTH;
    rd_raw.hypot(12.0 * months_inactive.sqrt()).min(MAX_INACTIVITY_RD)
}

pub fn compute_team_ratings(conn: &Connection) -> rusqlite::Result<Vec<TeamRatingRow>> {
    let updated_at = Utc::now().format("%Y-%m-%d %H:%M:%S").to_string();
    compute_team_ratings_from_queries(
        conn,
        "SELECT date_utc, league, blue_team, blue_team_norm, red_team, red_team_norm,
                winner_side, gold_diff_at_15_blue
         FROM games
         ORDER BY date_utc ASC, game_id ASC",
        "SELECT t.team_norm, t.won, t.gold_diff_at_15, t.gold_diff_at_10,
                t.xp_diff_at_15, t.cs_diff_at_15, t.first_herald, t.void_grubs,
                t.turret_plates, t.inhibitors,
                CASE WHEN t.side = 'blue' THEN g.red_inhibitors ELSE g.blue_inhibitors END,
                t.elemental_drakes, t.elders
         FROM games g
         JOIN team_game_stats t ON t.game_id = g.game_id
         ORDER BY g.date_utc DESC, g.game_id DESC",
        &updated_at,
    )
}

pub fn compute_team_ratings_for_staging(
    conn: &Connection,
    has_live: bool,
    excluded_csv: &str,
    updated_at: &str,
) -> rusqlite::Result<Vec<TeamRatingRow>> {
    let games_sql = if has_live {
        format!(
            "SELECT date_utc, league, blue_team, blue_team_norm, red_team, red_team_norm,
                    winner_side, gold_diff_at_15_blue
             FROM (
                 SELECT game_id, date_utc, league, blue_team, blue_team_norm,
                        red_team, red_team_norm, winner_side, gold_diff_at_15_blue
                 FROM main.games
                 UNION ALL
                 SELECT g.game_id, g.date_utc, g.league, g.blue_team, g.blue_team_norm,
                        g.red_team, g.red_team_norm, g.winner_side, g.gold_diff_at_15_blue
                 FROM live_db.games g
                 WHERE g.source_year NOT IN ({excluded_csv})
                   AND NOT EXISTS (SELECT 1 FROM main.games sg WHERE sg.game_id = g.game_id)
             )
             ORDER BY date_utc ASC, game_id ASC"
        )
    } else {
        "SELECT date_utc, league, blue_team, blue_team_norm, red_team, red_team_norm,
                winner_side, gold_diff_at_15_blue
         FROM main.games
         ORDER BY date_utc ASC, game_id ASC"
            .to_string()
    };

    let stats_sql = if has_live {
        format!(
            "SELECT team_norm, won, gold_diff_at_15, gold_diff_at_10,
                    xp_diff_at_15, cs_diff_at_15, first_herald, void_grubs,
                    turret_plates, inhibitors, opp_inhibitors, elemental_drakes, elders
             FROM (
                 SELECT g.date_utc, g.game_id, t.team_norm, t.won,
                        t.gold_diff_at_15, t.gold_diff_at_10, t.xp_diff_at_15, t.cs_diff_at_15,
                        t.first_herald, t.void_grubs, t.turret_plates, t.inhibitors,
                        CASE WHEN t.side = 'blue' THEN g.red_inhibitors ELSE g.blue_inhibitors END AS opp_inhibitors,
                        t.elemental_drakes, t.elders
                 FROM main.games g
                 JOIN main.team_game_stats t ON t.game_id = g.game_id
                 UNION ALL
                 SELECT g.date_utc, g.game_id, t.team_norm, t.won,
                        t.gold_diff_at_15, t.gold_diff_at_10, t.xp_diff_at_15, t.cs_diff_at_15,
                        t.first_herald, t.void_grubs, t.turret_plates, t.inhibitors,
                        CASE WHEN t.side = 'blue' THEN g.red_inhibitors ELSE g.blue_inhibitors END AS opp_inhibitors,
                        t.elemental_drakes, t.elders
                 FROM live_db.games g
                 JOIN live_db.team_game_stats t ON t.game_id = g.game_id
                 WHERE g.source_year NOT IN ({excluded_csv})
                   AND NOT EXISTS (SELECT 1 FROM main.games sg WHERE sg.game_id = g.game_id)
             )
             ORDER BY date_utc DESC, game_id DESC"
        )
    } else {
        "SELECT t.team_norm, t.won, t.gold_diff_at_15, t.gold_diff_at_10,
                t.xp_diff_at_15, t.cs_diff_at_15, t.first_herald, t.void_grubs,
                t.turret_plates, t.inhibitors,
                CASE WHEN t.side = 'blue' THEN g.red_inhibitors ELSE g.blue_inhibitors END,
                t.elemental_drakes, t.elders
         FROM main.games g
         JOIN main.team_game_stats t ON t.game_id = g.game_id
         ORDER BY g.date_utc DESC, g.game_id DESC"
            .to_string()
    };

    compute_team_ratings_from_queries(conn, &games_sql, &stats_sql, updated_at)
}

fn compute_team_ratings_from_queries(
    conn: &Connection,
    games_sql: &str,
    stats_sql: &str,
    updated_at: &str,
) -> rusqlite::Result<Vec<TeamRatingRow>> {
    let mut teams: HashMap<String, TeamRatingState> = HashMap::new();
    let mut max_date_utc = String::new();

    // Pass 1: chronological Glicko-2 stream over games
    {
        let mut stmt = conn.prepare(games_sql)?;
        let mut rows = stmt.query([])?;
        while let Some(r) = rows.next()? {
            let date_utc: String = r.get(0)?;
            let league: String = r.get(1)?;
            let blue_team: String = r.get(2)?;
            let blue_norm: String = r.get(3)?;
            let red_team: String = r.get(4)?;
            let red_norm: String = r.get(5)?;
            let winner_side: String = r.get(6)?;
            let gd15_blue: Option<i64> = r.get(7)?;

            if blue_norm.is_empty() || red_norm.is_empty() || blue_norm == red_norm {
                continue;
            }
            let won_blue = match winner_side.as_str() {
                "blue" => 1.0,
                "red" => 0.0,
                _ => continue,
            };
            let won_red = 1.0 - won_blue;

            if date_utc > max_date_utc {
                max_date_utc = date_utc.clone();
            }

            let cur_dt = parse_utc_datetime(&date_utc);
            let (b_mu, b_phi, b_sigma) = {
                let st = teams
                    .entry(blue_norm.clone())
                    .or_insert_with(|| TeamRatingState::new(blue_team.clone()));
                let phi = inflate_phi_for_gap(st.phi, st.games_rated, &st.last_game_date, cur_dt);
                (st.mu, phi, st.sigma)
            };
            let (r_mu, r_phi, r_sigma) = {
                let st = teams
                    .entry(red_norm.clone())
                    .or_insert_with(|| TeamRatingState::new(red_team.clone()));
                let phi = inflate_phi_for_gap(st.phi, st.games_rated, &st.last_game_date, cur_dt);
                (st.mu, phi, st.sigma)
            };

            let weight = if is_international_bridge_league(&league) {
                INTERNATIONAL_BRIDGE_WEIGHT
            } else {
                1.0
            };
            let s_blue = effective_score(won_blue, gd15_blue);
            let s_red = effective_score(won_red, gd15_blue.map(|v| -v));

            let (b_mu_new, b_phi_new, b_sigma_new) =
                glicko2_step(b_mu, b_phi, b_sigma, r_mu, r_phi, s_blue, weight);
            let (r_mu_new, r_phi_new, r_sigma_new) =
                glicko2_step(r_mu, r_phi, r_sigma, b_mu, b_phi, s_red, weight);

            if let Some(st) = teams.get_mut(&blue_norm) {
                st.mu = b_mu_new;
                st.phi = b_phi_new;
                st.sigma = b_sigma_new;
                st.games_rated += 1;
                if date_utc >= st.last_game_date {
                    st.last_game_date = date_utc.clone();
                    if !blue_team.is_empty() {
                        st.team_name = blue_team;
                    }
                }
            }
            if let Some(st) = teams.get_mut(&red_norm) {
                st.mu = r_mu_new;
                st.phi = r_phi_new;
                st.sigma = r_sigma_new;
                st.games_rated += 1;
                if date_utc >= st.last_game_date {
                    st.last_game_date = date_utc;
                    if !red_team.is_empty() {
                        st.team_name = red_team;
                    }
                }
            }
        }
    }

    if teams.is_empty() {
        return Ok(Vec::new());
    }

    // Pass 2: reverse-chronological recent-40 streaming stats pass (O(teams) RAM)
    {
        let mut stmt = conn.prepare(stats_sql)?;
        let mut rows = stmt.query([])?;
        while let Some(r) = rows.next()? {
            let team_norm: String = r.get(0)?;
            let Some(st) = teams.get_mut(&team_norm) else {
                continue;
            };
            if st.recent_games_seen >= RECENT_STATS_WINDOW {
                continue;
            }
            st.recent_games_seen += 1;

            let won: i64 = r.get(1)?;
            let gd15: Option<i64> = r.get(2)?;
            let gd10: Option<i64> = r.get(3)?;
            let xpd15: Option<i64> = r.get(4)?;
            let csd15: Option<i64> = r.get(5)?;
            let first_herald: Option<i64> = r.get(6)?;
            let void_grubs: Option<i64> = r.get(7)?;
            let turret_plates: Option<i64> = r.get(8)?;
            let inhibitors_for: Option<i64> = r.get(9)?;
            let inhibitors_against: Option<i64> = r.get(10)?;
            let elemental_drakes: Option<i64> = r.get(11)?;
            let elders: Option<i64> = r.get(12)?;

            if let Some(g15) = gd15 {
                if g15 > 0 {
                    st.ahead_15_games += 1;
                    if won != 0 {
                        st.ahead_15_wins += 1;
                    }
                } else if g15 < 0 {
                    st.behind_15_games += 1;
                    if won != 0 {
                        st.behind_15_wins += 1;
                    }
                }
            }

            st.gd15.observe_i64(gd15);
            st.gd10.observe_i64(gd10);
            st.xpd15.observe_i64(xpd15);
            st.csd15.observe_i64(csd15);
            st.first_herald.observe_i64(first_herald);
            st.void_grubs.observe_i64(void_grubs);
            st.turret_plates.observe_i64(turret_plates);
            st.inhibitors_for.observe_i64(inhibitors_for);
            st.inhibitors_against.observe_i64(inhibitors_against);
            st.elemental_drakes.observe_i64(elemental_drakes);
            st.elders.observe_i64(elders);
        }
    }

    let max_dt = parse_utc_datetime(&max_date_utc);
    let mut out: Vec<TeamRatingRow> = teams
        .into_iter()
        .map(|(team_norm, st)| {
            let global_elo = GLICKO_MU0 + GLICKO_SCALE * st.mu;
            let rd_raw = GLICKO_SCALE * st.phi;
            let global_rd = inflate_rd_for_inactivity(rd_raw, &st.last_game_date, max_dt);
            let win_rate_ahead_15 = if st.ahead_15_games > 0 {
                Some(st.ahead_15_wins as f64 / st.ahead_15_games as f64)
            } else {
                None
            };
            let comeback_rate_behind_15 = if st.behind_15_games > 0 {
                Some(st.behind_15_wins as f64 / st.behind_15_games as f64)
            } else {
                None
            };

            TeamRatingRow {
                team_norm,
                team_name: st.team_name,
                global_elo,
                global_rd,
                global_vol: st.sigma,
                games_rated: st.games_rated,
                last_game_date: st.last_game_date,
                win_rate_ahead_15,
                comeback_rate_behind_15,
                ahead_15_games: st.ahead_15_games,
                behind_15_games: st.behind_15_games,
                avg_gd15: st.gd15.mean(),
                avg_gd10: st.gd10.mean(),
                avg_xpd15: st.xpd15.mean(),
                avg_csd15: st.csd15.mean(),
                first_herald_rate: st.first_herald.mean(),
                avg_void_grubs: st.void_grubs.mean(),
                avg_turret_plates: st.turret_plates.mean(),
                avg_inhibitors_for: st.inhibitors_for.mean(),
                avg_inhibitors_against: st.inhibitors_against.mean(),
                avg_elemental_drakes: st.elemental_drakes.mean(),
                avg_elders: st.elders.mean(),
                updated_at: updated_at.to_string(),
            }
        })
        .collect();

    out.sort_by(|a, b| a.team_norm.cmp(&b.team_norm));
    Ok(out)
}

pub fn replace_team_ratings(conn: &Connection, rows: &[TeamRatingRow]) -> rusqlite::Result<()> {
    conn.execute("DELETE FROM main.team_ratings", [])?;
    let mut ins = conn.prepare(
        "INSERT INTO main.team_ratings (
            team_norm, team_name, global_elo, global_rd, global_vol,
            games_rated, last_game_date, win_rate_ahead_15, comeback_rate_behind_15,
            ahead_15_games, behind_15_games, avg_gd15, avg_gd10, avg_xpd15, avg_csd15,
            first_herald_rate, avg_void_grubs, avg_turret_plates,
            avg_inhibitors_for, avg_inhibitors_against, avg_elemental_drakes, avg_elders,
            updated_at
        ) VALUES (
            ?1, ?2, ?3, ?4, ?5,
            ?6, ?7, ?8, ?9,
            ?10, ?11, ?12, ?13, ?14, ?15,
            ?16, ?17, ?18,
            ?19, ?20, ?21, ?22,
            ?23
        )",
    )?;
    for row in rows {
        ins.execute(params![
            row.team_norm,
            row.team_name,
            row.global_elo,
            row.global_rd,
            row.global_vol,
            row.games_rated,
            row.last_game_date,
            row.win_rate_ahead_15,
            row.comeback_rate_behind_15,
            row.ahead_15_games,
            row.behind_15_games,
            row.avg_gd15,
            row.avg_gd10,
            row.avg_xpd15,
            row.avg_csd15,
            row.first_herald_rate,
            row.avg_void_grubs,
            row.avg_turret_plates,
            row.avg_inhibitors_for,
            row.avg_inhibitors_against,
            row.avg_elemental_drakes,
            row.avg_elders,
            row.updated_at,
        ])?;
    }
    Ok(())
}
