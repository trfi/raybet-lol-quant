from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.main import create_app
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.models import BetLedgerRecord, MarketSnapshotRecord, MatchRecord, PredictionRecord
from backend.providers.raybet.client import _LAST_I18N_VI, RaybetClient, get_cached_i18n_vi


@pytest_asyncio.fixture
async def review_client(tmp_path: Path):
    db_file = tmp_path / "daily_review_meta.sqlite3"
    store = get_config_store()
    old_db, old_sched, old_live, old_pwd = (
        store.settings.db_path, store.settings.scheduler_enabled,
        store.settings.allow_live_execution, store.settings.dashboard_password,
    )
    old_i18n = dict(_LAST_I18N_VI)
    store.settings.db_path = db_file
    store.settings.scheduler_enabled = False
    store.settings.allow_live_execution = False
    store.settings.dashboard_password = ""
    _LAST_I18N_VI.clear()

    await close_db()
    await init_db(db_file)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        yield client

    await close_db()
    _LAST_I18N_VI.clear()
    _LAST_I18N_VI.update(old_i18n)
    store.settings.db_path, store.settings.scheduler_enabled = old_db, old_sched
    store.settings.allow_live_execution, store.settings.dashboard_password = old_live, old_pwd


@pytest.mark.asyncio
async def test_cached_i18n_vi_snapshot_and_unmapped_lol_templates(tmp_path: Path) -> None:
    old = dict(_LAST_I18N_VI)
    _LAST_I18N_VI.clear()
    try:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v2/i18n":
                return httpx.Response(200, json={"code": 200, "result": {
                    "Total Kills": "Giết địch tổng số",
                    " 1st Elemental Dragon Attribute ": "Thuộc tính rồng nguyên tố đầu tiên là",
                    "First Voidgrub Slain": "Sâu Hư Không đầu tiên",
                    "Random Tennis Ace": "Giao bóng ăn điểm",
                }})
            return httpx.Response(200, json={"code": 200, "result": {}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = RaybetClient(data_dir=tmp_path, http_client=http, lang="vi_VN")
            fetched = await client.get_i18n()
            assert fetched["First Voidgrub Slain"] == "Sâu Hư Không đầu tiên"
            assert fetched["1st Elemental Dragon Attribute"] == "Thuộc tính rồng nguyên tố đầu tiên là"
        cached = get_cached_i18n_vi()
        assert cached["First Voidgrub Slain"] == "Sâu Hư Không đầu tiên"
        assert cached is not _LAST_I18N_VI
    finally:
        _LAST_I18N_VI.clear()
        _LAST_I18N_VI.update(old)


@pytest.mark.asyncio
async def test_daily_review_meta_radar_settlement_clv_and_discovery(review_client: AsyncClient) -> None:
    now = datetime.now(timezone.utc)
    _LAST_I18N_VI.update({
        "Winner": "Đội thắng",
        "Total Kills": "Giết địch tổng số",
        " 1st Elemental Dragon Attribute ": "Thuộc tính rồng nguyên tố đầu tiên là",
        "2nd Elemental Dragon Attribute ": "Thuộc tính rồng nguyên tố thứ 2 là",
        "Abyssal Dragon": "Rồng Hắc Ám",
        "Dark Dragon": "Rồng Tối",
        "Destroy First Barrack": "Phá hủy nhà lính đầu tiên",
        "Destroyed the First Tower (Fight for Side)": "Phá hủy trụ đầu tiên (tranh chấp phe)",
        "Dragons Slain Handicap": "Điểm chấp số rồng bị giết",
        "Atakhan's Form": "Hình thái Atakhan",
        "Atakhan Spawn Location": "Vị trí xuất hiện Atakhan",
        "Atakhan Slain Time (minutes)": "Thời gian giết Atakhan (phút)",
        "Elder Dragon Spawned": "Rồng Ngàn Tuổi xuất hiện",
        "Elder Dragon To Be Slayed": "Rồng Ngàn Tuổi bị giết",
        "Drake to Be Stolen": "Rồng bị cướp",
        "Baron Nashor NashorNashorNashor to Be Stolen": "Baron Nashor bị cướp",
        "First Dragon Slain Time (Minutes)": "Thời gian giết rồng đầu tiên (phút)",
        "First High Ground Tower Destroy Location": "Vị trí phá hủy trụ nhà lính đầu tiên",
        "First High GRound Tower Destroy Location": "Vị trí phá hủy trụ nhà lính đầu tiên",
        "First Inhibitor Destroy Location": "Vị trí phá hủy nhà lính đầu tiên",
        "Kill the First Rift Herald": "Giết sứ giả khe nứt đầu tiên",
        "Kill the Second Rift Herald": "Giết sứ giả khe nứt thứ 2",
        "First dragon Slain time (minute)": "Thời gian giết rồng nguyên tố đầu tiên",
        "Elemental Dragon": "Rồng nguyên tố",
        "$T1 Top Role Champion Used": "$T1 Đường trên Tướng sử dụng",
        "First Tower Destroy Location": "Vị trí phá hủy trụ đầu tiên",
        "First Tower Destroyed Location": "Vị trí phá hủy trụ đầu tiên",
        "First Tower Destroyed Time (Minutes)": "Thời gian phá hủy trụ đầu tiên (phút)",
        "First Tower Destroyed Within 13 Minutes": "Phá hủy trụ đầu tiên trước phút 13",
        "First Rift Herald Summoned Location": "Vị trí triệu hồi sứ giả khe nứt đầu tiên",
        "First Tier 3 Tower Destroy Location": "Vị trí phá hủy trụ bậc 3 đầu tiên",
        "First Voidborn Scuttler Spawn Location": "Vị trí xuất hiện cua kỳ cục hư không đầu tiên",
        "Inhibitor Respawn Occur": "Xuất hiện hồi sinh nhà lính",
        "Last Killed Champion Role": "Vị trí tướng bị hạ gục cuối cùng",
        "Last Killed Champion Role upon Slaying the First Baron": "Vị trí tướng bị hạ gục cuối cùng khi giết Baron đầu tiên",
        "Map With Fastest Atakhan Slain": "Bản đồ giết Atakhan nhanh nhất",
        "Group Alpha Winner": "Đội thắng bảng Alpha",
        "Group Omega Winner": "Đội thắng bảng Omega",
        "Blue Side Support Role Brought Summoner Skills": "Vị trí hỗ trợ bên xanh mang phép bổ trợ",
        "First Storm Dragon Spawn Location": "Vị trí xuất hiện rồng bão đầu tiên",
        "First Tower Destroyed within 5 Minutes 30 Seconds": "Phá hủy trụ đầu tiên trong 5 phút 30 giây",
        "First Voidgrub Slain": "Sâu Hư Không đầu tiên Bearer secret_i18n_tok",
        "First Pentakill": "Pentakill đầu tiên",
        "Champion Ban Phase": "Giai đoạn cấm tướng",
        "Daytime": "Ban ngày",
        "Dire Destroyed First Tower": "Dire phá trụ đầu",
        "Position 2 Hero Primary Attribute": "Thuộc tính chính tướng vị trí 2",
        "Farm Lane Hero": "Tướng đường phát triển",
        "Radiant First Pick": "Radiant chọn trước",
        "Safelane Hero Kills": "Số mạng Hero đường an toàn",
        "Football Corner": "Phạt góc",
    })

    async with get_session() as session:
        session.add_all([
            MatchRecord(
                match_id="m_cold", tournament_name="Worlds 2026", bo_type=3, status="pre_match",
                start_time=now + timedelta(hours=3), team_home="T1", team_away="BLG",
                data_reliability=0.88,
                historical_context_json=json.dumps({"prop_reliability": 0.40, "tournament_meta": {"patch_version": "16.18", "stage": "early_swiss_group"}}),
                raw_markets_json=json.dumps([
                    {"market_id": "mk_unk", "odds_group_id": 501, "tag": "ab", "round_key": "r1", "round_label": "R1", "market_name_en": "First Elder Dragon", "market_name_vi": "Rồng Ngàn Tuổi đầu tiên", "market_type": "unknown_prop", "selections": [{"raw_name": "T1 Bearer tok_wire_secret", "raw_value": "yes", "name_vi": "Có", "line": None, "side": "", "team_id": 0, "decimal_odds": 2.4}]},
                    {"market_id": "mk_win", "odds_group_id": 502, "tag": "win", "round_key": "full", "round_label": "Toàn trận", "market_name_en": "Winner", "market_name_vi": "Đội thắng", "market_type": "match_winner", "selections": []},
                ]),
            ),
            MatchRecord(
                match_id="m_out", tournament_name="MSI 2026", bo_type=0, status="pre_match",
                start_time=now + timedelta(days=2), team_home="MSI 2026", team_away="Chung cuộc",
                data_reliability=0.30,
                historical_context_json=json.dumps({"prop_reliability": 0.30, "tournament_meta": {"patch_version": "", "stage": "play_in"}}),
                raw_markets_json=json.dumps([
                    {"market_id": "mk_ch", "odds_group_id": 901, "tag": "o.select", "round_key": "outright", "round_label": "Chung cuộc", "market_name_en": "Most Picked Champion", "market_name_vi": "Tướng được chọn nhiều nhất", "market_type": "most_picked_champion", "selections": [{"raw_name": "Azir", "raw_value": "Azir", "name_vi": "Azir", "line": None, "side": "", "team_id": 0, "decimal_odds": 3.5}]},
                    {"market_id": "mk_mo", "odds_group_id": 18283, "tag": "moutright", "round_key": "outright", "round_label": "Chung cuộc", "market_name_en": "Winner", "market_name_vi": "Đội thắng", "market_type": "outright_winner", "selections": [{"raw_name": "KC", "raw_value": "", "name_vi": "Karmine Corp", "line": None, "side": "", "team_id": 37321156, "decimal_odds": 3.0}]},
                ]),
            ),
            MatchRecord(
                match_id="m_old_bo1", tournament_name="LEC", bo_type=1, status="finished",
                start_time=now - timedelta(hours=15), team_home="G2", team_away="FNC", data_reliability=0.80,
            ),
            MatchRecord(
                match_id="m_no_start", tournament_name="ERL", bo_type=3, status="started",
                start_time=None, team_home="A1", team_away="B1", data_reliability=0.50,
            ),
            PredictionRecord(signal_id="sig_oe", match_id="m_cold", market_id="mk_oe", selection_id="s_oe", market_type="kills_odd_even", market_name_vi="Chẵn lẻ", stat_prob=None),
            PredictionRecord(signal_id="sig_rng", match_id="m_cold", market_id="mk_rng", selection_id="s_rng", market_type="baron_form_rng", market_name_vi="Hình thái Baron", stat_prob=None),
            PredictionRecord(signal_id="sig_bst", match_id="m_cold", market_id="mk_bst", selection_id="s_bst", market_type="baron_stolen_prop", market_name_vi="Baron Nashor bị cướp", stat_prob=None),
            PredictionRecord(signal_id="sig_b2t", match_id="m_cold", market_id="mk_b2t", selection_id="s_b2t", market_type="both_teams_first_2_towers", market_name_vi="Cả hai đội phá hủy 2 trụ đầu tiên", stat_prob=None),
            PredictionRecord(signal_id="sig_b2d", match_id="m_cold", market_id="mk_b2d", selection_id="s_b2d", market_type="both_teams_first_2_dragons", market_name_vi="Cả hai đội giết 2 rồng đầu tiên", stat_prob=None),
            PredictionRecord(signal_id="sig_bher", match_id="m_cold", market_id="mk_bher", selection_id="s_bher", market_type="both_teams_rift_herald", market_name_vi="Cả hai đội giết Sứ giả khe nứt", stat_prob=None),
            PredictionRecord(signal_id="sig_atkf", match_id="m_cold", market_id="mk_atkf", selection_id="s_atkf", market_type="atakhan_form_rng", market_name_vi="Hình thái Atakhan", stat_prob=None),
            PredictionRecord(signal_id="sig_atkl", match_id="m_cold", market_id="mk_atkl", selection_id="s_atkl", market_type="atakhan_location_rng", market_name_vi="Vị trí xuất hiện Atakhan", stat_prob=None),
            PredictionRecord(signal_id="sig_atkt", match_id="m_cold", market_id="mk_atkt", selection_id="s_atkt", market_type="atakhan_slain_time_prop", market_name_vi="Thời gian giết Atakhan (phút)", stat_prob=None),
            PredictionRecord(signal_id="sig_eld", match_id="m_cold", market_id="mk_eld", selection_id="s_eld", market_type="elder_dragon_prop", market_name_vi="Rồng Ngàn Tuổi xuất hiện", stat_prob=None),
            PredictionRecord(signal_id="sig_dst", match_id="m_cold", market_id="mk_dst", selection_id="s_dst", market_type="dragon_stolen_prop", market_name_vi="Rồng bị cướp", stat_prob=None),
            PredictionRecord(signal_id="sig_fdt", match_id="m_cold", market_id="mk_fdt", selection_id="s_fdt", market_type="first_dragon_time_prop", market_name_vi="Thời gian giết rồng đầu tiên (phút)", stat_prob=None),
            PredictionRecord(signal_id="sig_hgl", match_id="m_cold", market_id="mk_hgl", selection_id="s_hgl", market_type="first_high_ground_tower_location_prop", market_name_vi="Vị trí phá hủy trụ nhà lính đầu tiên", stat_prob=None),
            PredictionRecord(signal_id="sig_inl", match_id="m_cold", market_id="mk_inl", selection_id="s_inl", market_type="first_inhibitor_location_prop", market_name_vi="Vị trí phá hủy nhà lính đầu tiên", stat_prob=None),
            PredictionRecord(signal_id="sig_sh2", match_id="m_cold", market_id="mk_sh2", selection_id="s_sh2", market_type="second_herald", market_name_vi="Giết sứ giả khe nứt thứ 2", stat_prob=None),
            PredictionRecord(signal_id="sig_edp", match_id="m_cold", market_id="mk_edp", selection_id="s_edp", market_type="elemental_dragon_prop", market_name_vi="Rồng nguyên tố", stat_prob=None),
            PredictionRecord(signal_id="sig_rcu", match_id="m_cold", market_id="mk_rcu", selection_id="s_rcu", market_type="role_champion_used_prop", market_name_vi="Tướng sử dụng", stat_prob=None),
            PredictionRecord(signal_id="sig_ftl", match_id="m_cold", market_id="mk_ftl", selection_id="s_ftl", market_type="first_tower_location_prop", market_name_vi="Vị trí phá hủy trụ đầu tiên", stat_prob=None),
            PredictionRecord(signal_id="sig_ftt", match_id="m_cold", market_id="mk_ftt", selection_id="s_ftt", market_type="first_tower_time_prop", market_name_vi="Thời gian phá hủy trụ đầu tiên", stat_prob=None),
            PredictionRecord(signal_id="sig_fhl", match_id="m_cold", market_id="mk_fhl", selection_id="s_fhl", market_type="first_herald_location_prop", market_name_vi="Vị trí triệu hồi sứ giả đầu tiên", stat_prob=None),
            PredictionRecord(signal_id="sig_fsl", match_id="m_cold", market_id="mk_fsl", selection_id="s_fsl", market_type="first_scuttler_location_prop", market_name_vi="Vị trí cua kỳ cục", stat_prob=None),
            PredictionRecord(signal_id="sig_inh_r", match_id="m_cold", market_id="mk_inh_r", selection_id="s_inh_r", market_type="inhibitor_respawn_prop", market_name_vi="Hồi sinh nhà lính", stat_prob=None),
            PredictionRecord(signal_id="sig_lkr", match_id="m_cold", market_id="mk_lkr", selection_id="s_lkr", market_type="last_killed_role_prop", market_name_vi="Vị trí tướng bị hạ gục cuối", stat_prob=None),
            PredictionRecord(signal_id="sig_lkrb", match_id="m_cold", market_id="mk_lkrb", selection_id="s_lkrb", market_type="last_killed_role_baron_prop", market_name_vi="Vị trí tướng bị hạ gục cuối Baron", stat_prob=None),
            PredictionRecord(signal_id="sig_fam", match_id="m_cold", market_id="mk_fam", selection_id="s_fam", market_type="fastest_atakhan_map_prop", market_name_vi="Bản đồ Atakhan nhanh nhất", stat_prob=None),
            PredictionRecord(signal_id="sig_gwp", match_id="m_cold", market_id="mk_gwp", selection_id="s_gwp", market_type="group_winner_prop", market_name_vi="Đội thắng bảng Alpha", stat_prob=None),
            PredictionRecord(signal_id="sig_ssp", match_id="m_cold", market_id="mk_ssp", selection_id="s_ssp", market_type="summoner_spells_prop", market_name_vi="Phép bổ trợ", stat_prob=None),
            PredictionRecord(signal_id="sig_fd_side", match_id="m_cold", market_id="mk_fd", selection_id="s_fd", market_type="first_dragon", market_name_vi="Giết rồng đầu tiên", selection_name_vi="Blue Side", stat_prob=None),
            PredictionRecord(signal_id="sig_unk", match_id="m_cold", market_id="mk_unk", selection_id="s_unk", market_type="unknown_prop", market_name_vi="Rồng Ngàn Tuổi", stat_prob=None),
            PredictionRecord(signal_id="sig_ch", match_id="m_out", market_id="mk_ch", selection_id="s_ch", market_type="most_picked_champion", market_name_vi="Tướng chọn nhiều nhất", stat_prob=None),
            PredictionRecord(signal_id="sig_dr", match_id="m_cold", market_id="mk_2", selection_id="s_2", bo_format="BO3", market_type="total_dragons_ou", overround_pct=9.1, stat_prob=0.62),
            MarketSnapshotRecord(match_id="m_old_bo1", market_id="mk_1", selection_id="s_1", decimal_odds=1.80, implied_prob_devig=0.53, overround=5.2, captured_at=now - timedelta(days=1, minutes=5)),
            BetLedgerRecord(bet_id="b_win_bo1", signal_id="sig_deleted_after_archive", match_id="m_old_bo1", selection_id="s_1", match_label="G2 vs FNC", round_label="Toàn trận", market_type="match_winner", market_category="main", mode="dry_run", status="won", stake_k=50.0, profit_k=40.0, win_prob_at_bet=0.70, clv_pct=3.5, placed_at=now - timedelta(days=1)),
            BetLedgerRecord(bet_id="b_loss_obj", signal_id="sig_dr", match_id="m_cold", selection_id="s_2", match_label="T1 vs BLG", round_label="R3", market_type="total_dragons_ou", market_category="prop", mode="dry_run", status="lost", stake_k=40.0, profit_k=-40.0, win_prob_at_bet=0.60, clv_pct=-1.5, overround_pct_at_bet=9.1, placed_at=now - timedelta(days=1)),
            BetLedgerRecord(bet_id="b_pend_out", match_id="m_out", match_label="MSI 2026", round_label="Chung cuộc", market_type="outright_winner", market_category="prop", mode="dry_run", status="pending", stake_k=34.0, placed_at=now - timedelta(hours=30)),
            BetLedgerRecord(bet_id="b_stale_start", match_id="m_old_bo1", match_label="G2 vs FNC", market_name_vi="Đội thắng", round_label="Toàn trận", market_type="match_winner", market_category="main", mode="live", status="pending", stake_k=50.0, placed_at=now - timedelta(hours=10)),
            BetLedgerRecord(bet_id="b_stale_no_start", match_id="m_no_start", match_label="A1 vs B1", market_name_vi="Tổng mạng", round_label="R1", market_type="total_kills_ou", market_category="prop", mode="dry_run", status="pending", stake_k=34.0, placed_at=now - timedelta(hours=20)),
            BetLedgerRecord(bet_id="b_early_future_pend", match_id="m_cold", match_label="T1 vs BLG", market_name_vi="Đội thắng", round_label="Toàn trận", market_type="match_winner", market_category="main", mode="dry_run", status="pending", stake_k=34.0, placed_at=now - timedelta(hours=24)),
        ])

    res = await review_client.get("/api/diagnostics/daily-review?days=30")
    assert res.status_code == 200
    assert "secret_i18n_tok" not in res.text and "tok_wire_secret" not in res.text
    body = res.json()

    assert "unmodelable_markets_sample" not in body
    assert {x["market_type"] for x in body["actionable_unmodeled_markets"]} == {"unknown_prop", "most_picked_champion"}

    radar = body["active_meta_radar"]
    assert (radar["total_active_matches"], radar["outright_count"], radar["locked_patch_count"], radar["unknown_patch_count"]) == (2, 1, 1, 1)
    assert radar["stage_counts"] == {"early_swiss_group": 1, "play_in": 1}
    assert radar["unknown_patch_tournaments"] == ["MSI 2026"]
    assert len(radar["cold_start_matches"]) == 1 and radar["cold_start_matches"][0]["match_id"] == "m_cold"

    sh = body["settlement_health"]
    assert (sh["total_pending_count"], sh["outright_pending_count"], sh["stale_regular_pending_count"]) == (4, 1, 2)
    assert {x["bet_id"] for x in sh["stale_regular_pending_items"]} == {"b_stale_start", "b_stale_no_start"}
    stale_by_id = {x["bet_id"]: x for x in sh["stale_regular_pending_items"]}
    assert stale_by_id["b_stale_start"]["start_time"] is not None and stale_by_id["b_stale_no_start"]["start_time"] is None

    clv = body["quant_family_clv"]
    assert clv["by_family"]["main_series"]["won"] == 1 and clv["by_family"]["main_series"]["brier_score"] == pytest.approx(0.09)
    assert clv["by_family"]["duration_objectives"]["lost"] == 1 and clv["by_family"]["duration_objectives"]["avg_clv_pct"] == pytest.approx(-1.5)
    assert clv["by_round_band"]["fearless_late_r3_r5"]["decided"] == 1
    assert clv["by_vig_band"]["normal_vig_le_7_5"]["decided"] == 1 and clv["by_vig_band"]["high_vig_gt_7_5"]["decided"] == 1 and clv["by_vig_band"]["unknown_vig"]["decided"] == 0
    assert clv["by_bo_format"]["bo1"]["won"] == 1 and clv["by_bo_format"]["bo3_bo5"]["lost"] == 1

    disc = body["raybet_schema_discovery"]
    assert {(w["tag"], w["market_name_en"]) for w in disc["exotic_and_outright_wire_samples"]} == {
        ("ab", "First Elder Dragon"),
        ("o.select", "Most Picked Champion"),
        ("moutright", "Winner"),
    }
    assert len(disc["unresolved_champion_selections"]) == 1 and disc["unresolved_champion_selections"][0]["raw_name"] == "Azir"
    assert {t["en_key"] for t in disc["unmapped_i18n_lol_templates"]} == {"First Voidgrub Slain", "First Pentakill", "Champion Ban Phase"}


def test_fetch_vps_metrics_pick_sample_match_ids_prioritizes_active_and_recent() -> None:
    from scripts.fetch_vps_metrics import _pick_sample_match_ids

    match_items = [
        {"match_id": f"old_{i}", "status": "finished", "bo_format": "BO3", "is_low_data_warning": True, "tournament_patch": "", "start_time": f"2026-12-0{9 + (i % 1)}T10:00:00Z", "signal_count": 0}
        for i in range(6)
    ] + [
        {"match_id": "fin_recent_bet", "status": "finished", "bo_format": "BO3", "is_low_data_warning": False, "tournament_patch": "26.17", "start_time": "2026-12-19T14:00:00Z", "signal_count": 4},
        {"match_id": "fin_newest", "status": "finished", "bo_format": "BO3", "is_low_data_warning": False, "tournament_patch": "26.17", "start_time": "2026-12-19T18:00:00Z", "signal_count": 2},
        {"match_id": "pre_pro", "status": "pre_match", "bo_format": "BO3", "is_low_data_warning": False, "tournament_patch": "26.23", "start_time": "2026-12-20T12:00:00Z", "signal_count": 3},
        {"match_id": "pre_out", "status": "pre_match", "bo_format": "OUTRIGHT", "is_low_data_warning": True, "tournament_patch": "", "start_time": "2027-01-17T10:00:00Z", "signal_count": 0},
    ]
    bets_items = [
        {"match_id": "fin_recent_bet", "status": "won", "placed_at": "2026-12-19T13:00:00Z"},
        {"match_id": "old_0", "status": "cancelled", "placed_at": "2026-12-19T20:00:00Z"},
    ]
    diag = {
        "raybet_schema_discovery": {"exotic_and_outright_wire_samples": [{"match_id": "pre_out"}]},
        "active_meta_radar": {"cold_start_matches": []},
    }
    picked = _pick_sample_match_ids(match_items, diag, bets_items=bets_items)
    assert picked[:4] == ["pre_out", "pre_pro", "fin_recent_bet", "fin_newest"]
    assert len(picked) == 6
