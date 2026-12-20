"""API and safety unit tests for FastAPI backend, SQLite WAL DB, and Dry-Run enforcement."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.main import create_app
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.repository import replace_match_predictions, upsert_match


@pytest_asyncio.fixture
async def api_client(tmp_path: Path):
    from backend.proxy_pool import get_proxy_pool

    db_file = tmp_path / "test_raybet.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_sched = store.settings.scheduler_enabled
    old_resume = store.settings.scheduler_resume_at
    old_before_match_enabled = store.settings.scheduler_auto_resume_before_match_enabled
    old_before_match_hours = store.settings.scheduler_auto_resume_before_match_hours
    old_no_match_pause_enabled = store.settings.scheduler_auto_pause_no_match_enabled
    old_no_match_pause_hours = store.settings.scheduler_auto_pause_no_match_hours
    old_live = store.settings.allow_live_execution
    old_proxy_url = store.settings.proxy_url
    old_proxy_urls = list(store.settings.proxy_urls)
    old_proxy_enabled = store.settings.proxy_enabled
    old_scan_interval = store.settings.scan_interval_minutes
    old_fb_enabled = store.settings.llm_fallback_enabled
    old_fb_model = store.settings.llm_fallback_model
    old_llm_model = store.settings.llm_model

    store.settings.db_path = db_file
    store.settings.scheduler_enabled = False
    store.settings.scheduler_resume_at = ""
    store.settings.scheduler_auto_resume_before_match_enabled = False
    store.settings.scheduler_auto_resume_before_match_hours = 3.0
    store.settings.scheduler_auto_pause_no_match_enabled = False
    store.settings.scheduler_auto_pause_no_match_hours = 12.0
    store.settings.allow_live_execution = False
    store.settings.proxy_url = ""
    store.settings.proxy_urls = []
    store.settings.proxy_enabled = False
    get_proxy_pool().sync_proxies([])
    get_proxy_pool().reset()

    await close_db()
    await init_db(db_file)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

    await close_db()
    store.settings.db_path = old_db
    store.settings.scheduler_enabled = old_sched
    store.settings.scheduler_resume_at = old_resume
    store.settings.scheduler_auto_resume_before_match_enabled = old_before_match_enabled
    store.settings.scheduler_auto_resume_before_match_hours = old_before_match_hours
    store.settings.scheduler_auto_pause_no_match_enabled = old_no_match_pause_enabled
    store.settings.scheduler_auto_pause_no_match_hours = old_no_match_pause_hours
    store.settings.allow_live_execution = old_live
    store.settings.proxy_url = old_proxy_url
    store.settings.proxy_urls = old_proxy_urls
    store.settings.proxy_enabled = old_proxy_enabled
    store.settings.scan_interval_minutes = old_scan_interval
    store.settings.llm_fallback_enabled = old_fb_enabled
    store.settings.llm_fallback_model = old_fb_model
    store.settings.llm_model = old_llm_model
    get_proxy_pool().sync_proxies([])
    get_proxy_pool().reset()


async def _seed_sample_match() -> None:
    now = datetime.now(timezone.utc)
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_test_1",
                "tournament_name": "LCK Cup",
                "bo_type": 3,
                "status": "pre_match",
                "start_time": now,
                "team_home": "T1",
                "team_away": "GEN",
                "market_count": 2,
                "data_reliability": 0.88,
                "is_showmatch_or_thin": False,
                "raw_markets": [
                    {
                        "market_id": "mkt_1",
                        "market_type": "total_kills_ou",
                        "market_category": "prop",
                        "round_label": "R1",
                        "market_name_vi": "Giết địch tổng số",
                        "overround_pct": 6.1,
                        "selections": [
                            {"selection_id": "sel_u275", "name_vi": "<27.5", "line": 27.5, "decimal_odds": 1.72, "min_stake_k": 10.0, "max_stake_k": 500.0},
                            {"selection_id": "sel_o275", "name_vi": ">27.5", "line": 27.5, "decimal_odds": 2.08, "min_stake_k": 10.0, "max_stake_k": 500.0},
                        ],
                    }
                ],
                "historical_context": {
                    "data_reliability": 0.58,
                    "sample_games_a": 30,
                    "sample_games_b": 32,
                    "team_a": {"canonical_name": "T1", "elo": 1680, "recent_win_rate": 0.7},
                    "team_b": {"canonical_name": "Gen.G", "elo": 1710, "recent_win_rate": 0.75},
                },
            },
        )
        await replace_match_predictions(
            session,
            "m_test_1",
            [
                {
                    "signal_id": "sig_m_test_1_sel_u275",
                    "market_id": "mkt_1",
                    "selection_id": "sel_u275",
                    "tournament": "LCK Cup",
                    "bo_format": "BO3",
                    "team_a": "T1",
                    "team_b": "GEN",
                    "round_label": "R1",
                    "market_name_vi": "Giết địch tổng số",
                    "market_category": "prop",
                    "market_type": "total_kills_ou",
                    "selection_name_vi": "<27.5",
                    "line": 27.5,
                    "decimal_odds": 1.72,
                    "implied_prob_raw": 0.5814,
                    "implied_prob_devig": 0.547,
                    "overround_pct": 6.1,
                    "stat_prob": 0.67,
                    "jev_prob": 0.69,
                    "llm_prob": 0.68,
                    "win_prob": 0.682,
                    "edge_pct": 13.5,
                    "ev_pct": 17.3,
                    "data_reliability": 0.88,
                    "kelly_stake_k": 34.0,
                    "min_stake_k": 10.0,
                    "max_stake_k": 500.0,
                    "tier": "S",
                    "reasoning_vi": "Hai đội đánh kiểm soát mục tiêu tốt, ít giao tranh sớm.",
                    "warnings": [],
                    "start_time": now,
                },
                {
                    "signal_id": "sig_m_test_1_sel_o275",
                    "market_id": "mkt_1",
                    "selection_id": "sel_o275",
                    "tournament": "LCK Cup",
                    "bo_format": "BO3",
                    "team_a": "T1",
                    "team_b": "GEN",
                    "round_label": "R1",
                    "market_name_vi": "Giết địch tổng số",
                    "market_category": "prop",
                    "market_type": "total_kills_ou",
                    "selection_name_vi": ">27.5",
                    "line": 27.5,
                    "decimal_odds": 2.08,
                    "implied_prob_raw": 0.4808,
                    "implied_prob_devig": 0.453,
                    "overround_pct": 6.1,
                    "stat_prob": 0.33,
                    "jev_prob": 0.31,
                    "llm_prob": 0.32,
                    "win_prob": 0.318,
                    "edge_pct": -13.5,
                    "ev_pct": -33.86,
                    "data_reliability": 0.88,
                    "kelly_stake_k": 0.0,
                    "min_stake_k": 10.0,
                    "max_stake_k": 500.0,
                    "tier": "SKIP",
                    "reasoning_vi": "Không có lợi thế thống kê.",
                    "warnings": [],
                    "start_time": now,
                },
            ],
        )


@pytest.mark.asyncio
async def test_system_status_and_no_secret_leak(api_client: AsyncClient) -> None:
    h = await api_client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"

    r = await api_client.get("/api/system/status")
    assert r.status_code == 200
    body = r.json()
    assert body["safety"]["dry_run_default"] is True
    assert body["safety"]["allow_live_execution"] is False
    raw_text = r.text
    assert "sk-clb-" not in raw_text
    assert "apikey_" not in raw_text
    from backend.config import load_raybet_credentials
    rb_creds = load_raybet_credentials()
    if rb_creds.password:
        assert rb_creds.password not in raw_text
    if rb_creds.user_token:
        assert rb_creds.user_token not in raw_text


@pytest.mark.asyncio
async def test_config_masks_proxy_password(api_client: AsyncClient) -> None:
    patch = await api_client.patch(
        "/api/config",
        json={"proxy_url": "http://user:supersecret@127.0.0.1:8080", "proxy_enabled": True, "scan_interval_minutes": 7},
    )
    assert patch.status_code == 200
    data = patch.json()
    assert "supersecret" not in data["proxy_url"]
    assert "****" in data["proxy_url"]
    assert data["scan_interval_minutes"] == 7


@pytest.mark.asyncio
async def test_signals_matches_and_dry_run_bet_flow(api_client: AsyncClient) -> None:
    await _seed_sample_match()

    sig_resp = await api_client.get("/api/signals", params={"min_win_prob": 0.60, "tiers": "S,A"})
    assert sig_resp.status_code == 200
    sigs = sig_resp.json()
    assert sigs["total"] == 1
    assert sigs["items"][0]["tier"] == "S"

    m_list = await api_client.get("/api/matches")
    assert m_list.status_code == 200
    assert len(m_list.json()["items"]) == 1

    m_resp = await api_client.get("/api/matches/m_test_1")
    assert m_resp.status_code == 200
    detail = m_resp.json()
    assert detail["match"]["match_id"] == "m_test_1"
    assert detail["match"]["data_reliability"] == pytest.approx(0.88, abs=0.001)
    assert detail["historical_stats"]["data_reliability"] == detail["match"]["data_reliability"]
    assert len(detail["rounds"]) == 1

    # Preview bet
    prev = await api_client.post(
        "/api/bets/preview",
        json={
            "match_id": "m_test_1",
            "market_id": "mkt_1",
            "selection_id": "sel_u275",
            "expected_odds": 1.72,
            "stake_k": 34.0,
            "signal_id": "sig_m_test_1_sel_u275",
        },
    )
    assert prev.status_code == 200
    assert prev.json()["can_place"] is True

    # Live bet blocked by default
    live_try = await api_client.post(
        "/api/bets/place",
        json={
            "match_id": "m_test_1",
            "market_id": "mkt_1",
            "selection_id": "sel_u275",
            "signal_id": "sig_m_test_1_sel_u275",
            "stake_k": 34.0,
            "expected_odds": 1.72,
            "mode": "live",
            "dry_run": False,
            "confirm_live": True,
        },
    )
    assert live_try.status_code == 403

    # Odds drift rejection (409)
    drift_try = await api_client.post(
        "/api/bets/place",
        json={
            "match_id": "m_test_1",
            "market_id": "mkt_1",
            "selection_id": "sel_u275",
            "signal_id": "sig_m_test_1_sel_u275",
            "stake_k": 34.0,
            "expected_odds": 2.20,
            "max_odds_drift_pct": 3.0,
            "mode": "dry_run",
            "dry_run": True,
            "confirm_live": False,
        },
    )
    assert drift_try.status_code == 409

    # Valid Dry-Run bet placement
    dry_ok = await api_client.post(
        "/api/bets/place",
        json={
            "match_id": "m_test_1",
            "market_id": "mkt_1",
            "selection_id": "sel_u275",
            "signal_id": "sig_m_test_1_sel_u275",
            "stake_k": 34.0,
            "expected_odds": 1.72,
            "mode": "dry_run",
            "dry_run": True,
            "confirm_live": False,
        },
    )
    assert dry_ok.status_code == 200
    placed = dry_ok.json()
    assert placed["mode"] == "dry_run"
    assert placed["status"] == "placed_dry_run"

    # Placing a Dry-Run bet without signal_id (e.g. SKIP selection from Tab 2) resolves PredictionRecord
    skip_bet = await api_client.post(
        "/api/bets/place",
        json={
            "match_id": "m_test_1",
            "market_id": "mkt_1",
            "selection_id": "sel_o275",
            "signal_id": None,
            "stake_k": 34.0,
            "expected_odds": 2.08,
            "mode": "dry_run",
            "dry_run": True,
            "confirm_live": False,
        },
    )
    assert skip_bet.status_code == 200
    assert skip_bet.json()["win_prob_at_bet"] == pytest.approx(0.318, abs=0.001)

    # Ledger lists placed dry-run bets & settles cleanly
    ledger = await api_client.get("/api/bets", params={"mode": "dry_run"})
    assert ledger.status_code == 200
    assert ledger.json()["summary"]["total_bets"] == 2
    assert ledger.json()["summary"]["pending_bets"] == 2
    skip_item = next(x for x in ledger.json()["items"] if x["bet_id"] == skip_bet.json()["bet_id"])
    assert skip_item["tier"] == "SKIP"
    assert skip_item["win_prob_at_bet"] == pytest.approx(0.318, abs=0.001)

    settle = await api_client.post(f"/api/bets/{placed['bet_id']}/settle", json={"status": "won"})
    assert settle.status_code == 200
    assert settle.json()["profit_k"] == pytest.approx(34.0 * 0.72, abs=0.05)

    bt = await api_client.post("/api/backtest/run", headers={"Content-Type": "application/json"})
    assert bt.status_code == 200
    assert "brier_score" in bt.json()


@pytest.mark.asyncio
async def test_cancel_bet_rules_and_ledger_exclusion(api_client: AsyncClient) -> None:
    await _seed_sample_match()
    dry = await api_client.post(
        "/api/bets/place",
        json={
            "match_id": "m_test_1",
            "market_id": "mkt_1",
            "selection_id": "sel_u275",
            "signal_id": "sig_m_test_1_sel_u275",
            "stake_k": 34.0,
            "expected_odds": 1.72,
            "mode": "dry_run",
            "dry_run": True,
            "confirm_live": False,
        },
    )
    assert dry.status_code == 200
    bet_id = dry.json()["bet_id"]

    # Cancel pending dry_run bet -> 200
    canceled = await api_client.post(f"/api/bets/{bet_id}/cancel")
    assert canceled.status_code == 200
    body = canceled.json()
    assert body["status"] == "cancelled"
    assert body["profit_k"] == 0.0
    assert body["settled_at"] is not None

    # Cancelled bet excluded from active total_staked_k
    ledger = await api_client.get("/api/bets", params={"mode": "dry_run"})
    assert ledger.status_code == 200
    assert ledger.json()["summary"]["total_staked_k"] == 0.0
    assert ledger.json()["summary"]["pending_bets"] == 0

    # Cancelling an already-cancelled bet -> 400
    again = await api_client.post(f"/api/bets/{bet_id}/cancel")
    assert again.status_code == 400

    # Cancelling a live bet -> 400
    from backend.db.models import BetLedgerRecord

    async with get_session() as session:
        session.add(
            BetLedgerRecord(
                bet_id="bet_live_fake_1",
                match_id="m_test_1",
                mode="live",
                stake_k=34.0,
                expected_odds=1.72,
                executed_odds=1.72,
                potential_payout_k=58.48,
                status="pending",
            )
        )
    live_cancel = await api_client.post("/api/bets/bet_live_fake_1/cancel")
    assert live_cancel.status_code == 400
    assert "LIVE" in live_cancel.json()["detail"]


@pytest.mark.asyncio
async def test_llm_model_config_and_ai_usage_endpoint(api_client: AsyncClient) -> None:
    from backend.app.services.usage_service import persist_usage_event

    patch = await api_client.patch("/api/config", json={"llm_model": "gpt-6.2-sol"})
    assert patch.status_code == 200
    assert patch.json()["llm_model"] == "gpt-6.2-sol"

    models_resp = await api_client.get("/api/config/llm-models")
    assert models_resp.status_code == 200
    assert models_resp.json()["current_model"] == "gpt-6.2-sol"
    assert isinstance(models_resp.json()["available_models"], list)

    await persist_usage_event({
        "provider": "llm",
        "model": "gpt-6.2-sol",
        "call_type": "match_eval",
        "match_id": "m_test_1",
        "input_tokens": 1200,
        "output_tokens": 400,
        "total_tokens": 1600,
        "question_count": 0,
        "cost_usd": 0.00168,
        "cost_source": "estimated",
        "latency_ms": 850,
    })
    await persist_usage_event({
        "provider": "jev",
        "model": "jev-1.14.0",
        "call_type": "match_eval",
        "match_id": "m_test_1",
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "question_count": 8,
        "cost_usd": 0.0012,
        "cost_source": "estimated",
        "latency_ms": 620,
    })

    usage_resp = await api_client.get("/api/usage/ai")
    assert usage_resp.status_code == 200
    u = usage_resp.json()
    assert u["total_calls"] == 2
    assert u["total_tokens"] == 1600
    assert u["total_cost_usd"] == pytest.approx(0.00288, abs=1e-5)
    assert u["by_provider"]["llm"]["calls"] == 1
    assert u["by_provider"]["jev"]["question_count"] == 8
    assert len(u["by_model"]) == 2
    assert len(u["recent_logs"]) == 2


@pytest.mark.asyncio
async def test_dashboard_password_auth_and_telegram_masking(api_client: AsyncClient) -> None:
    store = get_config_store()
    old_pw = store.settings.dashboard_password
    old_tg = store.settings.telegram_bot_token
    try:
        store.settings.dashboard_password = "vps-strong-password"
        # /api/health and /api/auth/status stay open
        assert (await api_client.get("/api/health")).status_code == 200
        st0 = (await api_client.get("/api/auth/status")).json()
        assert st0 == {"auth_required": True, "authenticated": False}

        # Protected API returns 401 without token
        assert (await api_client.get("/api/config")).status_code == 401
        assert (await api_client.post("/api/auth/login", json={"password": "wrong"})).status_code == 401

        login = await api_client.post("/api/auth/login", json={"password": "vps-strong-password"})
        assert login.status_code == 200
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        st1 = (await api_client.get("/api/auth/status", headers=headers)).json()
        assert st1 == {"auth_required": True, "authenticated": True}

        # Telegram token masking & non-overwrite on masked patch
        p1 = await api_client.patch(
            "/api/config",
            headers=headers,
            json={"telegram_bot_token": "99887766:AAH_SUPER_SECRET_BOT_TOKEN", "telegram_chat_id": "12345"},
        )
        assert p1.status_code == 200
        assert "SUPER_SECRET" not in p1.text
        assert "****" in p1.json()["telegram_bot_token"]
        assert store.settings.telegram_bot_token == "99887766:AAH_SUPER_SECRET_BOT_TOKEN"

        p2 = await api_client.patch(
            "/api/config",
            headers=headers,
            json={"telegram_bot_token": p1.json()["telegram_bot_token"], "telegram_enabled": True},
        )
        assert p2.status_code == 200
        assert store.settings.telegram_bot_token == "99887766:AAH_SUPER_SECRET_BOT_TOKEN"
    finally:
        store.settings.dashboard_password = old_pw
        store.settings.telegram_bot_token = old_tg


@pytest.mark.asyncio
async def test_autobet_three_locks_and_stop_loss(api_client: AsyncClient) -> None:
    now = datetime.now(timezone.utc)
    store = get_config_store()
    old_vals = store.persist_dict()
    try:
        async with get_session() as session:
            # High-reliability match with TWO different markets (Lock 1 allows different markets in same match)
            await upsert_match(
                session,
                {
                    "match_id": "m_pro_1",
                    "tournament_name": "LCK Spring",
                    "bo_type": 3,
                    "status": "pre_match",
                    "start_time": now,
                    "team_home": "T1",
                    "team_away": "HLE",
                    "market_count": 2,
                    "data_reliability": 0.88,
                    "is_showmatch_or_thin": False,
                    "raw_markets": [
                        {
                            "market_id": "mkt_a",
                            "market_type": "total_kills_ou",
                            "market_category": "prop",
                            "round_label": "R1",
                            "market_name_vi": "Giết địch tổng số",
                            "selections": [{"selection_id": "sel_a1", "name_vi": "<27.5", "decimal_odds": 1.72, "min_stake_k": 34.0, "max_stake_k": 500.0}],
                        },
                        {
                            "market_id": "mkt_b",
                            "market_type": "map_winner",
                            "market_category": "main",
                            "round_label": "R1",
                            "market_name_vi": "Đội thắng R1",
                            "selections": [{"selection_id": "sel_b1", "name_vi": "T1", "decimal_odds": 1.68, "min_stake_k": 34.0, "max_stake_k": 500.0}],
                        },
                    ],
                },
            )
            await replace_match_predictions(
                session,
                "m_pro_1",
                [
                    {
                        "signal_id": "sig_pro_a", "market_id": "mkt_a", "selection_id": "sel_a1",
                        "tournament": "LCK Spring", "bo_format": "BO3", "team_a": "T1", "team_b": "HLE",
                        "round_label": "R1", "market_name_vi": "Giết địch tổng số", "market_category": "prop",
                        "market_type": "total_kills_ou", "selection_name_vi": "<27.5", "decimal_odds": 1.72,
                        "win_prob": 0.69, "ev_pct": 18.68, "data_reliability": 0.88,
                        "kelly_stake_k": 34.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": now,
                    },
                    {
                        "signal_id": "sig_pro_b", "market_id": "mkt_b", "selection_id": "sel_b1",
                        "tournament": "LCK Spring", "bo_format": "BO3", "team_a": "T1", "team_b": "HLE",
                        "round_label": "R1", "market_name_vi": "Đội thắng R1", "market_category": "main",
                        "market_type": "map_winner", "selection_name_vi": "T1", "decimal_odds": 1.68,
                        "win_prob": 0.67, "ev_pct": 12.56, "data_reliability": 0.88,
                        "kelly_stake_k": 34.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "A", "start_time": now,
                    },
                ],
            )
            # Low-reliability showmatch must be skipped by Lock 3
            await upsert_match(
                session,
                {
                    "match_id": "m_show_1",
                    "tournament_name": "Caster Cup",
                    "bo_type": 3,
                    "status": "pre_match",
                    "start_time": now,
                    "team_home": "OIG",
                    "team_away": "WEG",
                    "market_count": 1,
                    "data_reliability": 0.15,
                    "is_showmatch_or_thin": True,
                    "raw_markets": [
                        {
                            "market_id": "mkt_show",
                            "market_name_vi": "Đội thắng",
                            "round_label": "Toàn trận",
                            "selections": [{"selection_id": "sel_s1", "name_vi": "WEG", "decimal_odds": 1.70, "min_stake_k": 34.0, "max_stake_k": 500.0}],
                        }
                    ],
                },
            )
            await replace_match_predictions(
                session,
                "m_show_1",
                [
                    {
                        "signal_id": "sig_show_1", "market_id": "mkt_show", "selection_id": "sel_s1",
                        "tournament": "Caster Cup", "bo_format": "BO3", "team_a": "OIG", "team_b": "WEG",
                        "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "market_category": "main",
                        "market_type": "match_winner", "selection_name_vi": "WEG", "decimal_odds": 1.70,
                        "win_prob": 0.72, "ev_pct": 22.4, "data_reliability": 0.15,
                        "kelly_stake_k": 34.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": now,
                    }
                ],
            )

        cfg_patch = await api_client.patch(
            "/api/config",
            json={
                "auto_bet_enabled": True,
                "auto_bet_mode": "dry_run",
                "daily_max_stake_k": 100.0,
                "daily_stop_loss_k": 50.0,
                "auto_bet_allowed_tiers": ["S", "A"],
                "auto_bet_skip_low_reliability": True,
                "auto_bet_min_reliability": 0.40,
                "auto_bet_min_win_prob": 0.62,
                "auto_bet_min_ev_pct": 3.0,
            },
        )
        assert cfg_patch.status_code == 200

        # Pass 1: Places BOTH distinct markets in m_pro_1 (68 K total), skips m_show_1 (Lock 3)
        run1 = await api_client.post("/api/autobet/run")
        assert run1.status_code == 200
        st1 = run1.json()
        assert st1["today_auto_bets_count"] == 2
        assert st1["active_locks"]["today_staked_k"] == pytest.approx(68.0, abs=0.1)
        assert st1["active_locks"]["daily_cap_reached"] is True  # 32 K remaining < 34 K min stake

        # Pass 2: Anti-duplicate + Daily Cap prevents any additional bets
        run2 = await api_client.post("/api/autobet/run")
        assert run2.status_code == 200
        assert run2.json()["today_auto_bets_count"] == 2

        # Settle both Dry-Run bets as lost (-68 K <= -50 K stop-loss) -> Stop-Loss trips!
        ledger = (await api_client.get("/api/bets", params={"mode": "dry_run"})).json()
        for item in ledger["items"]:
            s_resp = await api_client.post(f"/api/bets/{item['bet_id']}/settle", json={"status": "lost"})
            assert s_resp.status_code == 200

        st_after = (await api_client.get("/api/autobet/status")).json()
        assert st_after["active_locks"]["today_realized_pnl_k"] == pytest.approx(-68.0, abs=0.1)
        assert st_after["active_locks"]["stop_loss_tripped"] is True
        assert st_after["paused_reason"] is not None
    finally:
        for k, v in old_vals.items():
            setattr(store.settings, k, v)


@pytest.mark.asyncio
async def test_scheduler_auto_resume_config_and_execution(api_client: AsyncClient, monkeypatch) -> None:
    from backend.db.repository import load_runtime_settings
    from backend.scheduler.pipeline import get_scheduler_manager

    manager = get_scheduler_manager()
    manager.start()
    try:
        # 1. Invalid format and past timestamp rejected with 422
        bad_fmt = await api_client.patch("/api/config", json={"scheduler_resume_at": "not-a-timestamp"})
        assert bad_fmt.status_code == 422

        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        bad_past = await api_client.patch("/api/config", json={"scheduler_resume_at": past_iso})
        assert bad_past.status_code == 422

        # 2. Setting future scheduler_resume_at while enabled pauses auto-scan and schedules one-shot job
        on_resp = await api_client.patch("/api/config", json={"scheduler_enabled": True})
        assert on_resp.status_code == 200
        assert on_resp.json()["scheduler_enabled"] is True
        assert on_resp.json()["scheduler_resume_at"] is None

        future_iso = (datetime.now(timezone.utc) + timedelta(hours=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        set_resp = await api_client.patch("/api/config", json={"scheduler_resume_at": future_iso})
        assert set_resp.status_code == 200
        body = set_resp.json()
        assert body["scheduler_enabled"] is False
        assert body["scheduler_resume_at"] == future_iso
        assert manager._scheduler is not None
        assert manager._scheduler.get_job(manager._job_id) is None
        assert manager._scheduler.get_job(manager._resume_job_id) is not None

        status_resp = await api_client.get("/api/system/status")
        assert status_resp.status_code == 200
        sched = status_resp.json()["scheduler"]
        assert sched["enabled"] is False
        assert sched["resume_at"] == future_iso
        assert sched["next_run_at"] is None

        # 3. Clearing scheduler_resume_at via null keeps auto-scan paused and removes the one-shot job
        clear_resp = await api_client.patch("/api/config", json={"scheduler_resume_at": None})
        assert clear_resp.status_code == 200
        assert clear_resp.json()["scheduler_enabled"] is False
        assert clear_resp.json()["scheduler_resume_at"] is None
        assert manager._scheduler.get_job(manager._resume_job_id) is None

        # 4. Re-set timer then manually enable auto-scan -> timer is cleared automatically
        await api_client.patch("/api/config", json={"scheduler_resume_at": future_iso})
        enable_resp = await api_client.patch("/api/config", json={"scheduler_enabled": True})
        assert enable_resp.status_code == 200
        assert enable_resp.json()["scheduler_enabled"] is True
        assert enable_resp.json()["scheduler_resume_at"] is None
        assert manager._scheduler.get_job(manager._resume_job_id) is None
        assert manager._scheduler.get_job(manager._job_id) is not None

        # 5. Executing the scheduled resume turns scheduler ON, clears timer in DB, reschedules interval, and triggers scan
        await api_client.patch("/api/config", json={"scheduler_enabled": False, "scheduler_resume_at": future_iso})
        triggered: list[str] = []

        def fake_trigger(force_refresh_stats: bool = False, include_props: bool = True, trigger: str = "manual"):
            triggered.append(trigger)
            return {"run_id": "run_test", "status": "started", "started_at": future_iso, "message": "ok"}

        monkeypatch.setattr(manager, "trigger_background", fake_trigger)
        resumed = await manager._execute_scheduled_resume()
        assert resumed is True
        assert triggered == ["scheduled_resume"]

        cfg_after = (await api_client.get("/api/config")).json()
        assert cfg_after["scheduler_enabled"] is True
        assert cfg_after["scheduler_resume_at"] is None
        assert manager._scheduler.get_job(manager._job_id) is not None
        assert manager._scheduler.get_job(manager._resume_job_id) is None

        async with get_session() as session:
            persisted = await load_runtime_settings(session)
        assert persisted["scheduler_enabled"] is True
        assert persisted["scheduler_resume_at"] == ""

        # 6. Importing a config JSON containing an expired scheduler_resume_at succeeds and drops the stale timer
        imp = await api_client.post(
            "/api/system/config/import",
            json={"settings": {"scheduler_enabled": False, "scheduler_resume_at": past_iso}, "safe_mode": True},
        )
        assert imp.status_code == 200
        assert imp.json()["config"]["scheduler_resume_at"] is None
    finally:
        manager.shutdown()


@pytest.mark.asyncio
async def test_upcoming_match_auto_resume_watcher_and_pause_guard(api_client: AsyncClient, monkeypatch) -> None:
    from types import SimpleNamespace

    from backend.db.repository import load_runtime_settings
    from backend.scheduler import upcoming_match_resume as umr_mod
    from backend.scheduler.events import ProviderHealth
    from backend.scheduler.pipeline import get_scheduler_manager

    manager = get_scheduler_manager()
    watcher = umr_mod.get_upcoming_match_resume_watcher()
    watcher.reset_state()
    manager.start()
    try:
        # 1. Validation bounds for lead hours (0.25..48.0)
        too_small = await api_client.patch("/api/config", json={"scheduler_auto_resume_before_match_hours": 0.1})
        assert too_small.status_code == 422
        too_large = await api_client.patch("/api/config", json={"scheduler_auto_resume_before_match_hours": 72.0})
        assert too_large.status_code == 422

        # 2. Enable before-match auto-resume while paused -> schedules lightweight watch job
        cfg_resp = await api_client.patch(
            "/api/config",
            json={
                "scheduler_enabled": False,
                "scheduler_auto_resume_before_match_enabled": True,
                "scheduler_auto_resume_before_match_hours": 3.0,
            },
        )
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["scheduler_auto_resume_before_match_enabled"] is True
        assert cfg_resp.json()["scheduler_auto_resume_before_match_hours"] == 3.0
        assert manager._scheduler is not None
        assert manager._scheduler.get_job(manager._upcoming_resume_job_id) is not None

        now = datetime.now(timezone.utc)
        showmatch_soon = SimpleNamespace(
            match_id="m_show",
            tournament_name="LOL Caster and Host Championship",
            bo_type=3,
            bo_format="BO3",
            team_home="OIG",
            team_away="WEG",
            start_time=now + timedelta(hours=1),
        )
        outright_soon = SimpleNamespace(
            match_id="m_outright",
            tournament_name="Worlds 2026",
            bo_type=0,
            bo_format="OUTRIGHT",
            team_home="Tournament Winner",
            team_away="",
            start_time=now + timedelta(hours=1),
        )
        pro_far = SimpleNamespace(
            match_id="m_pro_far",
            tournament_name="LCK Spring",
            bo_type=3,
            bo_format="BO3",
            team_home="T1",
            team_away="GEN",
            start_time=now + timedelta(hours=5),
        )

        async def fake_fetch_far():
            return [showmatch_soon, outright_soon, pro_far], ProviderHealth("healthy", 20, "ok")

        monkeypatch.setattr(umr_mod, "fetch_raybet_prematch_match_summaries", fake_fetch_far)
        res_far = await watcher.check_once()
        assert res_far["checked"] is True
        assert res_far["resumed"] is False
        assert res_far["next_match_label"] == "T1 vs GEN"

        st_far = (await api_client.get("/api/system/status")).json()["scheduler"]
        assert st_far["enabled"] is False
        assert st_far["auto_resume_before_match_enabled"] is True
        assert st_far["auto_resume_before_match_hours"] == 3.0
        assert st_far["next_upcoming_match_label"] == "T1 vs GEN"
        assert st_far["next_upcoming_match_at"] is not None

        # 3. Qualifying match within 3h triggers auto-resume, clears one-shot timer, keeps preference ON
        future_timer = (now + timedelta(hours=8)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        await api_client.patch("/api/config", json={"scheduler_resume_at": future_timer})

        pro_soon = SimpleNamespace(
            match_id="m_pro_soon",
            tournament_name="LCK Spring",
            bo_type=3,
            bo_format="BO3",
            team_home="HLE",
            team_away="DK",
            start_time=now + timedelta(hours=2, minutes=30),
        )

        async def fake_fetch_soon():
            return [pro_soon, pro_far], ProviderHealth("healthy", 18, "ok")

        triggered: list[str] = []

        def fake_trigger(force_refresh_stats: bool = False, include_props: bool = True, trigger: str = "manual"):
            triggered.append(trigger)
            return {"run_id": "run_umr", "status": "started", "started_at": future_timer, "message": "ok"}

        monkeypatch.setattr(umr_mod, "fetch_raybet_prematch_match_summaries", fake_fetch_soon)
        monkeypatch.setattr(manager, "trigger_background", fake_trigger)

        res_soon = await watcher.check_once()
        assert res_soon["resumed"] is True
        assert res_soon["match_id"] == "m_pro_soon"
        assert triggered == ["upcoming_match_resume"]

        cfg_after = (await api_client.get("/api/config")).json()
        assert cfg_after["scheduler_enabled"] is True
        assert cfg_after["scheduler_resume_at"] is None
        assert cfg_after["scheduler_auto_resume_before_match_enabled"] is True
        assert manager._scheduler.get_job(manager._job_id) is not None
        assert manager._scheduler.get_job(manager._upcoming_resume_job_id) is None

        async with get_session() as session:
            persisted = await load_runtime_settings(session)
        assert persisted["scheduler_enabled"] is True
        assert persisted["scheduler_auto_resume_before_match_enabled"] is True

        # 4. Manual pause while m_pro_soon is already within 3h snapshots it as ignored so pause sticks
        async with get_session() as session:
            await upsert_match(
                session,
                {
                    "match_id": "m_pro_soon",
                    "tournament_name": "LCK Spring",
                    "bo_type": 3,
                    "status": "pre_match",
                    "start_time": now + timedelta(hours=2),
                    "team_home": "HLE",
                    "team_away": "DK",
                    "market_count": 1,
                },
            )

        pause_resp = await api_client.patch("/api/config", json={"scheduler_enabled": False})
        assert pause_resp.status_code == 200
        assert "m_pro_soon" in watcher.state.ignored_match_ids

        res_ignored = await watcher.check_once()
        assert res_ignored["resumed"] is False
        assert res_ignored["next_match_label"] == "T1 vs GEN"
        assert (await api_client.get("/api/config")).json()["scheduler_enabled"] is False

        # 5. Fallback to SQLite cached matches when Raybet summary fetch is offline
        async with get_session() as session:
            await upsert_match(
                session,
                {
                    "match_id": "m_db_fallback",
                    "tournament_name": "LPL Spring",
                    "bo_type": 3,
                    "status": "pre_match",
                    "start_time": now + timedelta(hours=1, minutes=30),
                    "team_home": "BLG",
                    "team_away": "TES",
                    "market_count": 1,
                },
            )

        async def fake_fetch_offline():
            return [], ProviderHealth("offline", 0, "timeout")

        monkeypatch.setattr(umr_mod, "fetch_raybet_prematch_match_summaries", fake_fetch_offline)
        res_fallback = await watcher.check_once()
        assert res_fallback["resumed"] is True
        assert res_fallback["match_id"] == "m_db_fallback"
        assert triggered == ["upcoming_match_resume", "upcoming_match_resume"]
    finally:
        manager.shutdown()


@pytest.mark.asyncio
async def test_shared_match_summaries_cache_and_new_match_handoff(api_client: AsyncClient, monkeypatch) -> None:
    from types import SimpleNamespace

    from backend.scheduler import adapters as adapters_mod
    from backend.scheduler import new_match_watcher as nmw_mod
    from backend.scheduler import upcoming_match_resume as umr_mod
    from backend.scheduler.pipeline import get_scheduler_manager

    adapters_mod.clear_match_summaries_cache()
    manager = get_scheduler_manager()
    upcoming_watcher = umr_mod.get_upcoming_match_resume_watcher()
    upcoming_watcher.reset_state()
    manager.start()
    try:
        # 1. Shared 60s cache coalesces repeated fetches and bypasses on force_refresh=True
        fetch_calls = 0
        now = datetime.now(timezone.utc)
        sample_match = SimpleNamespace(
            match_id="m_shared_1",
            tournament_name="LCK Spring",
            bo_type=3,
            bo_format="BO3",
            team_home="T1",
            team_away="HLE",
            start_time=now + timedelta(hours=2),
            markets=[],
            home_team_info=None,
            away_team_info=None,
        )

        async def fake_provider_summaries(proxy_url: str | None = None):
            nonlocal fetch_calls
            fetch_calls += 1
            return [sample_match]

        fake_mod = SimpleNamespace(fetch_prematch_lol_match_summaries=fake_provider_summaries)
        monkeypatch.setattr(adapters_mod, "_try_import", lambda path: fake_mod if path == "backend.providers.raybet" else None)

        res1, h1 = await adapters_mod.fetch_raybet_prematch_match_summaries()
        res2, h2 = await adapters_mod.fetch_raybet_prematch_match_summaries()
        assert h1.status == "healthy" and h2.status == "healthy"
        assert len(res1) == 1 and len(res2) == 1
        assert fetch_calls == 1

        res3, _ = await adapters_mod.fetch_raybet_prematch_match_summaries(force_refresh=True)
        assert len(res3) == 1
        assert fetch_calls == 2

        # 2. NewMatchWatcher hands off its fetched summaries to UpcomingMatchResumeWatcher with 0 extra fetches
        await api_client.patch(
            "/api/config",
            json={
                "scheduler_enabled": False,
                "scheduler_auto_resume_before_match_enabled": True,
                "scheduler_auto_resume_before_match_hours": 3.0,
            },
        )
        triggered: list[str] = []

        def fake_trigger(force_refresh_stats: bool = False, include_props: bool = True, trigger: str = "manual"):
            triggered.append(trigger)
            return {"run_id": "run_handoff", "status": "started", "started_at": now.isoformat(), "message": "ok"}

        monkeypatch.setattr(manager, "trigger_background", fake_trigger)
        monkeypatch.setattr(nmw_mod, "fetch_raybet_prematch_match_summaries", adapters_mod.fetch_raybet_prematch_match_summaries)

        nmw = nmw_mod.NewMatchWatcher()
        fetch_calls_before = fetch_calls
        nmw_res = await nmw.check_once(trigger="scheduled")
        assert nmw_res["ok"] is True
        # Reused the cached summary (0 new HTTP fetches) AND woke up auto-scan via direct handoff!
        assert fetch_calls == fetch_calls_before
        assert triggered == ["upcoming_match_resume"]
        assert (await api_client.get("/api/config")).json()["scheduler_enabled"] is True
    finally:
        adapters_mod.clear_match_summaries_cache()
        manager.shutdown()


@pytest.mark.asyncio
async def test_auto_pause_no_upcoming_match_and_oscillation_guard(api_client: AsyncClient) -> None:
    from types import SimpleNamespace

    from backend.db.repository import load_runtime_settings
    from backend.scheduler.pipeline import get_scheduler_manager
    from backend.scheduler.upcoming_match_resume import (
        get_upcoming_match_resume_watcher,
        should_auto_pause_for_no_matches,
    )

    manager = get_scheduler_manager()
    watcher = get_upcoming_match_resume_watcher()
    watcher.reset_state()
    manager.start()
    try:
        # 1. Validation bounds (0.5..168.0 hours)
        assert (await api_client.patch("/api/config", json={"scheduler_auto_pause_no_match_hours": 0.2})).status_code == 422
        assert (await api_client.patch("/api/config", json={"scheduler_auto_pause_no_match_hours": 200.0})).status_code == 422

        now = datetime.now(timezone.utc)
        showmatch = SimpleNamespace(
            match_id="m_s", tournament_name="LOL Caster Cup", bo_type=3, bo_format="BO3",
            team_home="A", team_away="B", start_time=now + timedelta(hours=1),
        )
        outright = SimpleNamespace(
            match_id="m_o", tournament_name="Worlds", bo_type=0, bo_format="OUTRIGHT",
            team_home="Winner", team_away="", start_time=now + timedelta(hours=1),
        )
        far_pro = SimpleNamespace(
            match_id="m_far", tournament_name="LCK Spring", bo_type=3, bo_format="BO3",
            team_home="T1", team_away="GEN", start_time=now + timedelta(hours=18),
        )
        delayed_pro = SimpleNamespace(
            match_id="m_delay", tournament_name="LCK Spring", bo_type=3, bo_format="BO3",
            team_home="HLE", team_away="DK", start_time=now - timedelta(minutes=10),
        )
        mid_pro = SimpleNamespace(
            match_id="m_mid", tournament_name="LCK Spring", bo_type=3, bo_format="BO3",
            team_home="KT", team_away="DRX", start_time=now + timedelta(hours=2, minutes=30),
        )

        # 2. Pure decision checks: showmatch/outright ignored, delayed match kept active, oscillation prevented
        pause_far, nearest_far = should_auto_pause_for_no_matches([showmatch, outright, far_pro], pause_hours=12.0, now_utc=now)
        assert pause_far is True
        assert nearest_far is not None and nearest_far["label"] == "T1 vs GEN"

        pause_delay, _ = should_auto_pause_for_no_matches([delayed_pro, far_pro], pause_hours=12.0, now_utc=now)
        assert pause_delay is False

        pause_osc, _ = should_auto_pause_for_no_matches(
            [mid_pro], pause_hours=2.0, resume_before_enabled=True, resume_before_hours=3.0, now_utc=now
        )
        assert pause_osc is False

        # 3. Pipeline auto-pause ignores manual trigger and unhealthy Raybet, pauses on healthy scheduled scan
        cfg_resp = await api_client.patch(
            "/api/config",
            json={
                "scheduler_enabled": True,
                "scheduler_auto_pause_no_match_enabled": True,
                "scheduler_auto_pause_no_match_hours": 12.0,
                "scheduler_auto_resume_before_match_enabled": True,
                "scheduler_auto_resume_before_match_hours": 3.0,
            },
        )
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["scheduler_auto_pause_no_match_enabled"] is True
        assert cfg_resp.json()["scheduler_auto_pause_no_match_hours"] == 12.0

        assert await manager.pipeline._maybe_auto_pause_no_match([far_pro], "healthy", "manual") is None
        assert await manager.pipeline._maybe_auto_pause_no_match([far_pro], "offline", "scheduled") is None
        assert (await api_client.get("/api/config")).json()["scheduler_enabled"] is True

        note = await manager.pipeline._maybe_auto_pause_no_match([showmatch, outright, far_pro], "healthy", "scheduled")
        assert note is not None and "12 giờ" in note

        st = (await api_client.get("/api/system/status")).json()["scheduler"]
        assert st["enabled"] is False
        assert st["auto_pause_no_match_enabled"] is True
        assert st["auto_pause_no_match_hours"] == 12.0
        assert st["next_upcoming_match_label"] == "T1 vs GEN"
        assert manager._scheduler is not None
        assert manager._scheduler.get_job(manager._job_id) is None
        assert manager._scheduler.get_job(manager._upcoming_resume_job_id) is not None

        async with get_session() as session:
            persisted = await load_runtime_settings(session)
        assert persisted["scheduler_enabled"] is False
        assert persisted["scheduler_auto_pause_no_match_enabled"] is True
    finally:
        manager.shutdown()


@pytest.mark.asyncio
async def test_independent_pending_settlement_job_and_outright_throttle(api_client: AsyncClient, monkeypatch) -> None:
    from backend.autobet import settlement as settle_mod
    from backend.db.models import BetLedgerRecord
    from backend.scheduler.pipeline import get_scheduler_manager

    settle_mod.reset_settlement_watcher_state()
    manager = get_scheduler_manager()
    store = get_config_store()
    old_auto_sync = store.settings.auto_sync_bankroll
    old_bankroll = store.settings.bankroll_k
    store.settings.scheduler_enabled = False
    manager.start()
    try:
        # 1. Settlement job is always registered even when auto-scan is paused
        assert manager._scheduler is not None
        assert manager._scheduler.get_job(manager._job_id) is None
        assert manager._scheduler.get_job(manager._settlement_job_id) is not None

        fetch_calls = 0
        queried_bet_ids: list[list[str]] = []
        verdicts: dict[str, dict[str, object]] = {}

        async def fake_fetch_settlements(bets, **_kw):
            nonlocal fetch_calls
            fetch_calls += 1
            queried_bet_ids.append([b.bet_id for b in bets])
            return {b.bet_id: verdicts[b.bet_id] for b in bets if b.bet_id in verdicts}

        monkeypatch.setattr(settle_mod, "_fetch_upstream_settlements", fake_fetch_settlements)

        # 2. Zero pending bets -> zero upstream calls
        empty_res = await settle_mod.run_pending_settlement_pass(now_mono=1000.0)
        assert empty_res["checked"] is False
        assert empty_res["reason"] == "no_pending"
        assert fetch_calls == 0

        # 3. Only an outright bet pending -> checked once, then throttled for 60 minutes
        async with get_session() as session:
            session.add(
                BetLedgerRecord(
                    bet_id="bet_outright_1",
                    match_id="m_outright_1",
                    market_id="mk_o1",
                    selection_id="sel_o1",
                    match_label="Worlds 2026",
                    round_label="Chung cuộc",
                    market_type="outright_winner",
                    market_category="prop",
                    mode="dry_run",
                    stake_k=34.0,
                    executed_odds=3.5,
                    potential_payout_k=119.0,
                    status="pending",
                )
            )

        out1 = await settle_mod.run_pending_settlement_pass(now_mono=1000.0)
        assert out1["checked"] is True
        assert fetch_calls == 1

        out2 = await settle_mod.run_pending_settlement_pass(now_mono=1300.0)
        assert out2["checked"] is False
        assert out2["reason"] == "outright_throttled"
        assert fetch_calls == 1

        out3 = await settle_mod.run_pending_settlement_pass(now_mono=4660.0)
        assert out3["checked"] is True
        assert fetch_calls == 2

        # 4. Pre-start bet (match starts in 3 hours) -> checked once, then throttled for 30 minutes
        base_now = datetime(2026, 12, 12, 6, 0, 0, tzinfo=timezone.utc)
        async with get_session() as session:
            await upsert_match(
                session,
                {
                    "match_id": "m_future_1",
                    "tournament_name": "LCK Spring",
                    "bo_type": 3,
                    "status": "pre_match",
                    "start_time": base_now + timedelta(hours=3),
                    "team_home": "KT",
                    "team_away": "HLE",
                    "market_count": 1,
                },
            )
            session.add(
                BetLedgerRecord(
                    bet_id="bet_prestart_1",
                    match_id="m_future_1",
                    market_id="mk_f1",
                    selection_id="sel_f1",
                    match_label="KT vs HLE",
                    round_label="Toàn trận",
                    market_type="match_winner",
                    market_category="main",
                    mode="live",
                    raybet_order_id="ord_pre_1",
                    stake_k=40.0,
                    executed_odds=1.9,
                    potential_payout_k=76.0,
                    status="pending",
                )
            )

        pre1 = await settle_mod.run_pending_settlement_pass(now_mono=4700.0, now_utc=base_now)
        assert pre1["checked"] is True
        assert queried_bet_ids[-1] == ["bet_prestart_1"]

        pre2 = await settle_mod.run_pending_settlement_pass(now_mono=5000.0, now_utc=base_now + timedelta(minutes=5))
        assert pre2["checked"] is False
        assert pre2["reason"] == "pre_start_throttled"
        assert fetch_calls == 3

        # 31 minutes later -> pre-start check runs again
        pre3 = await settle_mod.run_pending_settlement_pass(now_mono=6560.0, now_utc=base_now + timedelta(minutes=31))
        assert pre3["checked"] is True
        assert queried_bet_ids[-1] == ["bet_prestart_1"]

        # Once match has started -> checked on 5-minute cadence without waiting 30 minutes
        started_res = await settle_mod.run_pending_settlement_pass(
            now_mono=6860.0, now_utc=base_now + timedelta(hours=3, minutes=5)
        )
        assert started_res["checked"] is True
        assert queried_bet_ids[-1] == ["bet_prestart_1"]

        # 5. Active regular pending bet settles immediately (without re-polling throttled pre-start/outright bets)
        async with get_session() as session:
            await upsert_match(
                session,
                {
                    "match_id": "m_reg_1",
                    "tournament_name": "LCK Spring",
                    "bo_type": 3,
                    "status": "started",
                    "start_time": base_now - timedelta(minutes=45),
                    "team_home": "T1",
                    "team_away": "GEN",
                    "market_count": 1,
                },
            )
            session.add(
                BetLedgerRecord(
                    bet_id="bet_reg_live_1",
                    match_id="m_reg_1",
                    market_id="mk_r1",
                    selection_id="sel_r1",
                    match_label="T1 vs GEN",
                    round_label="Toàn trận",
                    market_type="match_winner",
                    market_category="main",
                    mode="live",
                    raybet_order_id="ord_999",
                    stake_k=50.0,
                    executed_odds=1.8,
                    potential_payout_k=90.0,
                    status="pending",
                )
            )

        verdicts["bet_reg_live_1"] = {"status": "won", "settled_odds": 1.8}
        store.settings.auto_sync_bankroll = True
        store.settings.bankroll_k = 200.0
        balance_refreshed = False

        async def fake_check_session_health(*, proxy_url=None, data_dir=None):
            nonlocal balance_refreshed
            balance_refreshed = True
            return {"session_valid": True, "balance_k": 340.0, "token_expires_in_sec": 3600}

        import backend.providers.raybet as raybet_mod

        monkeypatch.setattr(raybet_mod, "check_session_health", fake_check_session_health)

        reg_res = await settle_mod.run_pending_settlement_pass(now_mono=6900.0, now_utc=base_now)
        assert reg_res["checked"] is True
        assert reg_res["settled_count"] == 1
        assert queried_bet_ids[-1] == ["bet_reg_live_1"]
        assert balance_refreshed is True
        assert store.settings.bankroll_k == 340.0
        assert store.settings.scheduler_enabled is False

        async with get_session() as session:
            settled_row = await session.get(BetLedgerRecord, "bet_reg_live_1")
        assert settled_row is not None
        assert settled_row.status == "won"
        assert settled_row.profit_k == pytest.approx(40.0, abs=0.01)
    finally:
        store.settings.auto_sync_bankroll = old_auto_sync
        store.settings.bankroll_k = old_bankroll
        manager.shutdown()


@pytest.mark.asyncio
async def test_sqlite_timestamps_emit_explicit_utc_z_suffix(api_client: AsyncClient) -> None:
    from backend.db.repository import (
        add_market_snapshots,
        insert_ai_usage_log,
        insert_auto_bet_decision,
    )

    await _seed_sample_match()
    async with get_session() as session:
        await insert_auto_bet_decision(
            session,
            {
                "timestamp": datetime(2026, 12, 10, 12, 48, 0, tzinfo=timezone.utc),
                "match_id": "m_test_1",
                "match_name": "T1 vs GEN",
                "selection_label": "R1 • Giết địch tổng số: <27.5",
                "tier": "S",
                "odds": 1.72,
                "stake_k": 34.0,
                "mode": "dry_run",
                "outcome": "skipped",
                "reason_vi": "Kiểm tra múi giờ UTC",
            },
        )
        await add_market_snapshots(
            session,
            [
                {
                    "match_id": "m_test_1",
                    "market_id": "mkt_1",
                    "selection_id": "sel_u275",
                    "round_label": "R1",
                    "market_name": "Giết địch tổng số",
                    "market_category": "prop",
                    "selection_name": "<27.5",
                    "line": "27.5",
                    "decimal_odds": 1.72,
                    "overround": 6.1,
                }
            ],
        )
        await insert_ai_usage_log(
            session,
            {
                "provider": "llm",
                "model": "gpt-6.2-astra",
                "call_type": "match_eval",
                "match_id": "m_test_1",
                "input_tokens": 100,
                "output_tokens": 50,
                "total_tokens": 150,
                "cost_usd": 0.001,
            },
        )

    ab = (await api_client.get("/api/autobet/status")).json()
    assert ab["recent_decisions"][0]["timestamp"] == "2026-12-10T12:48:00Z"

    sigs = (await api_client.get("/api/signals", params={"min_win_prob": 0.5, "tiers": "S,A,B"})).json()
    assert sigs["items"][0]["start_time"].endswith("Z")
    assert sigs["items"][0]["odds_updated_at"].endswith("Z")

    detail = (await api_client.get("/api/matches/m_test_1")).json()
    assert detail["match"]["start_time"].endswith("Z")
    if detail["odds_movement"]:
        assert detail["odds_movement"][0]["timestamp"].endswith("Z")

    dry = await api_client.post(
        "/api/bets/place",
        json={
            "match_id": "m_test_1",
            "market_id": "mkt_1",
            "selection_id": "sel_u275",
            "signal_id": "sig_m_test_1_sel_u275",
            "stake_k": 34.0,
            "expected_odds": 1.72,
            "mode": "dry_run",
            "dry_run": True,
            "confirm_live": False,
        },
    )
    assert dry.status_code == 200
    bets = (await api_client.get("/api/bets", params={"mode": "dry_run"})).json()
    assert bets["items"][0]["placed_at"].endswith("Z")

    usage = (await api_client.get("/api/usage/ai")).json()
    assert usage["recent_logs"][0]["created_at"].endswith("Z")


@pytest.mark.asyncio
async def test_non_utc_start_time_persists_as_utc_without_offset_shift(api_client: AsyncClient) -> None:
    from backend.providers.raybet.i18n_catalog import parse_raybet_time
    from backend.scheduler.normalizer import extract_match_fields

    # Raybet returns UTC+8 ("2026-12-12 01:00:00"), which is 00:00 UTC+7 = 17:00 UTC on 2026-12-11.
    vn_dt = parse_raybet_time("2026-12-12 01:00:00")
    assert vn_dt is not None
    assert vn_dt.utcoffset() == timedelta(hours=7)

    mdata = extract_match_fields(
        {
            "match_id": "m_tz_1",
            "tournament_name": "Prime League",
            "bo_type": 5,
            "status": "pre_match",
            "start_time": vn_dt,
            "team_home": "DKB XPERION NXT",
            "team_away": "The Bandits Prime",
            "markets": [],
        }
    )
    assert mdata["start_time"] == datetime(2026, 12, 11, 17, 0, 0, tzinfo=timezone.utc)

    # Also verify direct +07:00 writes through UTCDateTime convert to UTC rather than stripping +07:00.
    async with get_session() as session:
        await upsert_match(
            session,
            {
                **mdata,
                "start_time": vn_dt,
            },
        )
        await replace_match_predictions(
            session,
            "m_tz_1",
            [
                {
                    "signal_id": "sig_tz_1",
                    "market_id": "mkt_tz",
                    "selection_id": "sel_tz",
                    "tournament": "Prime League",
                    "bo_format": "BO5",
                    "team_a": "DKB XPERION NXT",
                    "team_b": "The Bandits Prime",
                    "round_label": "Toàn trận",
                    "market_name_vi": "Đội thắng",
                    "market_category": "main",
                    "market_type": "match_winner",
                    "selection_name_vi": "The Bandits Prime",
                    "decimal_odds": 1.70,
                    "win_prob": 0.70,
                    "ev_pct": 19.0,
                    "data_reliability": 0.85,
                    "kelly_stake_k": 34.0,
                    "tier": "S",
                    "start_time": vn_dt,
                }
            ],
        )

    detail = (await api_client.get("/api/matches/m_tz_1")).json()
    assert detail["match"]["start_time"] == "2026-12-11T17:00:00Z"

    sigs = (await api_client.get("/api/signals", params={"min_win_prob": 0.5, "tiers": "S,A,B", "match_id": "m_tz_1"})).json()
    assert sigs["items"][0]["start_time"] == "2026-12-11T17:00:00Z"


@pytest.mark.asyncio
async def test_autobet_decisions_pagination_and_expanded_status_limit(api_client: AsyncClient) -> None:
    from backend.db.repository import insert_auto_bet_decision

    base_dt = datetime(2026, 12, 11, 10, 0, 0, tzinfo=timezone.utc)
    async with get_session() as session:
        for idx in range(65):
            if idx < 5:
                outcome = "placed"
            elif idx < 8:
                outcome = "blocked"
            else:
                outcome = "skipped"
            await insert_auto_bet_decision(
                session,
                {
                    "timestamp": base_dt + timedelta(minutes=idx),
                    "match_id": f"m_pg_{idx}",
                    "match_name": f"Team A{idx} vs Team B{idx}",
                    "selection_label": f"R1 • Kèo #{idx}",
                    "tier": "A",
                    "odds": 1.85,
                    "stake_k": 50.0,
                    "mode": "dry_run",
                    "outcome": outcome,
                    "reason_vi": f"Lý do #{idx}",
                    "correlation_group": "tempo_short:R1",
                },
            )

    status_resp = await api_client.get("/api/autobet/status")
    assert status_resp.status_code == 200
    status_body = status_resp.json()
    assert status_body["active_locks"]["anti_duplicate"] == "strict_selection_and_market"
    assert status_body["decisions_total"] == 65
    assert len(status_body["recent_decisions"]) == 65

    page1_resp = await api_client.get("/api/autobet/decisions", params={"page": 1, "page_size": 25})
    assert page1_resp.status_code == 200
    page1 = page1_resp.json()
    assert page1["page"] == 1
    assert page1["page_size"] == 25
    assert page1["total"] == 65
    assert page1["total_pages"] == 3
    assert page1["outcome"] == "all"
    assert page1["counts"] == {"all": 65, "placed": 5, "skipped": 57, "blocked": 3}
    assert len(page1["items"]) == 25
    assert page1["items"][0]["selection_label"] == "R1 • Kèo #64"
    assert page1["items"][-1]["selection_label"] == "R1 • Kèo #40"

    page3 = (await api_client.get("/api/autobet/decisions", params={"page": 3, "page_size": 25})).json()
    assert page3["page"] == 3
    assert len(page3["items"]) == 15
    assert page3["items"][0]["selection_label"] == "R1 • Kèo #14"
    assert page3["items"][-1]["selection_label"] == "R1 • Kèo #0"

    clamped = (await api_client.get("/api/autobet/decisions", params={"page": 99, "page_size": 25})).json()
    assert clamped["page"] == 3
    assert len(clamped["items"]) == 15

    placed = (
        await api_client.get("/api/autobet/decisions", params={"outcome": "placed", "page": 1, "page_size": 25})
    ).json()
    assert placed["outcome"] == "placed"
    assert placed["total"] == 5
    assert placed["total_pages"] == 1
    assert placed["counts"] == {"all": 65, "placed": 5, "skipped": 57, "blocked": 3}
    assert len(placed["items"]) == 5
    assert all(item["outcome"] == "placed" for item in placed["items"])

    for bad_params in (
        {"page": 0},
        {"page_size": 5},
        {"page_size": 200},
        {"outcome": "invalid"},
    ):
        bad_resp = await api_client.get("/api/autobet/decisions", params=bad_params)
        assert bad_resp.status_code == 422


@pytest.mark.asyncio
async def test_autobet_decisions_dedup_skipped_blocked_and_cap_3000(api_client: AsyncClient) -> None:
    from sqlalchemy import delete, func, select
    from backend.db.models import AutoBetDecisionRecord
    from backend.db.repository import MAX_AUTO_BET_DECISIONS, insert_auto_bet_decision

    assert MAX_AUTO_BET_DECISIONS == 3000

    t0 = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
    async with get_session() as session:
        # Simulate two legacy duplicate skipped rows already in DB for the same key
        session.add_all(
            [
                AutoBetDecisionRecord(
                    timestamp=t0,
                    match_id="m_dup",
                    match_name="T1 vs GEN",
                    selection_label="R1 • Kèo X",
                    tier="B",
                    odds=1.80,
                    stake_k=50.0,
                    mode="dry_run",
                    outcome="skipped",
                    reason_vi="Lý do cũ 1",
                ),
                AutoBetDecisionRecord(
                    timestamp=t0 + timedelta(minutes=5),
                    match_id="m_dup",
                    match_name="T1 vs GEN",
                    selection_label="R1 • Kèo X",
                    tier="B",
                    odds=1.82,
                    stake_k=52.0,
                    mode="dry_run",
                    outcome="skipped",
                    reason_vi="Lý do cũ 2",
                ),
            ]
        )
        await session.flush()

        # New skipped decision on same (match_id, selection_label, mode) collapses duplicates and updates in place
        await insert_auto_bet_decision(
            session,
            {
                "timestamp": t0 + timedelta(minutes=10),
                "match_id": "m_dup",
                "selection_id": "sel_dup_x",
                "match_name": "T1 vs GEN",
                "selection_label": "R1 • Kèo X",
                "tier": "A",
                "odds": 1.91,
                "stake_k": 60.0,
                "mode": "dry_run",
                "outcome": "skipped",
                "reason_vi": "Lý do mới nhất",
            },
        )
        # placed & blocked on the same selection remain separate from skipped; repeated blocked dedups in place
        await insert_auto_bet_decision(
            session,
            {
                "timestamp": t0 + timedelta(minutes=11),
                "match_id": "m_dup",
                "selection_id": "sel_dup_x",
                "match_name": "T1 vs GEN",
                "selection_label": "R1 • Kèo X",
                "tier": "A",
                "odds": 1.91,
                "stake_k": 60.0,
                "mode": "dry_run",
                "outcome": "placed",
                "reason_vi": "Đã đặt thành công",
            },
        )
        await insert_auto_bet_decision(
            session,
            {
                "timestamp": t0 + timedelta(minutes=12),
                "match_id": "m_dup",
                "selection_id": "sel_dup_x",
                "match_name": "T1 vs GEN",
                "selection_label": "R1 • Kèo X",
                "tier": "A",
                "odds": 1.91,
                "stake_k": 60.0,
                "mode": "dry_run",
                "outcome": "blocked",
                "reason_vi": "Chạm trần ngày lần 1",
            },
        )
        await insert_auto_bet_decision(
            session,
            {
                "timestamp": t0 + timedelta(minutes=12, seconds=30),
                "match_id": "m_dup",
                "selection_id": "sel_dup_x",
                "match_name": "T1 vs GEN",
                "selection_label": "R1 • Kèo X",
                "tier": "A",
                "odds": 1.92,
                "stake_k": 62.0,
                "mode": "dry_run",
                "outcome": "blocked",
                "reason_vi": "Chạm trần ngày lần 2",
            },
        )
        await insert_auto_bet_decision(
            session,
            {
                "timestamp": t0 + timedelta(minutes=13),
                "match_id": "m_dup",
                "selection_id": "sel_dup_x",
                "match_name": "T1 vs GEN",
                "selection_label": "R1 • Kèo X",
                "tier": "B",
                "odds": 1.88,
                "stake_k": 45.0,
                "mode": "live",
                "outcome": "skipped",
                "reason_vi": "Khác mode",
            },
        )

        rows = list(
            (
                await session.execute(
                    select(AutoBetDecisionRecord).order_by(AutoBetDecisionRecord.timestamp.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 4
        skipped_dry = [r for r in rows if r.outcome == "skipped" and r.mode == "dry_run"]
        assert len(skipped_dry) == 1
        assert skipped_dry[0].reason_vi == "Lý do mới nhất"
        assert skipped_dry[0].odds == 1.91
        assert skipped_dry[0].stake_k == 60.0

        blocked_dry = [r for r in rows if r.outcome == "blocked" and r.mode == "dry_run"]
        assert len(blocked_dry) == 1
        assert blocked_dry[0].reason_vi == "Chạm trần ngày lần 2"
        assert blocked_dry[0].odds == 1.92
        assert blocked_dry[0].stake_k == 62.0

        # Clear and verify read-cap when >3000 legacy rows exist before any trim
        await session.execute(delete(AutoBetDecisionRecord))
        session.add_all(
            [
                AutoBetDecisionRecord(
                    timestamp=t0 + timedelta(minutes=i),
                    match_id=f"m_raw_{i}",
                    match_name="A vs B",
                    selection_label=f"R1 • Raw #{i}",
                    tier="A",
                    odds=1.80,
                    stake_k=40.0,
                    mode="dry_run",
                    outcome="skipped",
                    reason_vi="Raw row",
                )
                for i in range(3010)
            ]
        )

    raw_status = (await api_client.get("/api/autobet/status")).json()
    assert raw_status["decisions_total"] == 3000
    assert len(raw_status["recent_decisions"]) == 200
    raw_page = (await api_client.get("/api/autobet/decisions", params={"page": 1, "page_size": 25})).json()
    assert raw_page["total"] == 3000
    assert raw_page["counts"]["all"] == 3000
    assert raw_page["items"][0]["selection_label"] == "R1 • Raw #3009"

    # Verify insert_auto_bet_decision trims cleanly to max_rows
    async with get_session() as session:
        await session.execute(delete(AutoBetDecisionRecord))
        for i in range(60):
            await insert_auto_bet_decision(
                session,
                {
                    "timestamp": t0 + timedelta(minutes=i),
                    "match_id": f"m_cap_{i}",
                    "match_name": "A vs B",
                    "selection_label": f"R1 • Cap #{i}",
                    "tier": "A",
                    "odds": 1.85,
                    "stake_k": 50.0,
                    "mode": "dry_run",
                    "outcome": "skipped",
                    "reason_vi": "Cap test",
                },
                max_rows=50,
            )
        db_count = (await session.execute(select(func.count(AutoBetDecisionRecord.id)))).scalar_one()
        assert db_count == 50

    cap_first = (await api_client.get("/api/autobet/decisions", params={"page": 1, "page_size": 25})).json()
    assert cap_first["total"] == 50
    assert cap_first["items"][0]["selection_label"] == "R1 • Cap #59"
    cap_last = (await api_client.get("/api/autobet/decisions", params={"page": 2, "page_size": 25})).json()
    assert cap_last["items"][-1]["selection_label"] == "R1 • Cap #10"


@pytest.mark.asyncio
async def test_bulk_delete_bets_safety_and_cascade(api_client: AsyncClient) -> None:
    from sqlalchemy import select
    from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord

    now = datetime.now(timezone.utc)
    async with get_session() as session:
        session.add_all(
            [
                BetLedgerRecord(
                    bet_id="bet_dry_pending",
                    match_id="m_del_1",
                    market_id="mkt_1",
                    selection_id="sel_1",
                    match_label="T1 vs GEN",
                    source="auto_bet",
                    mode="dry_run",
                    stake_k=50.0,
                    expected_odds=1.8,
                    executed_odds=1.8,
                    potential_payout_k=90.0,
                    status="pending",
                    profit_k=0.0,
                    placed_at=now,
                ),
                BetLedgerRecord(
                    bet_id="bet_dry_won",
                    match_id="m_del_1",
                    market_id="mkt_2",
                    selection_id="sel_2",
                    match_label="T1 vs GEN",
                    source="manual",
                    mode="dry_run",
                    stake_k=100.0,
                    expected_odds=2.0,
                    executed_odds=2.0,
                    potential_payout_k=200.0,
                    status="won",
                    profit_k=100.0,
                    placed_at=now,
                    settled_at=now,
                ),
                BetLedgerRecord(
                    bet_id="bet_live_lost",
                    match_id="m_del_2",
                    market_id="mkt_3",
                    selection_id="sel_3",
                    match_label="HLE vs DK",
                    source="auto_bet",
                    mode="live",
                    stake_k=60.0,
                    expected_odds=1.9,
                    executed_odds=1.9,
                    potential_payout_k=114.0,
                    status="lost",
                    profit_k=-60.0,
                    placed_at=now,
                    settled_at=now,
                ),
                BetLedgerRecord(
                    bet_id="bet_live_pending",
                    match_id="m_del_2",
                    market_id="mkt_4",
                    selection_id="sel_4",
                    match_label="HLE vs DK",
                    source="auto_bet",
                    mode="live",
                    stake_k=40.0,
                    expected_odds=1.85,
                    executed_odds=1.85,
                    potential_payout_k=74.0,
                    status="pending",
                    profit_k=0.0,
                    placed_at=now,
                ),
                AutoBetDecisionRecord(
                    timestamp=now,
                    match_id="m_del_1",
                    market_id="mkt_1",
                    selection_id="sel_1",
                    match_name="T1 vs GEN",
                    selection_label="R1 • <27.5",
                    mode="dry_run",
                    outcome="placed",
                    reason_code="placed",
                    reason_vi="Auto-Bet thành công (bet_dry_pending)",
                ),
                AutoBetDecisionRecord(
                    timestamp=now,
                    match_id="m_del_2",
                    market_id="mkt_3",
                    selection_id="sel_3",
                    match_name="HLE vs DK",
                    selection_label="Toàn trận • HLE",
                    mode="live",
                    outcome="placed",
                    reason_code="placed",
                    reason_vi="Auto-Bet thành công (bet_live_lost)",
                ),
                AutoBetDecisionRecord(
                    timestamp=now,
                    match_id="m_del_2",
                    market_id="mkt_4",
                    selection_id="sel_4",
                    match_name="HLE vs DK",
                    selection_label="Toàn trận • DK",
                    mode="live",
                    outcome="placed",
                    reason_code="placed",
                    reason_vi="Auto-Bet thành công (bet_live_pending)",
                ),
                AutoBetDecisionRecord(
                    timestamp=now,
                    match_id="m_del_1",
                    market_id="mkt_1",
                    selection_id="sel_1",
                    match_name="T1 vs GEN",
                    selection_label="R1 • <27.5",
                    mode="dry_run",
                    outcome="skipped",
                    reason_code="low_ev",
                    reason_vi="EV thấp",
                ),
            ]
        )

    # Rejects batch containing a pending LIVE bet atomically
    blocked = await api_client.post(
        "/api/bets/bulk-delete",
        json={"bet_ids": ["bet_dry_pending", "bet_live_pending"]},
    )
    assert blocked.status_code == 400
    assert "LIVE" in blocked.json()["detail"]

    ledger_after_blocked = (await api_client.get("/api/bets", params={"mode": "all"})).json()
    assert ledger_after_blocked["summary"]["total_bets"] == 4

    # Deletes Dry-Run (pending + won) and settled LIVE bet, cascading Auto-Bet placed logs
    res = await api_client.post(
        "/api/bets/bulk-delete",
        json={"bet_ids": ["bet_dry_pending", "bet_dry_won", "bet_live_lost", "bet_missing"]},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["deleted_count"] == 3
    assert body["deleted_bet_ids"] == ["bet_dry_pending", "bet_dry_won", "bet_live_lost"]
    assert body["deleted_decisions_count"] == 2
    assert body["not_found_ids"] == ["bet_missing"]

    ledger_after = (await api_client.get("/api/bets", params={"mode": "all"})).json()
    assert ledger_after["summary"]["total_bets"] == 1
    assert ledger_after["items"][0]["bet_id"] == "bet_live_pending"

    async with get_session() as session:
        remaining_decs = list((await session.execute(select(AutoBetDecisionRecord))).scalars().all())
        assert len(remaining_decs) == 2
        outcomes = sorted((d.outcome, d.reason_vi) for d in remaining_decs)
        assert outcomes == [
            ("placed", "Auto-Bet thành công (bet_live_pending)"),
            ("skipped", "EV thấp"),
        ]

    # Unknown IDs return 404
    missing = await api_client.post("/api/bets/bulk-delete", json={"bet_ids": ["does_not_exist"]})
    assert missing.status_code == 404
